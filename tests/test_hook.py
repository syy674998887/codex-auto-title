import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from support import Backend, load_hook
import codex_rpc
import title_runtime


class HookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.hook = load_hook()
        values = {"VAR": root, "STATE": root / "state", "LOG": root / "log.jsonl",
                  "FLAG": root / "ENABLED", "CONFIG": root / "config.json",
                  "USER_CONFIG": None, "IS_PLUGIN": False}
        for key, value in values.items():
            self.hook.__dict__[key] = value
        self.hook.FLAG.touch()
        self.hook.CONFIG.write_text("{}")
        self.backend = Backend()
        for patcher in (patch.object(self.hook, "AppServer", self.backend.server),
                        patch.object(self.hook, "local_name", side_effect=lambda sid: self.backend.name),
                        patch.object(title_runtime, "codex_home", return_value=root / "codex")):
            patcher.start()
            self.addCleanup(patcher.stop)
        writer = patch.object(self.hook, "spawn_writer")
        self.spawn = writer.start()
        self.addCleanup(writer.stop)
        self.cfg = {"every": 5}

    def stop(self, turn, **fields):
        payload = {"hook_event_name": "Stop", "session_id": "sid", "turn_id": str(turn),
                   "stop_hook_active": False, "cwd": self.temp.name, **fields}
        self.assertIsNone(self.hook.handle(payload, self.cfg))

    def submit(self, prompt="查看项目", turn="turn1", **fields):
        return self.hook.handle({"hook_event_name": "UserPromptSubmit", "session_id": "sid",
                                 "turn_id": turn, "prompt": prompt, **fields}, self.cfg)

    def schedule(self, turn, **fields):
        count = self.spawn.call_count
        self.stop(turn, **fields)
        self.assertEqual(self.spawn.call_count, count + 1)

    def first_review(self, **fields):
        for n in range(1, 5):
            self.stop(n)
        self.schedule(5, **fields)

    def run_latest_writer(self):
        sid, job_id = self.spawn.call_args.args
        self.hook.run_writer({"session_id": sid, "job_id": job_id})

    def state(self):
        return self.hook.load_state("sid")

    def test_first_submit_and_first_reply_never_write_a_title(self):
        self.assertIsNone(self.submit("尚未获准的草稿"))
        self.assertIsNone(self.backend.name)
        self.assertTrue(self.state()["awaiting_initial_name"])
        with patch.object(self.hook, "AppServer", side_effect=AssertionError("duplicate first probe")):
            self.submit("再次提交")
        self.backend.preview = "已经接受的首句"
        self.stop(1)
        self.assertEqual(self.state()["turns"], 1)
        self.assertIsNone(self.state()["write_job"])
        self.assertEqual(self.backend.writes, [])
        self.assertEqual(self.backend.generated, [])
        self.spawn.assert_not_called()
        for path in (self.hook.state_path("sid"), self.hook.LOG):
            if path.exists():
                text = path.read_text()
                self.assertNotIn("尚未获准的草稿", text)
                self.assertNotIn("已经接受的首句", text)

    def test_native_title_then_keep_change_keep_at_five_ten_and_fifteen(self):
        self.submit()
        self.backend.name = "核对日历"
        for turn in range(1, 16):
            self.stop(turn, model="source-model", last_assistant_message="TITLE: 主聊天里的文字")
            if turn in (5, 10, 15):
                self.backend.fork_reply = "TITLE: " + ("核对日历" if turn == 5 else "修复导出乱码")
                with patch.object(self.hook, "AppServer", wraps=self.backend.server) as start:
                    self.run_latest_writer()
                start.assert_called_once_with(timeout=self.hook.TITLE_TIMEOUT)
            self.assertEqual(self.backend.writes, [] if turn < 10 else ["修复导出乱码"])
        self.assertEqual(self.state()["initial_name"], "核对日历")
        self.assertEqual(self.state()["last_written"], "修复导出乱码")
        self.assertEqual([(g[0], g[1], g[2]) for g in self.backend.generated],
                         [("sid", str(n), "source-model") for n in (5, 10, 15)])
        prompts = [g[3] for g in self.backend.generated]
        self.assertEqual([json.loads(p.splitlines()[-1]) for p in prompts],
                         ["核对日历", "核对日历", "修复导出乱码"])
        events = [json.loads(line) for line in self.hook.LOG.read_text().splitlines()]
        self.assertEqual([e["title"] for e in events if e["event"] == "named"], ["修复导出乱码"])

    def test_late_initial_name_is_observed_at_next_submit_then_manual_change_wins(self):
        self.submit()
        self.stop(1)
        self.backend.name = "首轮原生标题"
        self.submit("继续", "2")
        self.assertEqual(self.state()["initial_name"], "首轮原生标题")
        self.backend.name = "我手动起的"
        for n in range(2, 6):
            self.stop(n)
        self.run_latest_writer()
        self.assertTrue(self.state()["disabled"])
        self.assertEqual(self.backend.name, "我手动起的")
        self.assertEqual(self.backend.generated, [])

    def test_initial_observation_does_not_claim_preexisting_name(self):
        self.backend.name = "用户先前保存的标题"
        self.submit()
        self.backend.name = None
        for n in range(1, 7):
            self.stop(n)
        self.assertTrue(self.state()["disabled"])
        self.spawn.assert_not_called()

    def test_preexisting_history_never_adopts_a_later_external_name(self):
        self.backend.preview = "启用前就有的历史"
        self.submit("继续旧项目")
        self.assertFalse(self.state()["awaiting_initial_name"])
        self.backend.name = "后来手动命名"
        for n in range(1, 6):
            self.stop(n)
        self.run_latest_writer()
        self.assertTrue(self.state()["disabled"])
        self.assertEqual(self.backend.generated, [])

    def test_probe_failure_is_attempted_once_and_preserves_unknown_names(self):
        with patch.object(self.hook, "AppServer", side_effect=codex_rpc.RpcError("timeout")) as server:
            with self.assertRaises(codex_rpc.RpcError):
                self.submit(transcript_path="/known/rollout.jsonl")
            self.submit("下一条", transcript_path="/known/rollout.jsonl")
            server.assert_called_once_with(timeout=self.hook.INITIAL_READ_TIMEOUT)
        self.backend.name = "来源未知的名字"
        for n in range(1, 6):
            self.stop(n)
        self.run_latest_writer()
        self.assertTrue(self.state()["disabled"])
        self.assertEqual(self.backend.writes, [])

    def test_missing_initial_local_read_can_capture_native_name_via_rpc(self):
        self.submit()
        self.backend.name = "已保存的原生标题"
        with patch.object(self.hook, "local_name", return_value=None):
            self.first_review()
        self.run_latest_writer()
        self.assertEqual(self.state()["initial_name"], "已保存的原生标题")
        self.assertEqual(self.backend.writes, ["修改菜单"])
        prompt = self.backend.generated[0][3]
        self.assertEqual(json.loads(prompt.splitlines()[-1]), "已保存的原生标题")

    def test_stale_local_title_cannot_disable_a_session(self):
        self.submit()
        self.backend.name = "原生标题"
        self.first_review()
        self.run_latest_writer()
        for n in range(6, 10):
            self.stop(n)
        with patch.object(self.hook, "local_name", return_value="原生标题") as stale:
            self.schedule(10)
            self.run_latest_writer()
            stale.assert_not_called()
        self.assertFalse(self.state()["disabled"])
        self.assertEqual(len(self.backend.generated), 2)
        self.assertEqual(self.backend.writes, ["修改菜单"])

    def test_name_arriving_between_scheduling_and_fork_updates_write_expectation(self):
        self.submit()
        self.first_review()
        self.backend.name = "稍晚到达的首个标题"
        self.submit("下一条", "6")
        self.run_latest_writer()
        self.assertEqual(self.backend.writes, ["修改菜单"])
        self.assertFalse(self.state()["disabled"])

    def test_unchanged_existing_name_is_verbatim_even_if_quoted_or_long(self):
        original = '“' + "Mix  中英 " * 8 + '”'
        self.submit()
        self.backend.name = original
        self.backend.fork_reply = "TITLE: " + original
        self.first_review()
        self.run_latest_writer()
        self.assertEqual(self.backend.name, original)
        self.assertEqual(self.backend.writes, [])
        self.assertEqual(json.loads(self.backend.generated[0][3].splitlines()[-1]), original)
        self.assertIsNone(self.state()["write_job"])

    def test_first_observed_name_becomes_the_baseline_for_later_renames(self):
        self.submit()
        self.backend.name = "首个看到的名称"
        self.stop(1)
        self.assertEqual(self.state()["initial_name"], self.backend.name)
        self.assertFalse(self.state()["awaiting_initial_name"])
        self.backend.name = "随后发生的改名"
        for n in range(2, 6):
            self.stop(n)
        self.run_latest_writer()
        self.assertTrue(self.state()["disabled"])
        self.assertEqual(self.backend.generated, [])

    def test_inactive_schedule_or_missing_prompt_does_not_probe(self):
        for prompt in (None, "", " \n ", "\x00"):
            self.assertIsNone(self.submit(prompt))
        for interval in (0, -1):
            self.cfg["every"] = interval
            self.submit()
        self.assertEqual(self.backend.reads, 0)
        self.assertFalse(self.hook.state_path("sid").exists())

    def test_unreadable_or_ephemeral_source_leaves_no_state_locks_or_log(self):
        for unavailable in (True, False):
            with self.subTest(unavailable=unavailable):
                server = self.backend.server()
                with patch.object(self.hook, "AppServer", return_value=server), \
                        patch.object(server, "read_thread", return_value={"id": "sid", "ephemeral": True},
                                     side_effect=codex_rpc.RpcError("thread not loaded") if unavailable else None):
                    self.submit(transcript_path=None)
                    self.stop(1, transcript_path=None)
                self.assertFalse(self.hook.STATE.exists())
                self.assertFalse(self.hook.LOG.exists())
                self.spawn.assert_not_called()

    def test_null_transcript_with_readable_durable_source_can_still_be_reviewed(self):
        self.submit(transcript_path=None)
        self.backend.name = "原生标题"
        for n in range(1, 6):
            self.stop(n, transcript_path=None)
        self.run_latest_writer()
        self.assertEqual(self.state()["turns"], 5)
        self.assertEqual(self.state()["initial_name"], "原生标题")
        self.assertEqual(self.backend.writes, ["修改菜单"])

    def test_later_persistent_event_can_register_after_an_unknown_source(self):
        with patch.object(self.hook, "AppServer", side_effect=codex_rpc.RpcError("thread not loaded")):
            self.submit(transcript_path=None)
            self.submit()  # Older clients may omit transcript_path entirely.
        self.assertFalse(self.hook.STATE.exists())
        self.stop(1, transcript_path=None)
        self.submit(transcript_path="/confirmed/rollout.jsonl")
        self.assertTrue(self.state()["awaiting_initial_name"])
        self.assertFalse(self.state()["disabled"])

    def test_schedule_options_and_duplicate_events(self):
        for interval, expected in ((5, [5, 10, 15, 20]), (10, [10, 20]), (2, list(range(2, 22, 2))),
                                    (1, list(range(2, 22))), (0, []), (-1, [])):
            with self.subTest(interval=interval):
                self.hook.state_path("sid").unlink(missing_ok=True)
                self.backend.name = None
                self.cfg = {"every": interval}
                actual = []
                for n in range(1, 22):
                    before = self.spawn.call_count
                    self.stop(n)
                    after = self.spawn.call_count
                    self.stop(n)
                    self.assertEqual(self.spawn.call_count, after)
                    if after != before:
                        actual.append(n)
                        self.run_latest_writer()
                        self.stop(n)
                self.assertEqual(actual, expected)
                self.assertEqual(self.state()["turns"], 21)

    def test_upgrade_preserves_counts_and_ignores_retired_first_turn_work(self):
        for target in (None, "", "Codex session"):
            with self.subTest(target=target):
                self.hook.save_state("sid", {"turns": 4, "seen_turn_id": "4",
                    "last_written": "旧版标题", "pending_turn": "4", "pending_name": "旧版标题",
                    "write_job": {"id":"old", "turn_id":"1", "title":target, "expected_name":"Codex session"}})
                self.backend.name = "旧版标题"
                before = len(self.backend.generated)
                self.hook.run_writer({"session_id":"sid", "job_id":"old"})
                self.stop(4, stop_hook_active=True, last_assistant_message="TITLE: 旧版续写")
                self.assertEqual(len(self.backend.generated), before)
                self.schedule(5)
                self.run_latest_writer()
                self.assertEqual(self.backend.name, "修改菜单")
                self.assertEqual(self.state()["turns"], 5)
                self.assertNotIn("pending_turn", self.state())

    def test_upgrade_preserves_disabled_sessions_and_reconciles_uncertain_old_write(self):
        self.hook.save_state("sid", {"turns": 4, "disabled": True, "last_written": "此前手动改名"})
        self.stop(5)
        self.spawn.assert_not_called()
        self.hook.save_state("sid", {"turns": 4, "last_written": "旧名称",
            "write_job":{"id":"prior", "turn_id":"4", "title":"已写入", "expected_name":"旧名称"}})
        self.backend.name = "已写入"
        self.hook.run_writer({"session_id": "sid", "job_id": "prior"})
        self.assertEqual(self.backend.writes, [])
        self.schedule(5)
        self.assertEqual(self.state()["unconfirmed_name"], "已写入")
        self.backend.fork_reply = "TITLE: 已写入"
        self.run_latest_writer()
        self.assertEqual(self.state()["last_written"], "已写入")
        self.assertIsNone(self.state()["unconfirmed_name"])
        self.assertEqual(self.backend.writes, [])

    def test_other_stops_and_invalid_payloads_never_schedule(self):
        for extra in ({"turn_id":None}, {"stop_hook_active":"false"}, {"stop_hook_active":0},
                      {"stop_hook_active":True,"last_assistant_message":"TITLE: 其他 hook 的续写"},
                      {"hook_event_name":"SubagentStop"}):
            self.stop(1, **extra)
        self.spawn.assert_not_called()
        self.assertFalse(self.hook.state_path("sid").exists())

    def test_unsaved_review_job_never_starts_writer(self):
        save = self.hook.save_state
        def fail_on_job(sid, state):
            if state["write_job"]:
                raise PermissionError()
            save(sid, state)
        with patch.object(self.hook, "save_state", side_effect=fail_on_job), self.assertRaises(PermissionError):
            self.first_review()
        self.spawn.assert_not_called()

    def test_initial_persistence_failure_never_queries_model(self):
        with patch.object(self.hook, "save_state", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.submit()
        self.assertEqual(self.backend.generated, [])
        self.spawn.assert_not_called()

    def test_config_and_legacy_overrides(self):
        self.assertEqual(self.hook.config(), {"every": 5})
        self.assertEqual(json.loads((self.hook.BASE / "config.json").read_text()), self.hook.config())
        self.hook.CONFIG.write_text('{"first_turn":true,"every":7}')
        self.assertEqual(self.hook.config(), {"every": 7})
        override = self.hook.VAR / "override-config.json"
        override.write_text('{"first_turn":false,"every":3}')
        with patch.object(self.hook, "USER_CONFIG", override):
            self.assertEqual(self.hook.config(), {"every": 3})
        for data in ({"every": True}, {"every": 1.5}, []):
            self.hook.CONFIG.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                self.hook.config()

    def test_single_line_title_validation(self):
        for text in ("TITLE:\n菜单", "TITLE: 菜单\n补充", "TITLE: !!!", "TITLE: ", {}, "解释 TITLE: 菜单"):
            self.assertEqual(self.hook.extract_title(text), "")
        self.assertEqual(self.hook.extract_title("TITLE： 修改菜单"), "修改菜单")
        self.assertEqual(len(self.hook.extract_title("TITLE: " + "标" * 60)), 40)

    def test_long_title_prefers_whole_words_when_at_least_half_fits(self):
        for text, expected in (
                # 前三条是真实模型写过的标题
                ("Rename photos by EXIF date with mtime fallback", "Rename photos by EXIF date with mtime"),
                ("Implement and test Okta SSO with SAML and OIDC", "Implement and test Okta SSO with SAML"),
                ("Check for unused and missing translation keys in CI", "Check for unused and missing translation"),
                # 正好 40 字符，不截断
                ("Set up and document mobile feature flags", "Set up and document mobile feature flags"),
                # 夹在中文里的英文词也不拆开
                ("标" * 33 + "TypeScript配置", "标" * 33),
                # 退到词首会丢掉一半以上时，直接截断
                ("修复" + "x" * 60, "修复" + "x" * 38)):
            self.assertEqual(self.hook.extract_title("TITLE: " + text), expected)

    def test_foreground_stop_does_not_start_app_server(self):
        with patch.object(self.hook, "AppServer", side_effect=AssertionError("foreground RPC")):
            self.first_review()

    def test_fork_and_write_use_one_process_with_a_fresh_write_deadline(self):
        self.first_review()
        server = codex_rpc.AppServer(self.hook.TITLE_TIMEOUT, [
            sys.executable, "-B", str(Path(__file__).with_name("fake_codex.py"))])
        generate = server.generate_title

        def use_generation_budget(*args, **kwargs):
            answer = generate(*args, **kwargs)
            server.deadline = 0  # Simulate a title returned at the end of the generation budget.
            return answer

        with patch.object(self.hook, "AppServer", side_effect=[server]) as start, \
                patch.object(server, "generate_title", side_effect=use_generation_budget), \
                patch.object(server, "call", wraps=server.call) as rpc:
            self.run_latest_writer()
        start.assert_called_once_with(timeout=self.hook.TITLE_TIMEOUT)
        calls = [(c.args[0], c.args[1].get("threadId")) for c in rpc.call_args_list]
        self.assertEqual(calls, [
            ("initialize", None), ("thread/read", "sid"), ("config/read", None),
            ("thread/fork", "sid"), ("turn/start", "child"), ("thread/unsubscribe", "child"),
            ("thread/read", "sid"), ("thread/name/set", "sid"),
        ])
        self.assertEqual(self.state()["last_written"], "正确标题")
        self.assertIsNotNone(server.proc.poll())
        self.assertFalse(server.reader.is_alive())

    def test_disconnect_before_final_read_rechecks_name_without_generating_again(self):
        self.first_review()
        first, replacement = self.backend.server(), self.backend.server()
        read = first.read_name

        def lose_connection_after_generation(sid):
            if self.backend.generated:
                raise codex_rpc.RpcDisconnected("closed")
            return read(sid)

        with patch.object(self.hook, "AppServer", side_effect=[first, replacement]) as start, \
                patch.object(first, "read_name", side_effect=lose_connection_after_generation), \
                patch.object(replacement, "read_name", wraps=replacement.read_name) as recheck:
            self.run_latest_writer()
        self.assertEqual(start.call_count, 2)
        remaining = start.call_args.kwargs["timeout"]
        self.assertGreater(remaining, 0)
        self.assertLessEqual(remaining, codex_rpc.DEFAULT_RPC_TIMEOUT)
        recheck.assert_called_once_with("sid")
        self.assertEqual(len(self.backend.generated), 1)
        self.assertEqual(self.backend.writes, ["修改菜单"])

    def test_writer_read_error_never_writes(self):
        self.first_review()
        self.backend.on_read = lambda: (_ for _ in ()).throw(codex_rpc.RpcError("offline"))
        self.run_latest_writer()
        self.assertEqual(self.backend.writes, [])
        self.assertFalse(self.state()["disabled"])
        self.assertIsNone(self.state()["write_job"])
        self.assertEqual(self.backend.generated, [])

    def test_local_miss_still_checks_manual_name_before_generating(self):
        self.backend.name = "用户标题"
        with patch.object(self.hook, "local_name", return_value=None):
            self.first_review()
        self.run_latest_writer()
        self.assertEqual(self.backend.generated, [])
        self.assertEqual(self.backend.name, "用户标题")
        self.assertTrue(self.state()["disabled"])

    def test_manual_rename_during_generation_wins_even_if_it_matches_the_result(self):
        self.first_review()
        self.backend.on_generate = lambda: setattr(self.backend, "name", "修改菜单")
        self.run_latest_writer()
        self.assertEqual(self.backend.writes, [])
        self.assertTrue(self.state()["disabled"])

    def test_manual_rename_while_saving_intent_is_seen_by_the_final_read(self):
        self.first_review()
        save = self.hook.save_state
        def rename_on_saved_intent(sid, st):
            save(sid, st)
            if st["unconfirmed_name"] == "修改菜单":
                self.backend.name = "用户刚改过"
        with patch.object(self.hook, "save_state", side_effect=rename_on_saved_intent):
            self.run_latest_writer()
        self.assertEqual(self.backend.name, "用户刚改过")
        self.assertEqual(self.backend.writes, [])
        self.assertTrue(self.state()["disabled"])
        self.assertIsNone(self.state()["unconfirmed_name"])

    def test_marketplace_disable_blocks_inflight_write_on_the_same_connection(self):
        self.first_review()
        server = self.backend.server()
        with patch.object(self.hook, "IS_PLUGIN", True), \
                patch.object(self.hook, "AppServer", return_value=server) as start, \
                patch.object(server, "stop_hook_enabled", create=True, return_value=False) as enabled:
            self.run_latest_writer()
        start.assert_called_once_with(timeout=self.hook.TITLE_TIMEOUT)
        enabled.assert_called_once()
        self.assertEqual(self.backend.writes, [])
        self.assertIsNone(self.state()["unconfirmed_name"])
        self.assertIsNone(self.state()["write_job"])
        self.assertFalse(self.state()["disabled"])

    def test_new_turn_state_survives_writer_commit(self):
        self.first_review()
        self.backend.on_set = lambda: self.stop(6)
        self.run_latest_writer()
        self.assertEqual((self.state()["turns"], self.state()["seen_turn_id"]), (6, "6"))
        self.assertEqual(self.state()["last_written"], "修改菜单")

    def test_stale_writer_cannot_write(self):
        self.first_review()
        state = self.state()
        old_id = state["write_job"]["id"]
        state["write_job"]["id"] = "newer"
        self.hook.save_state("sid", state)
        self.hook.run_writer({"session_id": "sid", "job_id": old_id})
        self.assertEqual(self.backend.generated, [])
        self.assertEqual(self.backend.writes, [])

    def test_disable_before_writer_prevents_write(self):
        self.first_review()
        self.hook.FLAG.unlink()
        self.run_latest_writer()
        self.assertEqual(self.backend.generated, [])
        self.assertEqual(self.backend.writes, [])

    def test_disable_during_generation_suppresses_write(self):
        self.first_review()
        self.backend.on_generate = self.hook.FLAG.unlink
        self.run_latest_writer()
        self.assertEqual(self.backend.writes, [])
        self.assertIsNone(self.state()["write_job"])

    def test_disabled_schedule_after_fork_spends_no_quota(self):
        self.first_review()
        self.backend.on_fork = lambda: self.hook.CONFIG.write_text('{"every":0}')
        self.run_latest_writer()
        self.assertEqual(self.backend.generated, [])
        self.assertEqual(self.backend.writes, [])
        self.assertIsNone(self.state()["write_job"])

    def test_same_job_cannot_generate_twice(self):
        self.first_review()
        self.backend.on_generate = self.run_latest_writer
        self.run_latest_writer()
        self.run_latest_writer()
        self.assertEqual(len(self.backend.generated), 1)
        self.assertEqual(self.backend.writes, ["修改菜单"])

    def test_newer_scheduled_turn_supersedes_a_slow_fork(self):
        self.cfg["every"] = 1
        self.stop(1)
        self.schedule(2)
        self.backend.on_generate = lambda: self.schedule(3)
        self.run_latest_writer()
        self.assertEqual(self.backend.writes, [])
        self.backend.on_generate = None
        self.backend.fork_reply = "TITLE: 后一轮"
        self.run_latest_writer()
        self.assertEqual(self.backend.writes, ["后一轮"])
        self.assertEqual([g[1] for g in self.backend.generated], ["2", "3"])

    def test_fork_or_format_failure_keeps_existing_title(self):
        self.submit()
        self.backend.name = "原生标题"
        self.first_review()
        def fail():
            raise codex_rpc.RpcError("fork failed")
        self.backend.on_generate = fail
        self.run_latest_writer()
        self.backend.on_generate = None
        self.backend.fork_reply = "无效的格式"
        for n in range(6, 11):
            self.stop(n)
        self.run_latest_writer()
        self.assertEqual(self.backend.writes, [])
        self.assertEqual(self.backend.name, "原生标题")
        self.assertIsNone(self.state()["write_job"])

    def test_uncertain_rpc_success_is_reconciled(self):
        self.cfg["every"] = 1
        self.stop(1)
        self.schedule(2)
        self.backend.on_set = lambda: (_ for _ in ()).throw(codex_rpc.RpcDisconnected("lost reply"))
        with patch.object(self.hook, "AppServer", wraps=self.backend.server) as start:
            with self.assertRaises(codex_rpc.RpcDisconnected):
                self.run_latest_writer()
        start.assert_called_once_with(timeout=self.hook.TITLE_TIMEOUT)
        self.assertEqual(self.state()["unconfirmed_name"], "修改菜单")
        self.assertEqual(self.backend.writes, ["修改菜单"])
        self.backend.on_set = None
        with patch.object(self.hook, "local_name", return_value=None):
            self.schedule(3)
            self.backend.on_read = lambda: (_ for _ in ()).throw(codex_rpc.RpcError("temporarily offline"))
            self.run_latest_writer()
            self.assertEqual(self.state()["unconfirmed_name"], "修改菜单")
            self.backend.on_read = None
            self.schedule(4)
            self.run_latest_writer()
        self.assertFalse(self.state()["disabled"])
        self.assertEqual(self.state()["last_written"], "修改菜单")
        self.assertIsNone(self.state()["unconfirmed_name"])
        self.assertEqual(self.backend.writes, ["修改菜单"])

    def test_uncertain_name_is_not_adopted_if_official_name_does_not_match(self):
        for current, manual in (("旧标题", False), ("手动新标题", True)):
            with self.subTest(current=current):
                self.hook.save_state("sid", {"turns": 4, "last_written": "旧标题",
                                            "unconfirmed_name": "未确认候选"})
                self.backend.name = current
                self.backend.fork_reply = "TITLE: 旧标题"
                before = len(self.backend.generated)
                self.schedule(5)
                self.run_latest_writer()
                self.assertEqual(self.state()["disabled"], manual)
                self.assertEqual(self.state()["last_written"], "旧标题")
                self.assertIsNone(self.state()["unconfirmed_name"])
                self.assertEqual(len(self.backend.generated) - before, 0 if manual else 1)
                self.assertEqual(self.backend.writes, [])

    def test_corrupt_state_is_preserved_and_fails_open(self):
        path = self.hook.state_path("sid")
        path.parent.mkdir()
        path.write_text("broken")
        with self.assertRaises(ValueError):
            self.stop(1)
        self.assertEqual(path.read_text(), "broken")
