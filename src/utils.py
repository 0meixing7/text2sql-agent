"""零碎工具：结果表格化、token 粗估。"""
from __future__ import annotations

import re


def fmt_table(columns: list[str], rows: list[tuple], limit: int = 20) -> str:
    """把结果渲染成给模型看的小表格（不要贴 200 行，token 全浪费在数字上）。"""
    if not columns:
        return "(无结果)"
    shown = rows[:limit]
    head = " | ".join(str(c) for c in columns)
    sep = " | ".join("---" for _ in columns)
    body = "\n".join(" | ".join("" if v is None else str(v) for v in r) for r in shown)
    tail = f"\n（共 {len(rows)} 行，只展示前 {len(shown)} 行）" if len(rows) > limit else ""
    return f"{head}\n{sep}\n{body}{tail}"


def est_tokens(text: str) -> int:
    """粗略估算 token 数：中文约 1.5 字符/token，英文约 4 字符/token。

    不用 tiktoken（要多一个依赖、还要下载词表），评测里只需要相对大小。
    简历/PPT 上写数字时请写"约"，或者用接口返回的 usage 里真实数字。
    """
    if not text:
        return 0
    cn = len(re.findall(r"[\u4e00-\u9fff]", text))
    other = len(text) - cn
    return int(cn / 1.5 + other / 4)


def pct(a: float, b: float) -> str:
    return f"{100.0 * a / b:.1f}%" if b else "0.0%"
