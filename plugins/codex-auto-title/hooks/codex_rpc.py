"""Codex app-server JSON-RPC。标题读取和写入均使用官方接口。"""

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path

CLIENT_INFO = {"name": "codex-auto-title", "title": "codex-auto-title", "version": "0.1.0"}
DEFAULT_RPC_TIMEOUT = 25


class RpcError(RuntimeError):
    pass


class RpcDisconnected(RpcError):
    """The stdio peer closed the connection."""


class RpcResponseError(RpcError):
    def __init__(self, method, error):
        self.detail = error.get("message", "") if isinstance(error, dict) else ""
        super().__init__("%s: %s" % (method, json.dumps(error, ensure_ascii=False)[:300]))


def codex_bin():
    explicit = os.environ.get("CODEX_BIN")
    found = shutil.which(explicit or "codex")
    if not found:
        raise RpcError("找不到可执行的 Codex CLI；检查 PATH 或 CODEX_BIN")
    return found


class AppServer:
    """顺序请求共享一个阶段的时间预算。argv 仅用于隔离协议测试。"""

    def __init__(self, timeout=DEFAULT_RPC_TIMEOUT, argv=None):
        self.timeout = timeout
        self.argv = argv
        self.proc = None
        self.reader = None
        self.responses = queue.Queue()
        self.turn_events = queue.Queue()
        self.send_lock = threading.Lock()
        self.next_id = 0

    def reset_deadline(self, timeout=DEFAULT_RPC_TIMEOUT):
        self.deadline = time.monotonic() + timeout
        return self.deadline

    def __enter__(self):
        self.reset_deadline(self.timeout)
        try:
            self.proc = subprocess.Popen(
                self.argv or [codex_bin(), "app-server"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", bufsize=1,
            )
            self.reader = threading.Thread(target=self._read, daemon=True)
            self.reader.start()
            self.call("initialize", {"clientInfo": CLIENT_INFO,
                                     "capabilities": {"experimentalApi": True}})
            self._send({"method": "initialized", "params": {}})
            return self
        except Exception as exc:
            self.close()
            if isinstance(exc, RpcError):
                raise
            raise RpcError("app-server 启动失败: %s" % exc) from exc

    def __exit__(self, *_exc):
        self.close()

    def close(self):
        if self.proc is None:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        for action, timeout in ((None, 0.2), ("terminate", 0.5), ("kill", 1)):
            try:
                if action and self.proc.poll() is None:
                    getattr(self.proc, action)()
                if action != "kill":
                    timeout = min(timeout, max(0, self.deadline - time.monotonic()))
                self.proc.wait(timeout=timeout)
                break
            except subprocess.TimeoutExpired:
                continue
            except ProcessLookupError:
                self.proc.wait(timeout=1)
                break
        if self.reader:
            self.reader.join(timeout=1)
        if self.proc.stdout and (not self.reader or not self.reader.is_alive()):
            self.proc.stdout.close()

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    message = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if not isinstance(message, dict):
                    continue
                if "id" in message and "method" in message:
                    # The title client supplies no tools, approvals or interactive input.
                    self._send({"id": message["id"], "error": {"code": -32601, "message": "Unsupported request"}})
                elif type(message.get("id")) is int:
                    self.responses.put(message)
                elif message.get("method") in ("item/completed", "turn/completed"):
                    # A notification can precede the turn/start acknowledgement.
                    self.turn_events.put(message)
        except (OSError, UnicodeError, ValueError, RpcError):
            pass
        finally:
            self.responses.put(None)
            self.turn_events.put(None)

    def _send(self, message):
        try:
            with self.send_lock:
                self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
                self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise RpcDisconnected("app-server 连接已关闭") from exc

    def _receive(self, mailbox, method, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RpcError("app-server 请求超时: " + method)
        try:
            message = mailbox.get(timeout=remaining)
        except queue.Empty as exc:
            raise RpcError("app-server 请求超时: " + method) from exc
        if message is None:
            # 退订可能先观察到 EOF；随后复用连接的最终读名也应立即收到断连。
            mailbox.put(None)
            raise RpcDisconnected("app-server 在响应前退出: " + method)
        return message

    def call(self, method, params=None, *, timeout=None):
        self.next_id += 1
        rid = self.next_id
        now = time.monotonic()
        deadline = self.deadline if timeout is None else min(self.deadline, now + timeout)
        if now >= deadline:
            raise RpcError("app-server 请求超时: " + method)
        self._send({"method": method, "id": rid, "params": params or {}})
        while True:
            response = self._receive(self.responses, method, deadline)
            if response["id"] != rid:
                continue
            if "error" in response:
                raise RpcResponseError(method, response["error"])
            if "result" not in response:
                raise RpcError("app-server 响应缺少 result: " + method)
            return response["result"]

    def read_thread(self, thread_id):
        result = self.call("thread/read", {"threadId": thread_id, "includeTurns": False})
        thread = result.get("thread") if isinstance(result, dict) else None
        if not isinstance(thread, dict) or thread.get("id") != thread_id:
            raise RpcError("thread/read 返回无效的 thread")
        # 本机 0.153.4 生成的 schema：name 是可选的 string/null。
        if thread.get("name") is not None and not isinstance(thread["name"], str):
            raise RpcError("thread/read 返回无效的 name")
        return thread

    def read_name(self, thread_id):
        return self.read_thread(thread_id).get("name") or None

    def set_name(self, thread_id, name):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("empty title")
        self.call("thread/name/set", {"threadId": thread_id, "name": name})

    def stop_hook_enabled(self, cwd, source_path):
        """按原工作目录查询当前生效的插件 hook。Marketplace 停用会移除这项注册。"""
        listing = self.call("hooks/list", {"cwds": [cwd]} if cwd else {})
        return any(h["enabled"] and h["source"] == "plugin" and h["eventName"] == "stop"
                   and Path(h["sourcePath"]).resolve() == source_path
                   for entry in listing["data"] for h in entry["hooks"])

    def _fork_at_turn(self, source, turn_id, model):
        cwd = source.get("cwd")
        result = self.call("config/read", {"cwd": cwd, "includeLayers": False})
        settings = result.get("config") if isinstance(result, dict) else None
        servers = settings.get("mcp_servers", {}) if isinstance(settings, dict) else None
        if not isinstance(servers, dict):
            raise RpcError("Cannot read the fork's MCP configuration")
        config = {"features." + flag: False for flag in (
            "hooks", "plugins", "apps", "goals", "enable_fanout", "multi_agent_v2",
            "code_mode", "code_mode_only", "shell_tool", "unified_exec", "image_generation",
            "request_permissions_tool", "standalone_web_search", "shell_snapshot",
        )}
        config.update({"agents.enabled": False, "web_search": "disabled",
                       "mcp_servers": {name: {"enabled": False} for name in servers}})
        params = {"threadId": source["id"], "lastTurnId": turn_id, "ephemeral": True,
                  "excludeTurns": True, "approvalPolicy": "never", "permissions": ":read-only",
                  "runtimeWorkspaceRoots": [], "config": config, "cwd": cwd,
                  "model": model or source.get("model"), "modelProvider": source.get("modelProvider")}
        # Stop runs before Codex commits the final turn. Only retry a refused snapshot,
        # never an ambiguous response or a model request.
        ready_by = min(self.deadline, time.monotonic() + 20)
        pause = 0.05
        while True:
            try:
                result = self.call("thread/fork", params)
                break
            except RpcResponseError as exc:
                if exc.detail not in ("turn not found: " + turn_id,
                                      "lastTurnId '%s' identifies an in-progress turn" % turn_id):
                    raise
                remaining = ready_by - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(pause, remaining))
                pause = min(0.5, pause * 2)
        child = result.get("thread") if isinstance(result, dict) else None
        if (not isinstance(child, dict) or child.get("ephemeral") is not True
                or child.get("forkedFromId") != source["id"]
                or not isinstance(child.get("id"), str) or not child["id"] or child["id"] == source["id"]):
            raise RpcError("Codex did not return an ephemeral fork of the requested thread")
        return child["id"], result.get("sandbox")

    def generate_title(self, source, turn_id, model, prompt, *, still_needed):
        child, sandbox = self._fork_at_turn(source, turn_id, model)
        try:
            if not isinstance(sandbox, dict) or sandbox.get("type") != "readOnly":
                raise RpcError("Title fork did not start with read-only permissions")
            if not still_needed():
                return None
            result = self.call("turn/start", {"threadId": child, "input": [{"type": "text", "text": prompt}],
                                              "effort": source.get("reasoningEffort"), "environments": []})
            turn = result.get("turn") if isinstance(result, dict) else None
            if not isinstance(turn, dict) or not isinstance(turn.get("id"), str) or not turn["id"]:
                raise RpcError("turn/start returned no title turn")
            text = ""
            while True:
                event = self._receive(self.turn_events, "title turn", self.deadline)
                data = event.get("params")
                if not isinstance(data, dict) or data.get("threadId") != child:
                    continue
                if event["method"] == "turn/completed":
                    done = data.get("turn")
                    if isinstance(done, dict) and done.get("id") == turn["id"]:
                        if done.get("status") != "completed":
                            raise RpcError("Title turn did not complete")
                        return text
                elif data.get("turnId") == turn["id"]:
                    item = data.get("item")
                    if (isinstance(item, dict) and item.get("type") == "agentMessage"
                            and item.get("phase") in (None, "final_answer")):
                        text = item.get("text") or ""
        finally:
            # This worker also closes its private stdio server on errors or timeout.
            try:
                self.call("thread/unsubscribe", {"threadId": child}, timeout=1)
            except RpcError:
                pass
