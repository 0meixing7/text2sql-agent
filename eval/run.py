"""
三档配置对比评测。

    full       把 12 张表的完整 schema 全塞进 prompt（对照组，也是最贵的做法）
    rag        先用 schema 检索挑 4~6 张表，再生成（本项目的主方案）
    rag_repair rag + 执行失败后自修复（最多 3 次）

跑法：
    python eval/run.py                        # 三档全跑
    python eval/run.py --configs rag,rag_repair --limit 8
    python eval/run.py --out eval/results_2026-11-13.md

产物：eval/results_<时间戳>.md，表格可以直接贴进简历 / README。
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config                                             # noqa: E402
from eval.check_dataset import load_dataset               # noqa: E402
from eval.metrics import CaseResult, results_equal, summarize   # noqa: E402
from src.executor import execute                          # noqa: E402
from src.graph import build_graph                         # noqa: E402
from src.llm import get_llm                               # noqa: E402

CONFIGS = {
    "full":       {"max_repair": 0, "all_tables": True,  "desc": "全部 schema 塞 prompt"},
    "rag":        {"max_repair": 0, "all_tables": False, "desc": "schema 检索 top-k"},
    "rag_repair": {"max_repair": 3, "all_tables": False, "desc": "schema 检索 + 自修复"},
}


def run_config(name: str, cfg: dict, dataset: list[dict], llm, all_tables: list[str]) -> list[CaseResult]:
    graph = build_graph(checkpointer=None)     # 评测不需要记忆，省掉 checkpointer
    cases: list[CaseResult] = []

    for i, item in enumerate(dataset, 1):
        t0 = time.perf_counter()
        state, err = {}, ""
        # 接口超时是基础设施问题，不能算模型答错——重试两次，仍然失败才记为失败
        for _try in range(3):
            try:
                state = graph.invoke({
                    "question": item["question"],
                    "llm": llm,
                    "max_repair": cfg["max_repair"],
                    **({"tables": all_tables} if cfg["all_tables"] else {}),
                })
                err = ""
                break
            except Exception as e:             # noqa: BLE001 —— 单题崩了不能拖垮整轮评测
                state, err = {}, f"{type(e).__name__}: {e}"
                time.sleep(2)
        latency = (time.perf_counter() - t0) * 1000

        gold = execute(item["gold_sql"])
        pred_rows = state.get("rows", []) or []
        ok = results_equal(pred_rows, gold.rows) if (state.get("exec_ok") and gold.ok) else False
        reason = err or state.get("error", "")
        if not gold.ok:
            reason = f"gold_sql 执行失败：{gold.error}"

        cases.append(CaseResult(
            qid=item["id"], question=item["question"],
            difficulty=item.get("difficulty", "?"), ok=ok, reason=reason,
            attempts=state.get("attempt", 0), latency_ms=latency,
            prompt_chars=state.get("prompt_chars", 0) + len(state.get("sql") or ""),
            sql=state.get("sql") or "", gold_sql=item["gold_sql"],
            rows=len(pred_rows),
        ))
        flag = "✓" if ok else "✗"
        print(f"  [{flag}] {i:>2}/{len(dataset)} {item['id']:<12} "
              f"{latency:>7.0f}ms  attempts={state.get('attempt', 0)}  "
              f"{'' if ok else reason[:60]}")

    return cases


def render_report(all_results: dict[str, list[CaseResult]], meta: dict) -> str:
    lines = [
        "# Text2SQL 评测结果",
        "",
        f"- 时间：{meta['time']}",
        f"- 模型：{meta['model']}",
        f"- 数据库：`{meta['db']}`（{meta['n_tables']} 张表）",
        f"- 题库：{meta['n_cases']} 题（{meta['dist']}）",
        f"- schema 检索：`{meta['backend']}`",
        "",
        "## 总体",
        "",
        "| 配置 | 执行准确率 | easy | medium | hard | 平均延迟 | 平均 prompt | 平均重试 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, cases in all_results.items():
        s = summarize(cases)
        bd = s["by_difficulty"]
        def g(d):
            return f"{bd[d]['exec_accuracy']:.3f}" if d in bd else "-"
        lines.append(
            f"| {name}（{CONFIGS[name]['desc']}） | **{s['exec_accuracy']:.3f}** | "
            f"{g('easy')} | {g('medium')} | {g('hard')} | "
            f"{s['avg_latency_ms']:.0f} ms | {s['avg_prompt_chars']:.0f} 字符"
            f"（≈{int(s['avg_prompt_chars'] / 1.5)} token） | "
            f"{s['avg_attempts']:.2f} |"
        )

    for name, cases in all_results.items():
        bad = [c for c in cases if not c.ok]
        lines += ["", f"## 失败案例 · {name}（{len(bad)}/{len(cases)}）", ""]
        if not bad:
            lines.append("全部通过。")
            continue
        for c in bad:
            lines += [
                f"### {c.qid} · {c.difficulty}",
                "",
                f"- 问题：{c.question}",
                f"- 生成：`{(c.sql or '（空）')[:300]}`",
                f"- 参考：`{c.gold_sql[:300]}`",
                f"- 原因：{c.reason[:300] or '结果与参考不一致'}",
                "",
            ]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", default="full,rag,rag_repair")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    names = [n.strip() for n in args.configs.split(",") if n.strip() in CONFIGS]
    dataset = load_dataset()
    if args.limit:
        dataset = dataset[: args.limit]

    llm = get_llm()
    from src.schema_loader import load_schema

    schema = load_schema()
    all_tables = list(schema.tables)

    print(f"评测：{len(dataset)} 题 × {len(names)} 档配置｜模型 {config.LLM_MODEL}\n")
    results: dict[str, list[CaseResult]] = {}
    for name in names:
        print(f"== {name}：{CONFIGS[name]['desc']} ==")
        results[name] = run_config(name, CONFIGS[name], dataset, llm, all_tables)
        s = summarize(results[name])
        print(f"   → 执行准确率 {s['exec_accuracy']:.3f}，平均延迟 {s['avg_latency_ms']:.0f}ms\n")

    dist: dict[str, int] = {}
    for it in dataset:
        dist[it.get("difficulty", "?")] = dist.get(it.get("difficulty", "?"), 0) + 1
    meta = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "model": config.LLM_MODEL,
        "db": Path(config.DB_PATH).name,
        "n_tables": len(all_tables),
        "n_cases": len(dataset),
        "dist": "，".join(f"{k}={v}" for k, v in sorted(dist.items())),
        "backend": config.SCHEMA_RETRIEVAL_BACKEND,
    }
    report = render_report(results, meta)

    out = Path(args.out) if args.out else config.EVAL_DIR / \
        f"results_{datetime.now():%Y%m%d_%H%M}.md"
    out.write_text(report, encoding="utf-8")
    print(report.split("## 总体")[1].split("## 失败案例")[0].strip())
    print(f"\n报告已写入：{out}")


if __name__ == "__main__":
    main()
