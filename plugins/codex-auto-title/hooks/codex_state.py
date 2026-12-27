"""为新会话观察首个显式名称：先读 threads.name，缺失时再查 session_index.jsonl。

这些本地存储只提供初始线索。周期评估与写回通过 Codex 的 thread/read 核对原名。
"""

import json
import sqlite3
from contextlib import closing

from title_runtime import codex_home

CODEX_HOME = codex_home()
STATE_DB = CODEX_HOME / "state_5.sqlite"
SESSION_INDEX = CODEX_HOME / "session_index.jsonl"


def _name_column(session_id):
    """只读查询 threads.name。数据库不存在或不可读时回退到索引。"""
    try:
        # 先转义路径中的 #、?、% 等字符，再附加只读参数。
        with closing(sqlite3.connect(STATE_DB.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as conn:
            row = conn.execute("SELECT name FROM threads WHERE id=?", (session_id,)).fetchone()
    except (OSError, sqlite3.Error):
        return None
    return row[0] if row and isinstance(row[0], str) and row[0] else None


def _session_index_name(session_id):
    """索引追加写入，取同一会话最后一条有效的名称。"""
    found = None
    try:
        with SESSION_INDEX.open(encoding="utf-8") as fh:
            for line in fh:
                if session_id not in line:
                    continue  # 只解析可能属于该会话的行。
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get("id") != session_id:
                    continue
                name = entry.get("thread_name")
                if isinstance(name, str) and name:
                    found = name
    except (OSError, UnicodeError):
        return None
    return found


def explicit_name(session_id):
    """读取本地名称线索。是否手动改名由后台通过 thread/read 确认。"""
    return _name_column(session_id) or _session_index_name(session_id)
