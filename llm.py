#!/usr/bin/env python3
"""LLM 호출: Claude Code 헤드리스(claude -p) + 토큰 측정(계획 11-4).
로그인된 Claude Code 가 있는 컴퓨터에서 돌린다(API 키 불필요). 결과 JSON 의 usage·modelUsage 를 type=token 으로 기록."""
import datetime, json, os, subprocess, sys, tempfile
import game

MODELS = {"chief": "claude-opus-5-5", "invest": "claude-sonnet-5-5", "deal": "claude-sonnet-5-5",
          "finance": "claude-haiku-5-5", "ops": "claude-haiku-5-5", "repair": "claude-haiku-5-5"}
EFFORT = {"chief": "high", "invest": "medium", "deal": "medium", "finance": "low", "ops": "low", "repair": "low"}
MAX_TURNS = {"chief": 25, "invest": 12, "deal": 10, "finance": 6, "ops": 10, "repair": 2}
CLAUDE = os.environ.get("CLAUDE_BIN", "claude")
TIMEOUT = int(os.environ.get("CLAUDE_TIMEOUT", "900"))

# Langfuse(강의 15쪽, SDK v2 = langfuse<3). 이 에이전트는 LangChain 이 아니라 claude -p 를 부르므로
# CallbackHandler 대신 저수준 SDK 로 claude -p 한 번 = trace 1개 + generation 1개를 남긴다.
# 키(LANGFUSE_PUBLIC_KEY·LANGFUSE_SECRET_KEY)가 없거나 langfuse 가 없거나 서버가 안 되면 조용히 건너뛴다(게임은 계속).
LANGFUSE_HOST = os.environ.get("LANGFUSE_HOST", "https://langfuse.bluestar.games")
TEAM_ID = os.environ.get("TEAM_ID", "baso-contest-agent")
_lf = None  # None=아직 안 봄, False=꺼짐


def _langfuse():
    global _lf
    if _lf is None:
        _lf = False
        if os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"):
            try:
                from langfuse import Langfuse
                # 보내기는 뒤쪽 스레드가 하고, 끝날 때(atexit) 남은 것을 보낸다. 서버가 느려도 오래 붙잡지 않게 짧게.
                _lf = Langfuse(host=LANGFUSE_HOST, timeout=5, max_retries=1)
            except Exception as e:
                game.log({"type": "evaluation", "subtype": "lesson", "role": "langfuse", "note": f"Langfuse 준비 실패: {e}"[:300]})
    return _lf or None


def _trace(role, system, prompt, r, t0, t1, cycle, dry, error=None):
    lf = _langfuse()
    if not lf:
        return
    try:
        u = r.get("usage") or {}
        out = r.get("structured_output") or r.get("result") or error or ""
        tr = lf.trace(name=f"contest-{role}", user_id=TEAM_ID, session_id=cycle or None,
                      tags=["contest", role] + (["dry"] if dry else []),
                      input=prompt[:8000], output=out if isinstance(out, (dict, list)) else str(out)[:8000],
                      metadata={"cycle": cycle, "dry": dry})
        tr.generation(name="claude -p", model=MODELS[role], start_time=t0, end_time=t1,
                      model_parameters={"effort": EFFORT[role], "max_turns": MAX_TURNS[role]},
                      input=[{"role": "system", "content": system[:8000]}, {"role": "user", "content": prompt[:8000]}],
                      output=out if isinstance(out, (dict, list)) else str(out)[:8000],
                      usage={"input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0), "unit": "TOKENS",
                             "total_cost": r.get("total_cost_usd")},
                      level="ERROR" if (error or r.get("is_error")) else "DEFAULT",
                      status_message=error or (str(r.get("result"))[:300] if r.get("is_error") else None),
                      metadata={"cacheRead": u.get("cache_read_input_tokens", 0),
                                "cacheWrite": u.get("cache_creation_input_tokens", 0),
                                "turns": r.get("num_turns"), "stop": r.get("stop_reason") or r.get("subtype"),
                                "modelUsage": r.get("modelUsage")})
    except Exception as e:  # 기록 실패가 게임을 멈추면 안 된다
        game.log({"type": "evaluation", "subtype": "lesson", "role": "langfuse", "note": f"Langfuse 기록 실패: {e}"[:300]})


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
    t0 = datetime.datetime.now(datetime.timezone.utc)
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=work, timeout=TIMEOUT)
    t1 = datetime.datetime.now(datetime.timezone.utc)
    try:
        r = json.loads(p.stdout)
    except Exception:
        game.log({"type": "evaluation", "subtype": "lesson", "role": role,
                  "note": f"claude -p 출력 해석 실패: {p.stdout[-300:]} {p.stderr[-300:]}"})
        _trace(role, system, prompt, {}, t0, t1, cycle, dry, error="claude -p 출력 해석 실패")
        return {"result": "", "error": "parse"}
    _trace(role, system, prompt, r, t0, t1, cycle, dry)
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
