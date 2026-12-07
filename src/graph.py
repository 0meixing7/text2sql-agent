"""
LangGraph 主流程。

    START → select_tables → generate_sql → guard → execute ─┬─→ explain → chart → END
                                        ↑                    │
                                        └──── repair ────────┤（执行失败且未超次数）
                                                             └─→ fail → END

为什么用图而不是写个 while 循环：
1. 自修复的**终止条件**散落在循环里最容易写出死循环；图里它是一个显式的条件边，
   面试时可以直接把这张图讲清楚（"最多三条边回到 generate"）。
2. 每一步的中间态（选了哪些表、生成了什么 SQL、报了什么错）天然可观测、可回放。
3. 换成人工审批（DBA 审核高危 SQL）只需在 guard 之后插一个 interrupt 节点。

checkpointer 用 MemorySaver：按 thread_id 保留多轮上下文，
用户在界面上追问"那江苏呢"时可以复用上一轮选中的表。
"""
from __future__ import annotations

import uuid
from functools import lru_cache
from typing import Any, TypedDict

import config
from src import chart as chart_mod
from src.executor import execute
from src.llm import get_llm
from src.schema_index import build_index, select_tables
from src.schema_loader import Schema, load_schema
from src.sql_generator import CannotAnswer, explain_result, generate_sql, repair_sql
from src.sql_guard import validate


class PipelineState(TypedDict, total=False):
    question: str
    tables: list[str]           # 送进 prompt 的表
    hits: list[dict]
    backend_used: str
    schema_text: str
    sql: str
    prev_sql: str
    attempt: int
    error: str
    guard_ok: bool
    exec_ok: bool
    columns: list[str]
    rows: list[list]
    answer: str
    chart: dict[str, Any]
    history: list[dict[str, str]]
    prompt_chars: int
    elapsed_ms: float
    cannot_answer: bool
    stuck: bool
    max_repair: int
    llm: Any


@lru_cache(maxsize=1)
def _schema() -> Schema:
    return load_schema()


@lru_cache(maxsize=1)
def _index():
    return build_index(_schema())


def _llm(state: PipelineState):
    """允许外部把 llm 塞进 state（评测时复用同一个实例，省去重复初始化）。"""
    return state.get("llm") or get_llm()      # type: ignore[return-value]


# ----------------------------- 节点 -----------------------------
def node_select(state: PipelineState) -> dict:
    schema = _schema()
    forced = state.get("tables")
    if forced:                                  # 评测的 full-schema 基线直接指定
        names, hits, backend = list(forced), [], "forced"
    else:
        res = select_tables(schema, state["question"], index=_index(),
                            top_k=config.SCHEMA_TOP_K)
        names, hits, backend = res["tables"], res["hits"], res["backend_used"]

    schema_text = schema.render(names)
    return {
        "tables": names,
        "hits": [{"table": h.table, "score": h.score} for h in hits],
        "backend_used": backend,
        "schema_text": schema_text,
        "attempt": 0,
        "exec_ok": False,
        "history": [],
        "prompt_chars": len(schema_text) + len(state["question"]),
    }


def node_generate(state: PipelineState) -> dict:
    llm = _llm(state)
    prev = state.get("prev_sql") or ""
    try:
        if state.get("attempt", 0) == 0 or not prev:
            sql = generate_sql(llm, state["schema_text"], state["question"])
        else:
            sql = repair_sql(llm, state["schema_text"], state["question"],
                             prev, state["error"])
    except CannotAnswer:
        return {"cannot_answer": True, "error": "模型判断当前数据无法回答该问题"}
    return {"sql": sql, "error": "", "stuck": bool(prev) and sql == prev}


def node_guard(state: PipelineState) -> dict:
    g = validate(state["sql"])
    if g.ok:
        return {"guard_ok": True, "error": ""}
    hist = list(state.get("history", []))
    hist.append({"sql": state["sql"], "error": f"安全校验：{g.reason}"})
    return {
        "guard_ok": False,
        "prev_sql": state["sql"],
        "error": f"安全校验未通过：{g.reason}",
        "attempt": state.get("attempt", 0) + 1,
        "exec_ok": False,
        "history": hist,
    }


