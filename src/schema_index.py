"""
Schema 检索：从 12 张表里挑出问题真正需要的那 3~5 张。

两种后端：
    lexical   —— 纯 Python 的 BM25（默认）。零依赖、零网络、可解释：
                 能把"上个月销售额掉了"打到 orders / order_items。
    embedding —— text-embedding-v4 向量检索。语义更强（"会员"→ users.vip_level），
                 但每次检索多一次 API 调用。

⚠️ 关于降级：embedding 后端出错时**默认直接抛异常**，不会悄悄退回 lexical。
   理由来自 rag_doc_qa 的真实事故——Rerank 调用写错了类名被 except 吞掉，
   "开了重排"其实没开，指标和没开时一模一样，白跑了半个月实验。
   要降级必须调用方显式传 allow_fallback=True，并把降级原因记进结果里。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import config
from src.schema_loader import Schema, Table

CACHE_DIR = config.DATA_DIR / "cache"

# 中英文混合分词：ASCII 词 + 中文单字与双字（中文没有空格，bigram 近似词）
_ASCII_TOKEN = re.compile(r"[a-z0-9_]+")
_CJK = re.compile(r"[\u4e00-\u9fff]")

STOPWORDS = {
    "的", "了", "是", "在", "有", "和", "与", "我", "要", "查", "查询", "统计", "一下",
    "多少", "哪些", "什么", "怎么", "请问", "帮我", "显示", "列出", "所有", "每个", "各",
    "a", "an", "the", "of", "for", "list", "show", "what", "how", "many", "much",
}


@dataclass
class Hit:
    table: str
    score: float
    reason: str = ""


def tokenize(text: str) -> list[str]:
    text = text.lower()
    tokens: list[str] = []
    for m in _ASCII_TOKEN.finditer(text):
        w = m.group(0)
        tokens.append(w)
        # order_items -> order, items（让 "订单" 类问题也能命中蛇形命名）
        if "_" in w:
            tokens.extend(p for p in w.split("_") if p)
    cjk = _CJK.findall(text)
    if cjk:
        tokens.extend(cjk)
        tokens.extend(cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1))

    out: list[str] = []
    for t in tokens:
        if t in STOPWORDS:
            continue
        if _CJK.match(t) or len(t) > 1:      # 中文保留单字，英文丢弃单字母
            out.append(t)
    return out


def _table_doc(t: Table) -> str:
    """把一张表压成一段用于检索的文本。重复字段即权重。"""
    parts = [
        " ".join([t.name] * 3),
        " ".join(t.synonyms * 3),
        t.desc,
        " ".join(t.column_names()),
        " ".join(t.column_desc.values()),
        " ".join(v for vals in t.samples.values() for v in vals),
        " ".join(a for a, _b, _c in t.fks),
    ]
    return " ".join(p for p in parts if p)


class LexicalIndex:
    """BM25（k1=1.5, b=0.75，业界默认值）。表只有十来张，暴力算完全够。"""

    def __init__(self, schema: Schema, k1: float = 1.5, b: float = 0.75):
        self.names = list(schema.tables)
        self.k1, self.b = k1, b
        self.docs = {n: tokenize(_table_doc(schema.tables[n])) for n in self.names}
        self.tf = {n: Counter(toks) for n, toks in self.docs.items()}
        self.dl = {n: len(toks) for n, toks in self.docs.items()}
        self.avgdl = (sum(self.dl.values()) / len(self.dl)) if self.dl else 0.0
        df = Counter()
        for toks in self.docs.values():
            df.update(set(toks))
        self.idf = {
            t: math.log(1 + (len(self.names) - c + 0.5) / (c + 0.5)) for t, c in df.items()
        }

    def search(self, query: str, k: int = 4) -> list[Hit]:
        q = Counter(tokenize(query))
        scored: list[Hit] = []
        for n in self.names:
            s = 0.0
            for tok, qf in q.items():
                f = self.tf[n].get(tok, 0)
                if not f:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * self.dl[n] / (self.avgdl or 1))
                s += self.idf.get(tok, 0.0) * (f * (self.k1 + 1) / denom) * min(qf, 3)
            if s > 0:
                scored.append(Hit(n, round(s, 4), "bm25"))
        scored.sort(key=lambda h: -h.score)
        return scored[:k]


class EmbeddingIndex:
    """向量检索：把每张表的描述文本嵌入，问题也嵌入，算余弦相似度。

    结果按 schema 内容 hash 缓存到 data/cache/，改表结构会自动失效——
    避免"索引没重建、检索结果诡异"这类最难查的 bug。
    """

    def __init__(self, schema: Schema, model: str | None = None,
                 base_url: str | None = None, api_key: str | None = None):
        import os

        from langchain_openai import OpenAIEmbeddings

        self.model = model or config.EMBEDDING_MODEL
        self.names = list(schema.tables)
        self.emb = OpenAIEmbeddings(
            model=self.model,
            base_url=base_url or config.LLM_BASE_URL,
            api_key=api_key or os.getenv(config.LLM_API_KEY_ENV),
            check_embedding_ctx_length=False,   # DashScope 不接受 token 数组输入
        )
        docs = [_table_doc(schema.tables[n]) for n in self.names]
        digest = hashlib.sha256(
            (self.model + "\n" + "\n".join(docs)).encode("utf-8")
        ).hexdigest()[:16]
        cache_file = CACHE_DIR / f"schema_emb_{digest}.json"

        if cache_file.exists():
            self.vectors = json.loads(cache_file.read_text(encoding="utf-8"))
        else:
            self.vectors = self.emb.embed_documents(docs)
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(self.vectors), encoding="utf-8")

    def search(self, query: str, k: int = 4) -> list[Hit]:
        import numpy as np

        q = np.array(self.emb.embed_query(query), dtype=float)
        q /= (np.linalg.norm(q) or 1)
        sims = []
        for name, vec in zip(self.names, self.vectors):
            v = np.array(vec, dtype=float)
            sims.append((name, float(q @ (v / (np.linalg.norm(v) or 1)))))
        sims.sort(key=lambda x: -x[1])
        return [Hit(n, round(s, 4), "embedding") for n, s in sims[:k]]


def build_index(schema: Schema, backend: str | None = None, **kwargs):
    backend = (backend or config.SCHEMA_RETRIEVAL_BACKEND).lower()
    if backend == "lexical":
        return LexicalIndex(schema)
    if backend == "embedding":
        return EmbeddingIndex(schema, **kwargs)
    raise ValueError(f"未知的 schema 检索后端：{backend}（可选 lexical / embedding）")


def expand_by_fk(schema: Schema, names: list[str], hits: list[Hit] | None = None,
                 max_tables: int | None = None) -> list[str]:
    """补上 JOIN 必需的表。

    规则（踩过坑才定下来的）：
    - **前向**（子表 → 它引用的父表）最多两跳：
      命中 order_items 就必然要 products，再必然要 categories，否则"每个类目销量"写不出来。
    - **反向**（别的表指向命中表）只补"检索本身就认为相关"的那几张：
      orders 被 payments/refunds/reviews/logistics/reviews 五张表引用，
      无脑反向补会一次涨到 9 张，prompt 翻倍而准确率不涨——
      因为模型看到无关表只会更犹豫（表选多了，JOIN 路径也更多，更容易连错）。
    """
    max_tables = max_tables or config.SCHEMA_MAX_TABLES
    out = list(dict.fromkeys(names))
    hit_names = [h.table for h in hits] if hits else []

    frontier = list(out)
    for _ in range(2):
        if len(out) >= max_tables:
            break
        nxt: list[str] = []
        for n in frontier:
            t = schema.tables.get(n)
            if not t:
                continue
            for _col, ref_table, _ref_col in t.fks:
                if ref_table in schema.tables and ref_table not in out and len(out) < max_tables:
                    out.append(ref_table)
                    nxt.append(ref_table)
        frontier = nxt

    for n in list(out):
        if len(out) >= max_tables:
            break
        for other in schema.tables.values():
            if len(out) >= max_tables:
                break
            if other.name in out or other.name not in hit_names:
                continue
            if any(rt == n for _c, rt, _rc in other.fks):
                out.append(other.name)

    return out[:max_tables]


def select_tables(schema: Schema, question: str, index=None, top_k: int | None = None,
                  expand: bool | None = None, allow_fallback: bool = False) -> dict:
    """检索 + 外键扩展。返回结果里带 backend_used，方便评测时核对实际走了哪条路。"""
    top_k = top_k or config.SCHEMA_TOP_K
    expand = config.SCHEMA_EXPAND_FK if expand is None else expand

    degraded, degrade_reason = False, ""
    if index is None:
        try:
            index = build_index(schema)
        except Exception as e:      # noqa: BLE001 —— 这里必须能捕获所有后端初始化失败
            if not allow_fallback:
                raise RuntimeError(
                    f"schema 检索后端 {config.SCHEMA_RETRIEVAL_BACKEND} 初始化失败：{e}\n"
                    f"要么修好它，要么显式设置 T2SQL_SCHEMA_BACKEND=lexical。"
                    f"（不允许静默降级：那会让实验结论建立在错误前提上）"
                ) from e
            degraded, degrade_reason = True, f"{type(e).__name__}: {e}"
            index = LexicalIndex(schema)

    backend_used = type(index).__name__
    hits = index.search(question, k=top_k)
    names = [h.table for h in hits] or list(schema.tables)[:top_k]
    if expand:
        names = expand_by_fk(schema, names, hits=hits)

    if degraded:
        print(f"[WARN] schema 检索已降级为 {backend_used}，原因：{degrade_reason}")

    return {
        "tables": names,
        "hits": hits,
        "backend_used": "lexical(fallback)" if degraded else backend_used,
        "degraded": degraded,
        "degrade_reason": degrade_reason,
    }
