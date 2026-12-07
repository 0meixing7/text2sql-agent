"""
Streamlit 演示界面。

    streamlit run app.py

设计目标：让面试官在 30 秒内看懂"它在干什么"——
所以把"选了哪几张表 / 生成了什么 SQL / 试了几次 / 结果长什么样"全摊在页面上，
而不是只给一个聊天框。可解释性是这类项目最容易加分的地方。
"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import streamlit as st

import config
from src.chart import build_altair
from src.graph import run_question
from src.llm import MissingAPIKey
from src.schema_loader import load_schema

st.set_page_config(page_title="Text2SQL 数据分析 Agent", page_icon="📊", layout="wide")


@st.cache_resource(show_spinner=False)
def _schema():
    return load_schema()


def _sidebar() -> dict:
    st.sidebar.header("⚙️ 运行参数")
    st.sidebar.caption(f"模型　{config.LLM_MODEL}")
    st.sidebar.caption(f"数据库　{Path(config.DB_PATH).name}")
    st.sidebar.caption(f"检索后端　{config.SCHEMA_RETRIEVAL_BACKEND}")

    top_k = st.sidebar.slider("schema 检索 top-k", 1, len(_schema().tables), config.SCHEMA_TOP_K)
    max_repair = st.sidebar.slider("自修复最大次数", 0, 5, config.MAX_REPAIR_ATTEMPTS)
    show_schema = st.sidebar.checkbox("显示送进 prompt 的 schema", value=False)
    st.sidebar.divider()
    st.sidebar.caption(
        "安全策略：只读连接 + 表白名单 + 10s 超时 + 单条 SELECT。"
        "界面上没有任何能改数据的路径。"
    )
    return {"top_k": top_k, "max_repair": max_repair, "show_schema": show_schema}


def _metric_card(rec: dict) -> None:
    label = str(rec.get("label", ""))
    value = rec.get("value")
    if isinstance(value, float):
        value = f"{value:,.4f}".rstrip("0").rstrip(".")
    st.metric(label=label, value=value)


def _render_result(out: dict, show_schema: bool) -> None:
    cols = out.get("columns") or []
    rows = out.get("rows") or []

    if out.get("answer"):
        st.markdown("#### 结论")
        st.info(out["answer"])

    if not out.get("exec_ok"):
        st.error(f"这次没有跑出结果。\n\n{out.get('error') or '未知错误'}")
    else:
        rec = out.get("chart") or {}
        left, right = st.columns([3, 2], gap="large")
        with left:
            if rec.get("type") == "metric":
                _metric_card(rec)
            elif rec.get("type") in ("line", "bar", "bar_h", "scatter"):
                chart = build_altair(cols, rows, rec)
                if chart is not None:
                    st.altair_chart(chart)
            else:
                st.dataframe(pd.DataFrame(rows, columns=cols), height=340)
        with right:
            st.markdown("#### 生成的 SQL")
            st.code(out.get("sql", ""), language="sql")
            c1, c2, c3 = st.columns(3)
            c1.metric("返回行数", len(rows))
            c2.metric("重试次数", out.get("attempt", 0))
            c3.metric("SQL 耗时", f"{out.get('elapsed_ms', 0):.0f} ms")

    with st.expander("🔍 诊断信息", expanded=False):
        st.markdown("**选中表**")
        hits = {h["table"]: h["score"] for h in out.get("hits", [])}
        st.write("、".join(out.get("tables", [])))
        if hits:
            st.caption("检索打分：" + "，".join(f"{k} {v:.2f}" for k, v in hits.items()))
        st.caption(f"检索后端：{out.get('backend_used')}　"
                   f"prompt 约 {out.get('prompt_chars', 0)} 字符")

        hist = out.get("history") or []
        if hist:
            st.markdown("**失败 → 修复的过程**")
            for i, h in enumerate(hist, 1):
                st.markdown(f"{i}. `{(h['sql'] or '')[:160]}`\n   \n   错误：{h['error'][:200]}")
        else:
            st.caption("一次通过，没有触发自修复。")

        if show_schema:
            st.markdown("**送进 prompt 的 schema**")
            st.text(out.get("schema_text", "")[:6000])

    if rows:
        with st.expander("📋 完整结果表", expanded=False):
            st.dataframe(pd.DataFrame(rows, columns=cols))


def main() -> None:
    st.title("📊 Text2SQL 数据分析 Agent")
    st.caption(
        f"自然语言 → SQL → 执行 → 图表 ｜ {len(_schema().tables)} 张表 ｜ "
        "schema 检索 + 执行自修复 + 只读沙箱"
    )

    opts = _sidebar()
    config.SCHEMA_TOP_K = opts["top_k"]

    examples = [
        "各下单渠道的实付金额合计是多少？",
        "销量最高的前 5 个商品是哪些？",
        "2026 年每个月的实付金额是多少？",
        "好评率是多少？好评指 4 分及以上的评价。",
        "客单价最高的前 3 个城市是哪些？",
    ]
    st.write("**试试这些：**")
    cols = st.columns(len(examples))
    picked = None
    for c, q in zip(cols, examples):
        if c.button(q[:12] + "…", help=q):
            picked = q

    if "thread_id" not in st.session_state:
        st.session_state.thread_id = f"ui-{int(time.time())}"
    if "history" not in st.session_state:
        st.session_state.history = []

    question = st.text_input("输入你的问题", value=picked or "", placeholder="例如：上个月各渠道的销售额")
    go = st.button("查询", type="primary") or picked

    if go and question.strip():
        with st.spinner("生成 SQL 并执行…"):
            try:
                t0 = time.perf_counter()
                out = run_question(question, thread_id=st.session_state.thread_id,
                                   max_repair=opts["max_repair"])
                total_ms = (time.perf_counter() - t0) * 1000
            except MissingAPIKey as e:
                st.error(str(e))
                return

        out = dict(out)
        st.session_state.history.insert(0, (question, out, total_ms))
        st.session_state.history = st.session_state.history[:8]

    for i, (q, out, total_ms) in enumerate(st.session_state.history):
        st.divider()
        st.markdown(f"### {q}")
        st.caption(f"全流程 {total_ms:.0f} ms（SQL 执行 {out.get('elapsed_ms', 0)} ms）")
        _render_result(out, opts["show_schema"] if i == 0 else False)


if __name__ == "__main__":
    main()
