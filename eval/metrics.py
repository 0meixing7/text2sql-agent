"""
Text2SQL 评测指标。

核心指标：**执行准确率（Execution Accuracy, EX）**
    不比对 SQL 字符串——同一个结果可以有很多写法（JOIN 还是子查询、>= 还是 IN）。
    直接跑两条 SQL，比较结果集是否一致。这是 BIRD / Spider 的官方口径。

比较规则（写清楚，否则数字没法复现）：
    - 行顺序忽略（除非 SQL 里有 ORDER BY，这里统一忽略，偏宽松）
    - 列顺序**不忽略**（顺序错了说明模型没理解输出格式）
    - 数值统一四舍五入到 4 位后再比（避免 0.33333333 和 0.3333 判错）
    - 空值 None 与空字符串不等价
    - 两边都为空结果 → 判对（"没有符合条件的订单"也是一种正确答案）
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Sequence


@dataclass
class CaseResult:
    qid: str
    question: str
    difficulty: str
    ok: bool
    reason: str = ""
    attempts: int = 0
    latency_ms: float = 0.0
    prompt_chars: int = 0
    sql: str = ""
    gold_sql: str = ""
    rows: int = 0


def _norm(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        f = round(float(v), 4)
        return int(f) if f == int(f) else f
    return str(v).strip()


def normalize_rows(rows: Iterable[Sequence[Any]]) -> Counter:
    return Counter(tuple(_norm(v) for v in row) for row in rows)


def results_equal(pred: Sequence[Sequence[Any]], gold: Sequence[Sequence[Any]],
                  ignore_order: bool = True) -> bool:
    if pred is None or gold is None:
        return False
    p, g = normalize_rows(pred), normalize_rows(gold)
    if ignore_order:
        return p == g
    return [tuple(_norm(v) for v in r) for r in pred] == \
           [tuple(_norm(v) for v in r) for r in gold]


def column_count(rows: Sequence[Sequence[Any]]) -> int:
    return len(rows[0]) if rows else 0


def summarize(cases: list[CaseResult]) -> dict:
    n = len(cases) or 1
    solved = sum(c.ok for c in cases)
    by_diff: dict[str, list[CaseResult]] = {}
    for c in cases:
        by_diff.setdefault(c.difficulty, []).append(c)
    return {
        "n": len(cases),
        "exec_accuracy": solved / n,
        "avg_latency_ms": sum(c.latency_ms for c in cases) / n,
        "avg_attempts": sum(c.attempts for c in cases) / n,
        "avg_prompt_chars": sum(c.prompt_chars for c in cases) / n,
        "by_difficulty": {
            d: {
                "n": len(v),
                "exec_accuracy": sum(x.ok for x in v) / (len(v) or 1),
            }
            for d, v in sorted(by_diff.items())
        },
    }


if __name__ == "__main__":
    # ---- 7 组断言，纯 Python 无依赖，改完指标代码先跑这个 ----
    assert results_equal([(1, "a")], [("a", 1)]) is False, "列顺序不应被忽略"
    assert results_equal([(1, 2.00001)], [(1, 2.0)]) is True, "浮点四舍五入后应相等"
    assert results_equal([(3,), (1,)], [(1,), (3,)]) is True, "行顺序应忽略"
    assert results_equal([], []) is True, "两边空结果算对"
    assert results_equal([(None,)], [("",)]) is False, "None 与空串不等价"
    assert results_equal([(True,)], [(1,)]) is True, "布尔与 1 等价（SQLite 没有 bool）"
    assert results_equal([("南京 ",)], [("南京",)]) is True, "字符串两端空白应忽略"

    cases = [
        CaseResult("q1", "x", "easy", True, latency_ms=100, attempts=1, prompt_chars=1000),
        CaseResult("q2", "y", "hard", False, latency_ms=300, attempts=3, prompt_chars=2000),
    ]
    s = summarize(cases)
    assert s["exec_accuracy"] == 0.5 and s["avg_attempts"] == 2.0
    print("metrics 自测通过：", {k: s[k] for k in ("n", "exec_accuracy", "avg_attempts")})
