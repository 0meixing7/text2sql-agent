"""
SQL 安全校验 —— 只让 SELECT 过去。

三道防线，缺一不可：
1. **词法层**（本文件的 validate）：拒掉非 SELECT / 多语句 / DDL / 系统表。
   便宜、快、报错信息友好，能在调用数据库之前就拦下 99% 的越权。
2. **连接层**：数据库以 `mode=ro` 只读打开，物理上写不进去。
3. **执行层**：sqlite3 的 set_authorizer 在 C 层逐条审查每个动作，
   连 `SELECT * FROM sqlite_master` 都会被拒——这是正则做不到的。

为什么不用 sqlglot：
    它是可选依赖（`pip install sqlglot` 后可开启 AST 级校验），
    但真正的安全边界在 authorizer，词法层只是为了让报错更可读。
    Python 原生 sqlite3 已经够用，少一个依赖就少一处版本冲突。
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

import config

ALLOWED_STARTS = ("select", "with")

# 出现在任何位置都直接拒绝的关键字（已经剥掉字符串字面量和注释）
BANNED = {
    "insert", "update", "delete", "drop", "alter", "create", "replace",
    "attach", "detach", "pragma", "vacuum", "reindex", "trigger", "grant",
    "truncate", "into", "load_extension", "writable_schema",
}

SYSTEM_TABLES = {"sqlite_master", "sqlite_schema", "sqlite_temp_master"}

_TABLE_REF = re.compile(r'\b(?:from|join)\s+["\'`\[]?([A-Za-z_][A-Za-z0-9_]*)?', re.I)


@dataclass
class GuardResult:
    ok: bool
    sql: str = ""
    reason: str = ""
    tables: list[str] = field(default_factory=list)


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return sql


def _strip_strings(sql: str) -> str:
    """把 '...' 里的内容抹掉，避免 '删除订单' 这类中文值被当成关键字。"""
    return re.sub(r"'(?:''|[^'])*'", "''", sql)


def clean_sql(raw: str) -> str:
    """模型很爱输出 ```sql ... ``` 和末尾分号，先统一洗一遍。"""
    s = (raw or "").strip()
    fence = re.search(r"```(?:sql|sqlite)?\s*(.*?)```", s, flags=re.S | re.I)
    if fence:
        s = fence.group(1).strip()
    s = s.strip().strip(";").strip()
    return s


def extract_tables(sql: str) -> list[str]:
    body = _strip_strings(_strip_comments(sql))
    return [m.group(1) for m in _TABLE_REF.finditer(body) if m.group(1)]


def validate(sql: str, allowed_tables: tuple[str, ...] | list[str] | None = None) -> GuardResult:
    sql = clean_sql(sql)
    if not sql:
        return GuardResult(False, reason="SQL 为空")

    body = _strip_strings(_strip_comments(sql)).lower()

    # 1) 只允许单条语句（结尾的分号已在上一步剥掉）
    if ";" in body:
        return GuardResult(False, sql, "检测到多条语句，只允许单条 SELECT")

    # 2) 必须以 SELECT / WITH 开头
    if not body.lstrip().startswith(ALLOWED_STARTS):
        head = body.strip().split(None, 1)[0][:20] if body.strip() else "空"
        return GuardResult(False, sql, f"只允许查询语句，当前以 `{head}` 开头")

    # 3) 禁止写操作与危险函数
    words = set(re.findall(r"[a-z_][a-z0-9_]*", body))
    bad = sorted(words & BANNED)
    if bad:
        return GuardResult(False, sql, f"包含被禁止的关键字：{', '.join(bad)}")

    # 4) 系统表
    tables = extract_tables(sql)
    if config.FORBID_SYSTEM_TABLES:
        hit = [t for t in tables if t.lower() in SYSTEM_TABLES]
        if hit:
            return GuardResult(False, sql, f"不允许访问系统表：{', '.join(hit)}")

    # 5) 表白名单（可选）
    allow = tuple(allowed_tables if allowed_tables is not None else config.ALLOWED_TABLES)
    if allow:
        unknown = [t for t in tables if t not in allow]
        if unknown:
            return GuardResult(False, sql, f"表不在白名单内：{', '.join(unknown)}")

    return GuardResult(True, sql, tables=tables)


# ---------------------------- 执行层授权器 ----------------------------
_SQLITE_OK = getattr(sqlite3, "SQLITE_OK", 0)
_SQLITE_DENY = getattr(sqlite3, "SQLITE_DENY", 1)

_ACTION = {
    name: getattr(sqlite3, name)
    for name in dir(sqlite3)
    if name.startswith("SQLITE_") and isinstance(getattr(sqlite3, name), int)
}
_READ_ACTIONS = {
    _ACTION.get(n)
    for n in ("SQLITE_SELECT", "SQLITE_READ", "SQLITE_FUNCTION", "SQLITE_RECURSIVE",
              "SQLITE_TRANSACTION")
    if _ACTION.get(n) is not None
}


def _authorizer(action: int, arg1: str | None, arg2: str | None,
                _dbname: str | None, _source: str | None) -> int:
    if action not in _READ_ACTIONS:
        return _SQLITE_DENY
    # READ 的 arg1 是表名；即便词法层漏了，这里也读不到系统表
    if config.FORBID_SYSTEM_TABLES and arg1 and arg1.lower() in SYSTEM_TABLES:
        return _SQLITE_DENY
    return _SQLITE_OK


def harden(conn: sqlite3.Connection) -> sqlite3.Connection:
    """给连接装上保险。配合 mode=ro 的 URI 使用，双保险。"""
    conn.set_authorizer(_authorizer)
    return conn


if __name__ == "__main__":
    cases = [
        ("SELECT * FROM orders LIMIT 3", True),
        ("select count(*) from users", True),
        ("WITH t AS (SELECT 1) SELECT * FROM t", True),
        ("SELECT * FROM orders; DROP TABLE orders;", False),
        ("DELETE FROM orders", False),
        ("PRAGMA table_info(orders)", False),
        ("SELECT * FROM sqlite_master", False),
        ("SELECT * FROM orders WHERE status = '已删除订单'", True),
        ("```sql\nSELECT 1\n```", True),
        ("UPDATE users SET vip_level='铂金' WHERE user_id=1", False),
    ]
    failed = 0
    for sql, expect in cases:
        r = validate(sql)
        mark = "PASS" if r.ok == expect else "FAIL"
        failed += r.ok != expect
        print(f"[{mark}] ok={r.ok!s:<5} {sql[:55]:<57} {r.reason or r.tables}")
    print("\n全部通过" if not failed else f"\n{failed} 条不符合预期")
