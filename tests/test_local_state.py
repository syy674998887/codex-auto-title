import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import support  # 将被测插件的 hooks 目录加入模块搜索路径。
import codex_state


class LocalStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve() / "Codex #1 %20"
        root.mkdir()
        self.db = root / "state_5.sqlite"
        self.index = root / "session_index.jsonl"
        for patcher in (patch.object(codex_state, "STATE_DB", self.db),
                        patch.object(codex_state, "SESSION_INDEX", self.index)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_missing_stores_do_not_create_database(self):
        self.assertIsNone(codex_state.explicit_name("sid"))
        self.assertFalse(self.db.exists())

    def create_thread(self, name):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE threads (id TEXT, name TEXT)")
            db.execute("INSERT INTO threads VALUES (?, ?)", ("sid", name))
            db.commit()

    def test_read_only_database_in_path_with_uri_delimiters(self):
        self.create_thread("用户标题")
        before = self.db.read_bytes()
        self.assertEqual(codex_state.explicit_name("sid"), "用户标题")
        self.assertEqual(self.db.read_bytes(), before)

    def test_null_database_name_falls_back_to_latest_index_name(self):
        self.create_thread(None)
        rows = [{"id": "sid", "thread_name": "旧标题"},
                {"id": "other", "thread_name": "其他会话"},
                {"id": "sid", "thread_name": "新标题"}]
        self.index.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        self.assertEqual(codex_state.explicit_name("sid"), "新标题")

    def test_invalid_index_records_do_not_discard_last_valid_name(self):
        rows = [{"id": "sid", "thread_name": "有效标题"}, ["sid"],
                {"id": "sid", "thread_name": ["bad"]}]
        self.index.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        self.assertEqual(codex_state.explicit_name("sid"), "有效标题")

    def test_bad_database_still_uses_index(self):
        self.db.write_bytes(b"not sqlite")
        self.index.write_text('broken\n{"id":"sid","thread_name":"保留标题"}\n', encoding="utf-8")
        self.assertEqual(codex_state.explicit_name("sid"), "保留标题")
