"""
从 SQLite 里"反射"出 schema，并合并数据字典（docs/schema_meta.json）。

为什么要反射而不是硬编码 DDL：
    换一份库（BIRD 数据集、公司真实库）时零改动即可跑，这是 demo 和工具的分界线。

反射出来的每张表包含：
    - 列名 / 类型 / 是否主键 / 是否非空
    - 外键（JOIN 的依据，也是"自动补邻居表"的依据）
    - 行数（模型据此判断该表是主表还是流水表）
    - 低基数列的取值样例（让模型知道 status 里到底有哪些字面量）
    - 业务描述与同义词（来自数据字典，解决"销售额"到底指哪一列）
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import config

SAMPLE_LIMIT = 8          # 每列最多展示几个样例值
SAMPLE_MAX_CARDINALITY = 20   # 只有基数 <= 20 的列才取样例，避免把长文本塞进 prompt


@dataclass
class Table:
    name: str
    columns: list[dict[str, Any]] = field(default_factory=list)
    fks: list[tuple[str, str, str]] = field(default_factory=list)  # (本表列, 目标表, 目标列)
    row_count: int = 0
    desc: str = ""
    synonyms: list[str] = field(default_factory=list)
    column_desc: dict[str, str] = field(default_factory=dict)
    samples: dict[str, list[str]] = field(default_factory=dict)

    def column_names(self) -> list[str]:
        return [c["name"] for c in self.columns]

    def render(self, with_samples: bool = True) -> str:
        """渲染成 prompt 里的一段文本。信息密度优先，别用 JSON（token 更贵）。"""
        head = f"### {self.name}"
        if self.desc:
            head += f" —— {self.desc}"
        lines = [head]
        if self.synonyms:
            lines.append(f"同义词：{'、'.join(self.synonyms)}")

        cols = []
        for c in self.columns:
            piece = f"{c['name']} {c['type']}"
            if c["pk"]:
                piece += " PK"
            cd = self.column_desc.get(c["name"])
            if cd:
                piece += f"  // {cd}"
            if with_samples and c["name"] in self.samples:
                piece += f"  取值：{', '.join(self.samples[c['name']])}"
            cols.append(piece)
        lines.append("列：" + "；".join(cols))

        if self.fks:
            lines.append("外键：" + "；".join(f"{a}->{b}.{c}" for a, b, c in self.fks))
        lines.append(f"行数：{self.row_count}")
        return "\n".join(lines)


@dataclass
class Schema:
    tables: dict[str, Table]
    metrics: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def render(self, names: list[str] | None = None, with_metrics: bool = True) -> str:
        names = names or list(self.tables)
        blocks = [self.tables[n].render() for n in names if n in self.tables]
        out = "\n\n".join(blocks)
        if with_metrics and self.metrics:
            out += "\n\n### 业务口径（务必遵守）\n" + "\n".join(
                f"- {k}：{v}" for k, v in self.metrics.items()
            )
        if with_metrics and self.notes:
            out += "\n\n### 注意事项\n" + "\n".join(f"- {n}" for n in self.notes)
        return out


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _load_meta(meta_path: Path | None) -> dict:
    if not meta_path or not Path(meta_path).exists():
        return {}
    return json.loads(Path(meta_path).read_text(encoding="utf-8"))


def load_schema(db_path: str | None = None, meta_path: Path | None = None,
                with_samples: bool = True) -> Schema:
    db_path = db_path or config.DB_PATH
    meta_path = meta_path or config.SCHEMA_META_PATH
    meta = _load_meta(meta_path)
    meta_tables = meta.get("tables", {})

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        names = [
            r[0]
            for r in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        tables: dict[str, Table] = {}
        for name in names:
            t = Table(name=name)
            tinfo = meta_tables.get(name, {})
            t.desc = tinfo.get("desc", "")
            t.synonyms = tinfo.get("synonyms", [])
            t.column_desc = tinfo.get("columns", {})

            for _cid, col, ctype, notnull, _dflt, pk in cur.execute(
                f"PRAGMA table_info({_quote(name)})"
            ):
                t.columns.append(
                    {"name": col, "type": (ctype or "TEXT").upper(),
                     "pk": bool(pk), "notnull": bool(notnull)}
                )

            for row in cur.execute(f"PRAGMA foreign_key_list({_quote(name)})"):
                # (id, seq, table, from, to, on_update, on_delete, match)
                t.fks.append((row[3], row[2], row[4] or ""))

            t.row_count = cur.execute(f"SELECT COUNT(*) FROM {_quote(name)}").fetchone()[0]

            if with_samples and t.row_count:
                _collect_samples(cur, t)
            tables[name] = t
    finally:
        conn.close()

    return Schema(tables=tables, metrics=meta.get("metrics", {}), notes=meta.get("notes", []))


def _collect_samples(cur: sqlite3.Cursor, t: Table) -> None:
    for c in t.columns:
        if c["type"] not in ("TEXT", "") or c["pk"]:
            continue
        col = _quote(c["name"])
        try:
            distinct = cur.execute(
                f"SELECT COUNT(DISTINCT {col}) FROM {_quote(t.name)}"
            ).fetchone()[0]
            if 0 < distinct <= SAMPLE_MAX_CARDINALITY:
                vals = [
                    str(r[0])
                    for r in cur.execute(
                        f"SELECT DISTINCT {col} FROM {_quote(t.name)} "
                        f"WHERE {col} IS NOT NULL LIMIT {SAMPLE_LIMIT}"
                    )
                ]
                if vals:
                    t.samples[c["name"]] = vals
        except sqlite3.Error:
            continue


def table_names(db_path: str | None = None) -> list[str]:
    conn = sqlite3.connect(f"file:{db_path or config.DB_PATH}?mode=ro", uri=True)
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
    finally:
        conn.close()


if __name__ == "__main__":
    schema = load_schema()
    print(f"共 {len(schema.tables)} 张表\n")
    print(schema.render(list(schema.tables)[:1]))
