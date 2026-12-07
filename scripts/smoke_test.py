"""
无大模型的冒烟测试：验证"除生成 SQL 之外"的所有环节都是通的。

为什么要有这个脚本：
1. 改完代码先跑它，2 秒定位是链路坏了还是模型抽风——两者排查方向完全不同。
2. 没有 API key 的人（面试官 clone 下来）也能立刻验证这个项目不是空壳。
3. 演示给面试官看："我把 LLM 和非 LLM 部分解耦了，非 LLM 部分可以 100% 离线回归。"

用法：
    python scripts/smoke_test.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config                                    # noqa: E402
from eval.metrics import results_equal           # noqa: E402
from src.chart import pick_chart                 # noqa: E402
from src.executor import execute                 # noqa: E402
from src.schema_index import build_index, select_tables   # noqa: E402
from src.schema_loader import load_schema        # noqa: E402
from src.sql_guard import validate               # noqa: E402
from src.utils import est_tokens                 # noqa: E402

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        failed += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def main() -> None:
    print("1) 数据库与 schema 反射")
    db = Path(config.DB_PATH)
    check("数据库存在", db.exists(), f"{db} ({db.stat().st_size / 1024:.0f} KB)" if db.exists() else str(db))
    if not db.exists():
        print("\n先运行：python scripts/build_demo_db.py")
        raise SystemExit(1)
    schema = load_schema()
    check("表数量 >= 10", len(schema.tables) >= 10, f"{len(schema.tables)} 张表")
    orders = schema.tables.get("orders")
    check("orders 的外键被识别", bool(orders and orders.fks), str(orders.fks[:2] if orders else None))
    check("枚举列取到了样例值", bool(orders and "status" in orders.samples),
          str(orders.samples.get("status") if orders else None))

    print("\n2) schema 检索")
    index = build_index(schema, backend="lexical")
    res = select_tables(schema, "各渠道的实付金额是多少", index=index)
    check("选中了 orders", "orders" in res["tables"], str(res["tables"]))
    res2 = select_tables(schema, "每个类目的销量排名", index=index)
    check("多跳问题带上了 categories/products",
          {"categories", "products"} & set(res2["tables"]) == {"categories", "products"},
          str(res2["tables"]))
    schema_text = schema.render(res2["tables"])
    check("prompt 规模可控", len(schema_text) < 6000,
          f"{len(schema_text)} 字符 ≈ {est_tokens(schema_text)} token")

    print("\n3) SQL 安全校验")
    check("拒绝写操作", not validate("DELETE FROM orders").ok)
    check("拒绝多语句", not validate("SELECT 1; DROP TABLE orders").ok)
    check("拒绝系统表", not validate("SELECT * FROM sqlite_master").ok)
    check("放行正常查询", validate("SELECT COUNT(*) FROM orders").ok)

    print("\n4) 执行器")
    r = execute("SELECT COUNT(*) FROM orders")
    check("能查出订单数", r.ok and r.rows[0][0] > 0, str(r.rows[:1]))
    slow = execute("SELECT COUNT(*) FROM orders a, orders b, orders c", timeout=2)
    check("超时会被中断", (not slow.ok) and "中断" in slow.error, slow.error[:60])
    trunc = execute("SELECT * FROM orders", max_rows=50)
    check("行数上限生效", trunc.ok and trunc.row_count == 50, f"{trunc.row_count} 行")

    print("\n5) 指标与选图")
    check("结果集比较：列顺序敏感",
          not results_equal([(1, "a")], [("a", 1)]))
    check("结果集比较：浮点容差",
          results_equal([(2.00001,)], [(2.0,)]))
    check("1 行 1 列 → 数字卡片",
          (pick_chart(["cnt"], [(12,)]) or {}).get("type") == "metric")
    check("月份+金额 → 折线",
          (pick_chart(["month", "gmv"], [("2026-01", 1.0)]) or {}).get("type") == "line")

    print(f"\n{'=' * 46}\n通过 {passed} 项，失败 {failed} 项")
    if failed:
        raise SystemExit(1)
    print("链路健康。下一步：复制 .env.example 为 .env 填 key，然后 python cli.py \"订单总数是多少\"")


if __name__ == "__main__":
    main()
