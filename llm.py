#!/usr/bin/env python3
"""LLM 호출: Claude Code 헤드리스(claude -p) + 토큰 측정(계획 11-4).
로그인된 Claude Code 가 있는 컴퓨터에서 돌린다(API 키 불필요). 결과 JSON 의 usage·modelUsage 를 type=token 으로 기록."""
import json, os, subprocess, sys, tempfile
import game

MODELS = {"chief": "claude-opus-5-5", "invest": "claude-sonnet-5-5", "deal": "claude-sonnet-5-5",
          "finance": "claude-haiku-5-5", "ops": "claude-haiku-5-5", "repair": "claude-haiku-5-5"}
EFFORT = {"chief": "high", "invest": "medium", "deal": "medium", "finance": "low", "ops": "low", "repair": "low"}
MAX_TURNS = {"chief": 25, "invest": 12, "deal": 10, "finance": 6, "ops": 10, "repair": 2}
CLAUDE = os.environ.get("CLAUDE_BIN", "claude")
TIMEOUT = int(os.environ.get("CLAUDE_TIMEOUT", "900"))

_tot = {"in": 0, "out": 0, "cr": 0, "cw": 0, "calls": 0, "costUsd": 0.0}


def run(role, system, prompt, json_schema=None, cycle=None, dry=False):
    """claude -p 한 번 = 담당 한 명의 작업 한 번. 도구 루프는 Claude Code 가 돌리고, 도구는 mcp_proxy 만 보인다."""
    work = tempfile.mkdtemp(prefix=f"cc-{role}-")  # 빈 작업 폴더: CLAUDE.md 등 자동 로드 방지
    cfg = {"mcpServers": {"baso": {"command": sys.executable,
                                   "args": [os.path.join(game.HERE, "mcp_proxy.py")],
                                   "env": {"AGENT_ROLE": role, "AGENT_CYCLE": cycle or "",
                                           "AGENT_DRY": "1" if dry else "0",
                                           "BASO_MCP_URL": os.environ.get("BASO_MCP_URL", ""),
                                           "PATH": os.environ.get("PATH", "")}}}}
    cfg_path = os.path.join(work, "mcp.json")
    json.dump(cfg, open(cfg_path, "w"))
    cmd = [CLAUDE, "-p", prompt, "--output-format", "json", "--model", MODELS[role], "--effort", EFFORT[role],
           "--system-prompt", system, "--mcp-config", cfg_path, "--strict-mcp-config",
           "--tools", "", "--allowedTools", "mcp__baso", "--max-turns", str(MAX_TURNS[role]),
           "--no-session-persistence", "--disable-slash-commands", "--setting-sources", ""]
    if json_schema:
        cmd += ["--json-schema", json.dumps(json_schema)]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=work, timeout=TIMEOUT)
    try:
        r = json.loads(p.stdout)
    except Exception:
        game.log({"type": "evaluation", "subtype": "lesson", "role": role,
                  "note": f"claude -p 출력 해석 실패: {p.stdout[-300:]} {p.stderr[-300:]}"})
        return {"result": "", "error": "parse"}
    u = r.get("usage") or {}
    rec = {"type": "token", "role": role, "model": MODELS[role], "in": u.get("input_tokens", 0),
           "out": u.get("output_tokens", 0), "cacheRead": u.get("cache_read_input_tokens", 0),
           "cacheWrite": u.get("cache_creation_input_tokens", 0), "turns": r.get("num_turns"),
           "costUsd": r.get("total_cost_usd"), "modelUsage": r.get("modelUsage"),
           "isError": r.get("is_error"), "stop": r.get("stop_reason") or r.get("subtype")}
    game.log(rec)
    for k, kk in (("in", "in"), ("out", "out"), ("cr", "cacheRead"), ("cw", "cacheWrite")):
        _tot[k] += rec[kk] or 0
    _tot["calls"] += 1; _tot["costUsd"] += rec["costUsd"] or 0
    if r.get("is_error"):
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"claude -p 오류: {str(r.get('result'))[:300]}"})
    return r


def totals():
    return dict(_tot)
