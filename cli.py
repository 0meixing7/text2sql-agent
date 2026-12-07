"""
命令行入口：问一句，看它怎么一步步解题。

    python cli.py "各渠道的实付金额是多少"
    python cli.py --show-schema "退款率"      # 顺便打印送给模型的 schema
    python cli.py --tables orders,users "..."  # 手动指定表（调试用）
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.graph import run_question          # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="Text2SQL 数据分析 Agent")
    ap.add_argument("question", nargs="+", help="自然语言问题")
    ap.add_argument("--tables", default="", help="手动指定表，逗号分隔（跳过检索）")
    ap.add_argument("--show-schema", action="store_true", help="打印送进 prompt 的 schema")
    ap.add_argument("--rows", type=int, default=10, help="打印多少行结果")
    args = ap.parse_args()

    question = " ".join(args.question)
    tables = [t.strip() for t in args.tables.split(",") if t.strip()]

    t0 = time.perf_counter()
    out = run_question(question, tables=tables or None)
    total_ms = (time.perf_counter() - t0) * 1000

    print(f"\n问题：{question}")
    print(f"选中表：{', '.join(out.get('tables', []))}  （检索后端 {out.get('backend_used')}）")
    if args.show_schema:
        print("\n--- 送进 prompt 的 schema ---")
        print(out.get("schema_text", ""))
        print("--- end ---\n")

    print(f"SQL：{out.get('sql')}")
    if out.get("history"):
        print(f"重试 {len(out['history'])} 次：")
        for h in out["history"]:
            print(f"  - {h['error'][:100]}")

    rows = out.get("rows", [])
    cols = out.get("columns", [])
    if out.get("exec_ok") and cols:
        print(f"\n结果（{len(rows)} 行）：")
        print(" | ".join(cols))
        for r in rows[: args.rows]:
            print(" | ".join("" if v is None else str(v) for v in r))
        if len(rows) > args.rows:
            print(f"... 省略 {len(rows) - args.rows} 行")

    print(f"\n结论：{out.get('answer')}")
    print(f"耗时：全流程 {total_ms:.0f} ms（其中 SQL 执行 {out.get('elapsed_ms', 0)} ms）")


if __name__ == "__main__":
    main()
