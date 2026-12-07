"""
选图与画图。

原则：**图表的类型由数据形状决定，不该让大模型自由发挥**。
模型选图有两个问题：一是同一份结果两次调用可能给出不同的图（demo 时很尴尬），
二是它没有"这一列只有 3 个取值"这种视觉常识。这里用规则做，稳定、免费、可解释。

规则优先级：
    1 行 1 列           → 数字卡片（metric）
    时间列 + 数值列     → 折线
    1 个类别 + 1 个数值 → 柱状（类别 <= 30 用竖柱，否则横向条形）
    2 个数值            → 散点
    其它                → 表格
"""
from __future__ import annotations

import re
from datetime import date, datetime

import config

DATE_NAME = re.compile(r"(date|time|month|year|day|_at$|日期|时间|月|年|天)", re.I)
DATE_VALUE = re.compile(r"^\d{4}(-\d{2}){0,2}")

MAX_BARS = 30


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_date_like(col: str, values: list) -> bool:
    if DATE_NAME.search(col):
        return True
    sample = [v for v in values[:5] if isinstance(v, (str, date, datetime))]
    return bool(sample) and all(isinstance(v, str) and DATE_VALUE.match(v) for v in sample)


def pick_chart(columns: list[str], rows: list[tuple]) -> dict | None:
    if not columns or not rows:
        return None

    col_values = {c: [r[i] for r in rows] for i, c in enumerate(columns)}
    numeric = [c for c in columns if all(_is_number(v) or v is None for v in col_values[c])
               and any(_is_number(v) for v in col_values[c])]
    textual = [c for c in columns if c not in numeric]
    dates = [c for c in textual if _is_date_like(c, col_values[c])]
    cats = [c for c in textual if c not in dates]

    if len(rows) == 1 and len(columns) == 1 and numeric:
        return {"type": "metric", "value": rows[0][0], "label": columns[0]}

    if dates and numeric:
        return {"type": "line", "x": dates[0], "y": numeric[0]}

    if cats and numeric:
        kind = "bar" if len(rows) <= MAX_BARS else "bar_h"
        return {"type": kind, "x": cats[0], "y": numeric[0]}

    if len(numeric) >= 2 and not cats:
        return {"type": "scatter", "x": numeric[0], "y": numeric[1]}

    return {"type": "table"}


def build_altair(columns: list[str], rows: list[tuple], rec: dict | None = None):
    """返回 altair 图表；需要表格时返回 None（调用方直接显示 DataFrame）。"""
    import altair as alt
    import pandas as pd

    rec = rec or pick_chart(columns, rows)
    if not rec or rec["type"] in ("metric", "table"):
        return None

    df = pd.DataFrame(rows, columns=columns)
    kind = rec["type"]

    if kind == "line":
        df[rec["x"]] = df[rec["x"]].astype(str)
        return (
            alt.Chart(df).mark_line(point=True)
            .encode(x=alt.X(rec["x"], sort=None), y=rec["y"], tooltip=list(df.columns))
            .properties(height=340)
        )

    if kind in ("bar", "bar_h"):
        df[rec["x"]] = df[rec["x"]].astype(str)
        base = alt.Chart(df).encode(tooltip=list(df.columns)).properties(height=340)
        if kind == "bar_h":
            return base.mark_bar().encode(
                y=alt.Y(rec["x"], sort="-x", title=None), x=rec["y"]
            )
        return base.mark_bar().encode(
            x=alt.X(rec["x"], sort="-y", title=None), y=rec["y"]
        )

    if kind == "scatter":
        return (
            alt.Chart(df).mark_circle(size=70, opacity=0.7)
            .encode(x=rec["x"], y=rec["y"], tooltip=list(df.columns))
            .properties(height=340)
        )

    return None


if __name__ == "__main__":
    cases = [
        (["cnt"], [(1200,)]),
        (["month", "gmv"], [("2026-01", 12.3), ("2026-02", 15.1)]),
        (["city", "amt"], [("南京", 3.1), ("苏州", 2.2)]),
        (["a", "b"], [(1, 2), (3, 4)]),
    ]
    for cols, rows in cases:
        print(cols, "->", pick_chart(cols, rows))
