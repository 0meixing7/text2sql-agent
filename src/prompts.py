"""
提示词。SQL 生成的质量一半靠 schema 描述，一半靠这里。

几条来自实测的经验：
1. **只给 SQL，不要解释**：让模型先解释再给 SQL 会多 40% token 且准确率没提升。
2. **把业务口径写死在 system 里**：不说清楚"销售额 = pay_amount"，
   模型有 30% 概率去 SUM(total_amount)，这个错在数上完全看不出来。
3. **重试时把上一次的 SQL 和报错都给它**：只说"你错了"模型会推倒重来，
   连原来对的部分（比如 JOIN 条件）一起丢掉。
"""
from __future__ import annotations

SYSTEM_PROMPT = """你是一名资深的 SQLite 数据分析工程师。把用户的自然语言问题翻译成**一条**可执行的 SQLite 查询。

硬性要求：
1. 只输出 SQL 本身：不要 Markdown 代码块，不要解释，不要分号结尾。
2. 只能用 SELECT 或 WITH 开头的只读查询，禁止任何写操作。
3. 只能使用下面给出的表和列。不要臆造表名或列名。
4. 表名和列名严格遵守给出的拼写（都是 snake_case）。
5. 用户问"多少/几个/数量"时用 COUNT；问"占比/比例/率"时用 ROUND(1.0 * a / b, 4) 防整数除法。
6. 金额用 ROUND(..., 2)，排序默认降序，Top-N 问题记得加 LIMIT。
7. 时间列是 TEXT（'YYYY-MM-DD HH:MM:SS'）：取月份用 substr(created_at, 1, 7)，
   取年份用 substr(created_at, 1, 4)，"最近 N 天"用 date('now', '-N day')。
8. 涉及销量的数据一律走 order_items.quantity，不要用 orders 的行数代替。
9. 除非用户明确要求明细，否则输出聚合结果，不要 SELECT *。

如果问题在当前数据下无法回答（缺表/缺列），输出：CANNOT_ANSWER
"""

USER_TEMPLATE = """数据库结构：
{schema}

用户问题：{question}
"""

REPAIR_TEMPLATE = """数据库结构：
{schema}

用户问题：{question}

你上一次生成的 SQL 执行失败了。

上一次的 SQL：
{prev_sql}

错误信息：
{error}

请分析原因并给出修正后的 SQL。注意：
- 如果错误是「no such column」，检查列名是否拼错，或它是否在另一张表里；
- 如果错误是「no such table」，检查你是否用了未提供的表；
- 如果错误是「ambiguous column name」，给列名加上表别名前缀；
- 不要重复同样的错误，也不要推倒重来——保留上一次正确的部分。
只输出修正后的 SQL，不要解释。
"""

EXPLAIN_SYSTEM = """你是一名数据分析师。根据用户的原始问题、执行的 SQL 和查询结果，
用中文写 2~3 句话的结论。

要求：
1. 直接给结论，先说数字，再说含义。不要复述 SQL。
2. 如果结果为空，说明"没有符合条件的数据"，并给一个可能的排查方向。
3. 如果结果只有一行一个数，就用一句话说清这个数是什么。
4. 不要编造结果里没有的数据。金额带单位（元），占比写成百分比。
"""

EXPLAIN_TEMPLATE = """原始问题：{question}
执行的 SQL：{sql}
返回结果（最多 {shown_rows} 行）：
{table}
共 {total_rows} 行。
"""


def build_user_prompt(schema_text: str, question: str) -> str:
    return USER_TEMPLATE.format(schema=schema_text, question=question)


def build_repair_prompt(schema_text: str, question: str, prev_sql: str, error: str) -> str:
    return REPAIR_TEMPLATE.format(
        schema=schema_text, question=question, prev_sql=prev_sql, error=error
    )


def build_explain_prompt(question: str, sql: str, table_text: str, total_rows: int,
                         shown_rows: int) -> str:
    return EXPLAIN_TEMPLATE.format(
        question=question, sql=sql, table=table_text,
        total_rows=total_rows, shown_rows=shown_rows,
    )
