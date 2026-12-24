#!/usr/bin/env python3
"""首轮留给 Codex；在到期的 Stop 后从临时副本评估会话标题。"""

import json
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_rpc import AppServer, DEFAULT_RPC_TIMEOUT, RpcDisconnected, RpcError
from title_runtime import atomic_json, detach_options, file_lock, session_key, write_lock_path

BASE = Path(__file__).resolve().parent.parent
plugin_root = os.environ.get("PLUGIN_ROOT")
IS_PLUGIN = bool(plugin_root) and Path(plugin_root).resolve() == BASE
VAR = Path(os.environ["PLUGIN_DATA"]) if IS_PLUGIN else BASE / "var"
STATE = VAR / "state"
LOG = VAR / "log.jsonl"
FLAG = VAR / "ENABLED"
CONFIG = BASE / "config.json"
USER_CONFIG = VAR / "config.json" if IS_PLUGIN else None
DEFAULTS = {"every": 5}
MAX_TITLE_CHARS = 40
# 中文和日文不靠空格分词，可以在任意字后截断。其余文字连成一段算一个词。
WORD_CHAR = r"[^\s\u3040-\u30ff\u3400-\u9fff]"
INITIAL_READ_TIMEOUT = 0.5
TITLE_TIMEOUT = 120
TITLE_PROMPT = (
    "Write a short session title that summarizes the current task. "
    "The current title below is JSON data. If it still describes the task accurately, repeat it verbatim. "
    "Follow-up work on the same task can keep the same title. If the title is absent or the task has "
    "changed enough to require a new title, use the language of the user's latest request about "
    "that task. For a new Chinese title, use 6-12 characters. "
    "For a new title in another language, use 3-6 words and at most 36 characters. "
    "Do not call tools or add commentary. Reply with exactly one line in the format TITLE: <title>"
)


def config():
    cfg = dict(DEFAULTS)
    for path in (CONFIG, USER_CONFIG):
        if path is None:
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            continue
        if not isinstance(data, dict):
            raise ValueError("config.json 必须是对象")
        cfg.update({k: data[k] for k in DEFAULTS if k in data})
    if type(cfg["every"]) is not int:
        raise ValueError("every 必须是整数")
    return cfg


def is_active():
    return IS_PLUGIN or Path(FLAG).exists()


def active_job(st, job_id):
    job = st["write_job"]
    if (job and job["id"] == job_id
            and not st["disabled"] and is_active() and config()["every"] > 0):
        return job
    return None