def node_execute(state: PipelineState) -> dict:
    # 安全校验没过就不碰数据库：错误已在上一节点写进 state，交给 router 判断重试
    if not state.get("guard_ok", False):
        return {}

    r = execute(state["sql"])
    if r.ok:
        return {
            "exec_ok": True,
            "columns": list(r.columns),
            "rows": [list(x) for x in r.rows],
            "elapsed_ms": round(r.elapsed_ms, 1),
            "error": "",
        }

    hist = list(state.get("history", []))
    hist.append({"sql": state["sql"], "error": r.error})
    return {
        "prev_sql": state["sql"],
        "error": r.error,
        "attempt": state.get("attempt", 0) + 1,
        "history": hist,
        "exec_ok": False,
    }


def node_explain(state: PipelineState) -> dict:
    try:
        answer = explain_result(_llm(state), state["question"], state["sql"],
                                state.get("columns", []), [tuple(r) for r in state.get("rows", [])])
    except Exception as e:                     # noqa: BLE001 —— 解释失败不该让结果白跑
        answer = f"查询成功（{len(state.get('rows', []))} 行），但生成解读失败：{e}"
    return {"answer": answer}


def node_chart(state: PipelineState) -> dict:
    return {"chart": chart_mod.pick_chart(state.get("columns", []), state.get("rows", []))}


def node_fail(state: PipelineState) -> dict:
    attempts = state.get("attempt", 0)
    reason = state.get("error") or "未知原因"
    if state.get("cannot_answer"):
        msg = f"无法回答：{reason}"
    else:
        msg = (f"尝试 {attempts} 次仍未得到可执行的结果。最后一次错误：{reason}\n"
               f"最后生成的 SQL：\n{state.get('prev_sql') or state.get('sql')}")
    return {"answer": msg, "exec_ok": False, "chart": None}


# ----------------------------- 路由 -----------------------------
def route_after_execute(state: PipelineState) -> str:
    if state.get("exec_ok"):
        return "explain"
    if state.get("cannot_answer"):
        return "fail"
    max_repair = state.get("max_repair", config.MAX_REPAIR_ATTEMPTS)
    if state.get("attempt", 0) >= max_repair:
        return "fail"
    if state.get("stuck"):
        # 模型连续两次生成一模一样的 SQL：它卡住了，再重试纯烧 token 和时间
        return "fail"
    return "generate"


def build_graph(checkpointer=None):
    from langgraph.graph import END, START, StateGraph

    g = StateGraph(PipelineState)
    g.add_node("select", node_select)
    g.add_node("generate", node_generate)
    g.add_node("guard", node_guard)
    g.add_node("execute", node_execute)
    g.add_node("explain", node_explain)
    g.add_node("chart", node_chart)
    g.add_node("fail", node_fail)

    g.add_edge(START, "select")
    g.add_edge("select", "generate")
    g.add_edge("generate", "guard")
    g.add_edge("guard", "execute")
    g.add_conditional_edges("execute", route_after_execute,
                            {"explain": "explain", "generate": "generate", "fail": "fail"})
    g.add_edge("explain", "chart")
    g.add_edge("chart", END)
    g.add_edge("fail", END)
    return g.compile(checkpointer=checkpointer)


@lru_cache(maxsize=1)
def default_graph():
    from langgraph.checkpoint.memory import MemorySaver

    return build_graph(checkpointer=MemorySaver())


def run_question(question: str, thread_id: str | None = None, tables: list[str] | None = None,
                 graph=None, max_repair: int | None = None,
                 llm=None) -> PipelineState:
    """跑一次完整流程。返回最终 state，可直接喂给界面或评测。"""
    graph = graph or default_graph()
    cfg = {"configurable": {"thread_id": thread_id or str(uuid.uuid4())}}
    init: dict[str, Any] = {"question": question}
    if tables:
        init["tables"] = tables
    if max_repair is not None:
        init["max_repair"] = max_repair
    if llm is not None:
        init["llm"] = llm
    return graph.invoke(init, config=cfg)      # type: ignore[return-value]


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "订单总数是多少？"
    out = run_question(q)
    print("选中表:", out.get("tables"))
    print("SQL:", out.get("sql"))
    print("错误:", out.get("error") or "-")
    print("行数:", len(out.get("rows", [])))
    print("解读:", out.get("answer"))
