"""
SQL 执行器：只读连接 + 超时中断 + 行数上限。

超时用 `set_progress_handler` 实现（Python 的 sqlite3 没有 query_timeout）：
SQLite 每执行 N 条虚拟机指令回调一次，回调里看墙钟是否超时，超时就返回非 0 让底层中断。
这比"起线程再 kill"干净得多，也不会留下半死连接。

⚠️ 一个 SQL 能让数据库跑很久，本身就是 DoS：
   `SELECT * FROM orders a, orders b, orders c` 是 17 亿行笛卡尔积。
   不加这道限制，界面上随便一个问句就能把服务打死。
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

import config
from src import sql_guard


@dataclass
class ExecResult:
    ok: bool
    sql: str = ""
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str = ""
    truncated: bool = False

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def to_dicts(self) -> list[dict]:
        return [dict(zip(self.columns, r)) for r in self.rows]


def connect_readonly(db_path: str | Path | None = None) -> sqlite3.Connection:
    p = Path(db_path or config.DB_PATH)
    if not p.exists():
        raise FileNotFoundError(f"数据库不存在：{p}\n先跑 python scripts/build_demo_db.py")
    # mode=ro：物理只读，任何写操作在打开层面就会失败
    conn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5)
    return sql_guard.harden(conn)


def execute(sql: str, db_path: str | Path | None = None, max_rows: int | None = None,
            timeout: float | None = None, skip_guard: bool = False) -> ExecResult:
    max_rows = max_rows or config.MAX_ROWS
    timeout = timeout or config.QUERY_TIMEOUT_SEC
    t0 = time.perf_counter()

    if not skip_guard:
        g = sql_guard.validate(sql)
        if not g.ok:
            return ExecResult(False, sql, error=f"安全校验未通过：{g.reason}",
                              elapsed_ms=(time.perf_counter() - t0) * 1000)
        sql = g.sql

    deadline = time.perf_counter() + timeout
    conn = connect_readonly(db_path)
    try:
        conn.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 2000)
        cur = conn.execute(sql)
        columns = [d[0] for d in (cur.description or [])]
        rows = cur.fetchmany(max_rows + 1)
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
        return ExecResult(True, sql, columns, [tuple(r) for r in rows],
                          (time.perf_counter() - t0) * 1000, truncated=truncated)
    except sqlite3.OperationalError as e:
        msg = str(e)
        if "interrupted" in msg.lower():
            msg = f"查询超过 {timeout:g}s 被中断（可能是笛卡尔积或缺少过滤条件）"
        return ExecResult(False, sql, error=msg, elapsed_ms=(time.perf_counter() - t0) * 1000)
    except sqlite3.Error as e:
        return ExecResult(False, sql, error=f"{type(e).__name__}: {e}",
                          elapsed_ms=(time.perf_counter() - t0) * 1000)
    finally:
        conn.close()


def explain(sql: str, db_path: str | Path | None = None) -> list[tuple]:
    """EXPLAIN QUERY PLAN，演示"为什么这条 SQL 慢"。"""
    conn = connect_readonly(db_path)
    try:
        return conn.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
    except sqlite3.Error as e:
        return [("error", str(e))]
    finally:
        conn.close()


if __name__ == "__main__":
    for q in [
        "SELECT COUNT(*) FROM orders",
        "SELECT * FROM orders; DROP TABLE orders",
        "SELECT * FROM users a, users b, users c",
    ]:
        r = execute(q)
        print(f"[{'OK ' if r.ok else 'ERR'}] {q[:50]:<52} "
              f"{r.row_count if r.ok else r.error[:60]}  {r.elapsed_ms:.0f}ms")