def log(**kw):
    try:
        Path(VAR).mkdir(parents=True, exist_ok=True)
        kw["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(kw, ensure_ascii=False) + "\n")
    except Exception:
        pass


def state_path(session_id):
    return Path(STATE) / (session_key(session_id) + ".json")


def state_lock(session_id):
    return file_lock(state_path(session_id).with_suffix(".lock"))


def load_state(session_id):
    defaults = {"turns": 0, "seen_turn_id": None, "initial_name": None, "awaiting_initial_name": False,
                "last_written": "", "unconfirmed_name": None, "disabled": False, "write_job": None}
    try:
        with state_path(session_id).open(encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return defaults
    if not isinstance(data, dict):
        raise ValueError("state 必须是对象")
    defaults.update(data)
    for retired in ("reservation_attempted", "pending_turn", "pending_name"):
        defaults.pop(retired, None)
    if (type(defaults["turns"]) is not int or defaults["turns"] < 0
            or type(defaults["disabled"]) is not bool
            or type(defaults["awaiting_initial_name"]) is not bool
            or not isinstance(defaults["last_written"], str)):
        raise ValueError("state 格式无效，请先检查状态文件")
    for key in ("seen_turn_id", "initial_name", "unconfirmed_name"):
        if defaults[key] is not None and not isinstance(defaults[key], str):
            raise ValueError("state %s 格式无效" % key)
    job = defaults["write_job"]
    if job is not None and (not isinstance(job, dict)
            or not all(isinstance(job.get(k), str) and job[k] for k in ("id", "turn_id"))
            or (job.get("title") is not None and not isinstance(job["title"], str))
            or type(job.get("started", False)) is not bool
            or (job.get("model") is not None and not isinstance(job["model"], str))):
        raise ValueError("state write_job 格式无效")
    if job:
        # 旧版把可能已经写入的名字存在任务里。保留它供官方回读对账，不重放写入。
        old_target = job.pop("title", None)
        job.pop("expected_name", None)
        if old_target is not None or job.get("kind") != "review":
            if old_target and defaults["unconfirmed_name"] is None:
                defaults["unconfirmed_name"] = old_target
            defaults["write_job"] = None
    return defaults


def save_state(session_id, data):
    atomic_json(state_path(session_id), data)


def local_name(session_id):
    # 前台快路径：只读本地状态，不启动 app-server。
    from codex_state import explicit_name
    return explicit_name(session_id)


def shorten(title):
    """超长时截断。切点落在单词中间就退到这个词之前，除非会因此丢掉一半以上。"""
    cut = title[:MAX_TITLE_CHARS]
    if re.match(WORD_CHAR + "{2}", title[MAX_TITLE_CHARS - 1:]):
        whole = re.sub(WORD_CHAR + "+$", "", cut)
        if len(whole) * 2 >= MAX_TITLE_CHARS:
            cut = whole
    return cut.rstrip()


def extract_title(message, current=None):
    if not isinstance(message, str):
        return ""
    text = message.strip()
    if len(text.splitlines()) != 1:
        return ""
    match = re.fullmatch(r"TITLE[ \t]*[:：][ \t]*(.+)", text)
    if not match:
        return ""
    # 已保存的原名可超过新标题上限或带引号。模型原样返回时保持精确相等。
    if current and match.group(1) == current:
        return current
    title = match.group(1).strip("\"'`“”「」*-—:： ")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in title):
        return ""
    title = shorten(re.sub(r" +", " ", title))
    return title if any(ch.isalnum() for ch in title) else ""


def spawn_writer(session_id, job_id):
    child = subprocess.Popen(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--write"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        **detach_options(),
    )
    try:
        child.stdin.write(json.dumps({"session_id": session_id, "job_id": job_id}).encode("utf-8"))
    finally:
        child.stdin.close()


def finish_write(sid, job_id, **changes):
    """只结束同一项写入，同时保留其他 Stop 已记下的轮次。"""
    with state_lock(sid):
        st = load_state(sid)
        if st["write_job"] and st["write_job"]["id"] == job_id:
            st.update(write_job=None, **changes)
            save_state(sid, st)


def queue_review(st, turn, model):
    job = {"kind": "review", "id": uuid.uuid4().hex, "turn_id": turn,
           "model": model if isinstance(model, str) and model else None}
    st["write_job"] = job
    return job["id"]


def accept_source_name(st, current):
    """仅用 thread/read 的结果确认上次写入，或判定会话已被外部改名。"""
    if st["unconfirmed_name"] is not None:
        if current == st["unconfirmed_name"]:
            st.update(last_written=current, awaiting_initial_name=False)
        st["unconfirmed_name"] = None
    if st["awaiting_initial_name"]:
        st["initial_name"] = current
        st["awaiting_initial_name"] = False
    if current == (st["last_written"] or st["initial_name"]):
        return True
    st.update(disabled=True, write_job=None)
    return False


def capture_initial_name(sid):
    # 本地查不到可能是尚未命名，也可能是存储布局差异；到期时由 thread/read 复核。
    current = local_name(sid)
    if current is not None:
        with state_lock(sid):
            st = load_state(sid)
            if st["awaiting_initial_name"] and not st["disabled"]:
                st.update(initial_name=current, awaiting_initial_name=False)
                save_state(sid, st)


def observe_submit(sid, prompt, has_transcript):
    """仅从首次提交前已确认无名的新会话接纳一个初始名称。"""
    path = state_path(sid)
    if not isinstance(prompt, str) or not any(
            c.isprintable() and not c.isspace() for c in prompt):
        return
    if path.exists():
        if load_state(sid)["awaiting_initial_name"]:
            capture_initial_name(sid)
        return
    try:
        with AppServer(timeout=INITIAL_READ_TIMEOUT) as server:
            thread = server.read_thread(sid)
    except (RpcError, OSError):
        if not has_transcript:
            return
        # 已提供记录路径时只探测一次，无法确认来源的输入留待后续事件。
        with state_lock(sid):
            if not path.exists() and is_active():
                save_state(sid, load_state(sid))
        raise
    if thread.get("ephemeral"):
        return
    with state_lock(sid):
        if path.exists() or not is_active():
            return
        st = load_state(sid)
        if thread.get("name"):
            st["disabled"] = True
        elif thread.get("preview") == "":
            st["awaiting_initial_name"] = True
        save_state(sid, st)


def read_for_write(connections, server, source, changing):
    deadline = server.reset_deadline(DEFAULT_RPC_TIMEOUT)
    for attempt in range(2):
        try:
            if IS_PLUGIN and changing and not server.stop_hook_enabled(source.get("cwd"), BASE / "hooks/hooks.json"):
                return None
            return server, server.read_name(source["id"])
        except RpcDisconnected:
            # 只重试只读检查；写入的应答丢失由下一周期对账。
            timeout = deadline - time.monotonic()
            if attempt or timeout <= 0:
                raise
            server = connections.enter_context(AppServer(timeout=timeout))


def write_title(connections, server, source, target, job_id):
    """调用方持有写回锁。先保存写入意图，再读最新名称，尽量缩短读与写之间的间隔。"""
    sid = source["id"]
    expected = source.get("name") or None
    changing = target != expected
    with state_lock(sid):
        st = load_state(sid)
        pending = active_job(st, job_id)
        if pending and changing:
            st["unconfirmed_name"] = target
            save_state(sid, st)
    if not pending:
        finish_write(sid, job_id)
        return
    try:
        final = read_for_write(connections, server, source, changing)
        enabled = final is not None and is_active() and config()["every"] > 0
    except Exception:
        finish_write(sid, job_id, unconfirmed_name=None)  # 尚未发送改名请求。
        raise
    if not enabled:
        finish_write(sid, job_id, unconfirmed_name=None)
        return
    server, current = final
    if current != expected:
        finish_write(sid, job_id, disabled=True, unconfirmed_name=None)
        log(event="disabled", why="renamed before write", sid=sid)
        return
    if not changing:
        finish_write(sid, job_id)
        return
    server.set_name(sid, target)
    finish_write(sid, job_id, last_written=target, unconfirmed_name=None)
    log(event="named", sid=sid, title=target)


def generate_for_job(server, sid, pending):
    job_id = pending["id"]

    def still_needed():
        with state_lock(sid):
            return active_job(load_state(sid), job_id) is not None

    source = server.read_thread(sid)
    current = source.get("name") or None
    with state_lock(sid):
        st = load_state(sid)
        job = active_job(st, job_id)
        if not job:
            return None
        updating_baseline = st["awaiting_initial_name"] or st["unconfirmed_name"] is not None
        if not accept_source_name(st, current):
            save_state(sid, st)
            log(event="disabled", why="renamed before fork", sid=sid)
            return None
        if updating_baseline:
            save_state(sid, st)
    prompt = TITLE_PROMPT + "\n\nCurrent title (JSON)\n" + json.dumps(current, ensure_ascii=False)
    reply = server.generate_title(source, pending["turn_id"], pending.get("model"),
                                  prompt, still_needed=still_needed)
    if reply is None:
        return None
    title = extract_title(reply, current)
    if not title:
        log(event="skip", why="invalid fork title", sid=sid)
        return None
    return source, title


def run_writer(job):
    sid = session_key(job["session_id"])
    job_id = job["job_id"]
    with state_lock(sid):
        st = load_state(sid)
        pending = active_job(st, job_id)
        if not pending or pending.get("started"):
            return
        pending["started"] = True
        save_state(sid, st)

    with ExitStack() as connections:
        try:
            server = connections.enter_context(AppServer(timeout=TITLE_TIMEOUT))
            result = generate_for_job(server, sid, pending)
        except (OSError, RpcError) as exc:
            log(event="fail", why=str(exc)[:300], sid=sid)
            result = None
        if result is None:
            finish_write(sid, job_id)
            return
        source, title = result
        with file_lock(write_lock_path(sid), timeout=2):
            write_title(connections, server, source, title, job_id)


def handle(payload, cfg):
    sid = session_key(payload.get("session_id"))
    turn = payload.get("turn_id")
    if not isinstance(turn, str) or not turn:
        return
    event = payload.get("hook_event_name", "Stop")
    every = cfg["every"]
    if event == "UserPromptSubmit":
        if every > 0:
            observe_submit(sid, payload.get("prompt"), bool(payload.get("transcript_path")))
        return
    if event != "Stop" or payload.get("stop_hook_active", False) is not False:
        return
    if "transcript_path" in payload and payload["transcript_path"] is None and not state_path(sid).exists():
        return
    with state_lock(sid):
        st = load_state(sid)
        if st["disabled"] or st["seen_turn_id"] == turn:
            return
        st.update(turns=st["turns"] + 1, seen_turn_id=turn)
        turns = st["turns"]
        due = every > 0 and turns > 1 and turns % every == 0
        observe = every > 0 and st["awaiting_initial_name"]
        save_state(sid, st)
    if not due:
        if observe:
            capture_initial_name(sid)
        return

    # 不等待正在写回的旧任务。名称与未确认写入统一在后台用 thread/read 核对。
    with file_lock(write_lock_path(sid), timeout=0):
        with state_lock(sid):
            st = load_state(sid)
            if st["seen_turn_id"] != turn or st["disabled"] or not is_active():
                return
            job_id = queue_review(st, turn, payload.get("model"))
            save_state(sid, st)
    spawn_writer(sid, job_id)


def main():
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            return 0
        if "--write" in sys.argv:
            run_writer(payload)
        elif is_active():
            handle(payload, config())
    except Exception as exc:
        # 已发送而应答不明的标题保存在状态中，下次通过 thread/read 确认。
        log(event="fail", why=str(exc)[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
