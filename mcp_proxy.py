#!/usr/bin/env python3
"""헤드리스 Claude(claude -p)가 보는 유일한 도구 서버(stdio MCP).
환경변수 AGENT_ROLE 의 도구만 보여 주고, 호출은 policy.execute 로 보낸다
→ 담당별 권한, 투자 관문 강제, 행동 4단계 확인, 로그가 SDK 방식과 똑같이 유지된다."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, policy

ROLE = os.environ.get("AGENT_ROLE", "finance")
game.set_cycle(os.environ.get("AGENT_CYCLE"))
_tools = None


def tools():
    global _tools
    if _tools is None:
        _tools = [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
                  for t in policy.tools_for(ROLE)]
    return _tools


def reply(i, result=None, error=None):
    m = {"jsonrpc": "2.0", "id": i}
    if error:
        m["error"] = error
    else:
        m["result"] = result
    sys.stdout.write(json.dumps(m, ensure_ascii=False) + "\n"); sys.stdout.flush()


for line in sys.stdin:
    if not line.strip():
        continue
    msg = json.loads(line)
    i, meth = msg.get("id"), msg.get("method")
    if i is None:  # 알림(notifications/*)은 답하지 않는다
        continue
    try:
        if meth == "initialize":
            reply(i, {"protocolVersion": msg["params"].get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "baso", "version": "1.0"}})
        elif meth == "tools/list":
            reply(i, {"tools": tools()})
        elif meth == "tools/call":
            p = msg["params"]
            names = {t["name"] for t in tools()}
            if p["name"] not in names:
                out = {"error": f"{ROLE} 담당에게 열리지 않은 도구: {p['name']}"}
            else:
                try:
                    out = policy.execute(ROLE, p["name"], p.get("arguments") or {})
                except Exception as e:
                    out = {"error": str(e)[:300]}
            err = isinstance(out, dict) and "error" in out
            reply(i, {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)[:8000]}], "isError": err})
        elif meth == "ping":
            reply(i, {})
        else:
            reply(i, error={"code": -32601, "message": f"unknown method {meth}"})
    except Exception as e:
        reply(i, error={"code": -32000, "message": str(e)[:300]})
