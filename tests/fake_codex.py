"""仅用于协议回归的本地假服务，无模型、网络或用户配置。"""
import json
import sys
import time

mode = sys.argv[1] if len(sys.argv) > 1 else "normal"
name = None
calls = []


def notify(method, params):
    print(json.dumps({"method": method, "params": params}, ensure_ascii=False), flush=True)


for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request or "method" not in request:
        continue
    rid, method = request["id"], request["method"]
    params = request.get("params", {})
    if mode == "eof":
        break
    if mode == "timeout":
        time.sleep(10)
        break
    if mode == "handshake_error" and method == "initialize":
        print(json.dumps({"id": rid, "error": {"code": -1, "message": "denied"}}), flush=True)
        continue
    if mode == "missing_result":
        print(json.dumps({"id": rid}), flush=True)
        continue
    print("not json", flush=True)
    print("[]", flush=True)
    print(json.dumps({"method": "notification", "params": {"name": "中文通知"}}), flush=True)
    if method == "fixture/calls":
        result = calls
    elif method == "config/read":
        result = {"config": {"mcp_servers": {"from-user-profile": {"enabled": True}}}}
    elif method == "thread/fork":
        attempts = sum(m == method for m, _ in calls)
        if mode == "pending" and attempts < 2:
            calls.append((method, params))
            turn = params["lastTurnId"]
            reason = "turn not found: " + turn if not attempts else "lastTurnId '%s' identifies an in-progress turn" % turn
            print(json.dumps({"id": rid, "error": {"code": -32600, "message": reason}}), flush=True)
            continue
        result = {"thread": {"id": params["threadId"] if mode == "same-thread" else "child",
                             "forkedFromId": "another-parent" if mode == "wrong-parent" else params["threadId"],
                             "ephemeral": mode != "persisted-fork"},
                  "sandbox": {"type": "workspaceWrite" if mode == "writable-fork" else "readOnly"}}
        if mode == "unknown-sandbox":
            del result["sandbox"]
    elif method == "turn/start":
        # Emit events before acknowledging turn/start; inject unrelated messages on both sides.
        for child, turn, phase, text in (("child", "title-turn", "final_answer", "TITLE: 正确标题"),
                                          ("source", "title-turn", "final_answer", "TITLE: 原会话"),
                                          ("child", "other-turn", "final_answer", "TITLE: 其他轮次"),
                                          ("child", "title-turn", "commentary", "TITLE: 进度")):
            notify("item/completed", {"threadId": child, "turnId": turn,
                                       "item": {"type": "agentMessage", "phase": phase, "text": text}})
        notify("turn/completed", {"threadId": "child", "turn": {"id": "other-turn", "status": "failed"}})
        if mode != "no-completion":
            status = "failed" if mode == "failed-title" else "completed"
            notify("turn/completed", {"threadId": "child", "turn": {"id": "title-turn", "status": status}})
        result = {"turn": {"id": "title-turn"}}
    elif method == "thread/read":
        result = {"thread": {"id": request["params"]["threadId"], "name": name}}
    elif method == "thread/name/set":
        name = request["params"]["name"]
        result = {}
    else:
        result = {}
    if method != "fixture/calls":
        calls.append((method, params))
    print(json.dumps({"id": rid, "result": result}, ensure_ascii=False), flush=True)
