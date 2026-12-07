"""
评测集自检：不调用任何大模型，2 秒出结果。

改完题库先跑这个。它能抓出三类问题：
1. gold_sql 本身跑不通（列名改了、表没了）；
2. gold_sql 返回空结果——大概率是 WHERE 条件的字面量写错了，
   这种题会让所有模型都"答错"，把准确率整体拉低 4 个点还找不到原因；
3. gold_sql 引用了 schema 里不存在的表。

用法：
    python eval/check_dataset.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config                                    # noqa: E402
from src.executor import execute                 # noqa: E402
from src.schema_loader import load_schema        # noqa: E402
from src.sql_guard import extract_tables         # noqa: E402


def load_dataset(path: Path | None = None) -> list[dict]:
    path = path or config.EVAL_DATASET
    items = []
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise SystemExit(f"第 {i} 行不是合法 JSON：{e}")
    return items


def main() -> None:
    dataset = load_dataset()
    schema = load_schema()
    known = set(schema.tables)

    print(f"共 {len(dataset)} 题｜难度分布 ", end="")
    dist: dict[str, int] = {}
    for it in dataset:
        dist[it.get("difficulty", "?")] = dist.get(it.get("difficulty", "?"), 0) + 1
    print("，".join(f"{k}={v}" for k, v in sorted(dist.items())))

    problems = 0
    for it in dataset:
        tables = extract_tables(it["gold_sql"])
        unknown = [t for t in tables if t not in known]
        r = execute(it["gold_sql"])
        status = "OK  "
        detail = f"{r.row_count} 行"
        if unknown:
            status, detail = "BAD ", f"未知表：{unknown}"
            problems += 1
        elif not r.ok:
            status, detail = "BAD ", f"执行失败：{r.error}"
            problems += 1
        elif r.row_count == 0:
            status, detail = "EMPTY", "返回 0 行，检查字面量是否写错"
            problems += 1
        print(f"[{status}] {it['id']:<12} 表={','.join(tables):<40} {detail}")

    print("\n题库自检通过" if not problems else f"\n有 {problems} 题需要修")
    raise SystemExit(0 if not problems else 1)


if __name__ == "__main__":
    main()
