"""
自然语言 → SQL 的生成与自修复。

自修复是性价比最高的一步：第一次生成的 SQL 里约有 1/3 会因为
列名拼错、JOIN 漏条件、GROUP BY 不完整而跑不通；把这些**报错原文**回灌给模型，
第二次的成功率通常在 60%~70%。它不改模型能力，只是把"编译器"接进了循环。

终止条件（很多教程不讲，但面试常问）：
- 连续失败达到 MAX_REPAIR_ATTEMPTS；
- 模型输出 CANNOT_ANSWER（说明它判断问题超出 schema，再重试也是浪费钱）；
- 两次生成的 SQL 完全相同（说明它卡住了，继续重试纯烧 token）。
最后一条是本项目加的成本护栏。
"""
from __future__ import annotations

import config
from src import prompts
from src.llm import chat_text
from src.sql_guard import clean_sql
from src.utils import fmt_table

CANNOT_ANSWER = "CANNOT_ANSWER"


class CannotAnswer(RuntimeError):
    """模型判断当前 schema 回答不了这个问题。"""


def generate_sql(llm, schema_text: str, question: str) -> str:
    raw = chat_text(llm, prompts.SYSTEM_PROMPT, prompts.build_user_prompt(schema_text, question))
    sql = clean_sql(raw)
    if sql.upper().startswith(CANNOT_ANSWER):
        raise CannotAnswer("模型判断当前数据无法回答该问题")
    return sql


def repair_sql(llm, schema_text: str, question: str, prev_sql: str, error: str) -> str:
    raw = chat_text(
        llm, prompts.SYSTEM_PROMPT,
        prompts.build_repair_prompt(schema_text, question, prev_sql, error),
    )
    sql = clean_sql(raw)
    if sql.upper().startswith(CANNOT_ANSWER):
        raise CannotAnswer("模型判断当前数据无法回答该问题")
    return sql


def explain_result(llm, question: str, sql: str, columns: list[str], rows: list[tuple],
                   shown_rows: int = 20) -> str:
    if not columns:
        return "查询没有返回结果。"
    table_text = fmt_table(columns, rows, limit=shown_rows)
    return chat_text(
        llm, prompts.EXPLAIN_SYSTEM,
        prompts.build_explain_prompt(question, sql, table_text, len(rows), shown_rows),
    )
