#!/usr/bin/env python3
"""LLM 호출 + 토큰 측정(계획 11-4). 두 방식(주인 @실행 12-18):
- LLM_BACKEND=api : Anthropic Python SDK(Messages API). 인증은 `ant auth login` 프로필(키 불필요) 또는 ANTHROPIC_API_KEY 환경변수.
  키는 파일·저장소·채팅에 두지 않는다. 도구는 프로그램 안에서 policy.execute 로 직접(중계 서버 없음). 캐시 1시간.
- LLM_BACKEND=cli (기본): Claude Code 헤드리스(claude -p).
api 가 인증·크레딧 오류면 그 뒤로는 cli 로 넘어간다. usage 를 type=token 으로 기록."""
import json, os, subprocess, sys, tempfile, threading
import game

MODELS = {"chief": "claude-opus-5-5", "strategy": "claude-sonnet-5-5", "invest": "claude-sonnet-5-5", "deal": "claude-sonnet-5-5",
          "finance": "claude-haiku-5-5", "ops": "claude-haiku-5-5", "repair": "claude-haiku-5-5"}
EFFORT = {"chief": "high", "strategy": "medium", "invest": "medium", "deal": "medium", "finance": "low", "ops": "low", "repair": "low"}
MAX_TURNS = {"chief": 25, "strategy": 12, "invest": 12, "deal": 10, "finance": 6, "ops": 10, "repair": 2}
CLAUDE = os.environ.get("CLAUDE_BIN", "claude")
TIMEOUT = int(os.environ.get("CLAUDE_TIMEOUT", "900"))

_tot = {"in": 0, "out": 0, "cr": 0, "cw": 0, "calls": 0, "costUsd": 0.0}
_lock = threading.Lock()
# 사용량 한도·과부하에 걸리면 한 단계 낮은 모델로 같은 일을 다시(대회 중 멈추지 않게, 주인 @실행 12-18)
FALLBACK = {"claude-opus-5-5": "claude-sonnet-5-5", "claude-sonnet-5-5": "claude-haiku-5-5"}
LIMIT_WORDS = ("usage limit", "rate limit", "rate_limit", "overloaded", "529", "429", "limit reached", "quota")


def _limited(r, p):
    txt = (str(r.get("result")) if isinstance(r, dict) else "") + (p.stdout[-500:] if p else "") + (p.stderr[-500:] if p else "")
    return any(w in txt.lower() for w in LIMIT_WORDS)


BACKEND = {"now": os.environ.get("LLM_BACKEND", "cli")}


def run(role, system, prompt, json_schema=None, cycle=None, dry=False):
    """한도에 걸리면 낮은 모델로 한 번 더. api 인증 실패면 cli 로."""
    model = MODELS[role]
    once = _run_api if BACKEND["now"] == "api" else _run_once
    r = once(role, model, system, prompt, json_schema, cycle, dry)
    if r.get("_auth"):
        BACKEND["now"] = "cli"
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"API 인증·크레딧 오류 → 구독(claude -p)으로 전환: {r.get('error')}"})
        once = _run_once
        r = once(role, model, system, prompt, json_schema, cycle, dry)
    while r.get("_limited") and model in FALLBACK:
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"{model} 한도·과부하 → {FALLBACK[model]} 로 다시"})
        model = FALLBACK[model]
        r = once(role, model, system, prompt, json_schema, cycle, dry)
    return r


# ---------------- API 방식 ----------------
PRICE = {  # 달러 / 100만 토큰: 입력, 출력, 캐시 읽기 (2026-11 기준). 캐시 쓰기 1시간 = 입력 x2
    "claude-opus-5-5": (4.0, 20.0, 0.20), "claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-haiku-5-5": (0.10, 0.50, 0.01)}
MAX_TOKENS = {"chief": 16000}
FALLBACK_OK = {"claude-opus-5-5", "claude-sonnet-5-5"}  # 안전 거절 때 서버 쪽 대체 모델(opt-in)
_client = {}


def _api():
    if "c" not in _client:
        import anthropic
        _client["c"] = anthropic.Anthropic(max_retries=4)  # 인증: ANTHROPIC_API_KEY 또는 ant auth login 프로필
    return _client["c"]


def _parse_last_json(text):
    import re
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def _mark_tail(messages):
    """대화 끝(마지막 user 메시지의 마지막 블록)에만 캐시 표시. 앞 턴 표시는 지워 breakpoint 4개 상한을 지킨다.
    다음 턴은 직전 요청 전체를 캐시 읽기(입력가 1/10~1/20)로 받는다."""
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], list):
            for b in m["content"]:
                if isinstance(b, dict):
                    b.pop("cache_control", None)
    last = messages[-1]
    if last["role"] == "user" and isinstance(last["content"], list) and isinstance(last["content"][-1], dict):
        last["content"][-1]["cache_control"] = {"type": "ephemeral"}


def _run_api(role, model, system, prompt, json_schema=None, cycle=None, dry=False):
    """Messages API 수동 도구 루프. 도구 = policy.tools_for(role), 실행 = policy.execute(role, ...)."""
    import anthropic, policy
    policy.DRY = dry
    tools = [dict(t) for t in policy.tools_for(role)] if role != "repair" else []
    if tools:
        tools[-1]["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
    sys_txt = system
    if json_schema:
        sys_txt += ("\n\n# 마지막 답 형식\n도구 확인이 끝나면 마지막 답은 아래 JSON 스키마에 맞는 JSON 하나만 쓴다(설명 문장 없이).\n"
                    + json.dumps(json_schema, ensure_ascii=False))
    system_blocks = [{"type": "text", "text": sys_txt, "cache_control": {"type": "ephemeral", "ttl": "1h"}}]
    messages = [{"role": "user", "content": [{"type": "text", "text": prompt}]}]
    kw = {"model": model, "max_tokens": MAX_TOKENS.get(role, 8000), "system": system_blocks,
          "output_config": {"effort": EFFORT[role]}}
    if model in FALLBACK_OK:
        kw["betas"] = ["server-side-fallback-2026-07-01"]
        kw["extra_body"] = {"fallbacks": "default"}
    use = {"in": 0, "out": 0, "cr": 0, "cw": 0, "cw5": 0}
    turns, text, stop = 0, "", None
    try:
        c = _api()
        while True:
            turns += 1
            last = turns >= MAX_TURNS[role]
            req = dict(kw, messages=messages)
            if tools:
                req["tools"] = tools
                if last:
                    req["tool_choice"] = {"type": "none"}
                    if turns > 1 and isinstance(messages[-1]["content"], list):
                        messages[-1]["content"].append({"type": "text", "text": "도구는 더 쓰지 말고 지금까지로 최종 답(JSON)만."})
            _mark_tail(messages)
            resp = c.beta.messages.create(**req) if "betas" in kw else c.messages.create(**{k: v for k, v in req.items() if k not in ("betas", "extra_body")})
            u = resp.usage
            use["in"] += u.input_tokens or 0; use["out"] += u.output_tokens or 0
            use["cr"] += getattr(u, "cache_read_input_tokens", 0) or 0; use["cw"] += getattr(u, "cache_creation_input_tokens", 0) or 0
            cc = getattr(u, "cache_creation", None)
            use["cw5"] += (getattr(cc, "ephemeral_5m_input_tokens", 0) or 0) if cc else 0
            stop = resp.stop_reason
            text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text") or text
            calls = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
            if stop == "pause_turn":
                messages.append({"role": "assistant", "content": resp.content}); continue
            if not calls or last:
                break
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for b in calls:
                try:
                    out = policy.execute(role, b.name, b.input or {})
                except Exception as e:
                    out = {"error": str(e)[:300]}
                err = isinstance(out, dict) and "error" in out
                results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": err,
                                "content": json.dumps(out, ensure_ascii=False)[:8000]})
            messages.append({"role": "user", "content": results})
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        return {"result": "", "error": f"인증: {str(e)[:200]}", "_auth": True}
    except anthropic.BadRequestError as e:
        auth = "credit" in str(e).lower() or "billing" in str(e).lower()
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"API 400: {str(e)[:300]}"})
        return {"result": "", "error": str(e)[:300], "_auth": auth}
    except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError, anthropic.APITimeoutError) as e:
        return {"result": "", "error": str(e)[:300], "_limited": True}
    p_in, p_out, p_cr = PRICE.get(model, (0, 0, 0))
    cost = (use["in"] * p_in + use["out"] * p_out + use["cr"] * p_cr + (use["cw"] - use["cw5"]) * p_in * 2 + use["cw5"] * p_in * 1.25) / 1e6
    rec = {"type": "token", "role": role, "model": model, "backend": "api", "in": use["in"], "out": use["out"],
           "cacheRead": use["cr"], "cacheWrite": use["cw"], "turns": turns, "costUsd": round(cost, 5), "stop": stop}
    game.log(rec)
    with _lock:
        _tot["in"] += use["in"]; _tot["out"] += use["out"]; _tot["cr"] += use["cr"]; _tot["cw"] += use["cw"]
        _tot["calls"] += 1; _tot["costUsd"] += cost
    if stop == "refusal":
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": "API 안전 거절(대체 모델까지 거절)"})
    return {"result": text, "structured_output": _parse_last_json(text) if json_schema else None, "num_turns": turns,
            "total_cost_usd": cost, "stop_reason": stop}


# ---------------- 구독 방식(claude -p) ----------------


def _run_once(role, model, system, prompt, json_schema=None, cycle=None, dry=False):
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
    cmd = [CLAUDE, "-p", prompt, "--output-format", "json", "--model", model, "--effort", EFFORT[role],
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
        return {"result": "", "error": "parse", "_limited": _limited({}, p)}
    u = r.get("usage") or {}
    rec = {"type": "token", "role": role, "model": model, "in": u.get("input_tokens", 0),
           "out": u.get("output_tokens", 0), "cacheRead": u.get("cache_read_input_tokens", 0),
           "cacheWrite": u.get("cache_creation_input_tokens", 0), "turns": r.get("num_turns"),
           "costUsd": r.get("total_cost_usd"), "modelUsage": r.get("modelUsage"),
           "isError": r.get("is_error"), "stop": r.get("stop_reason") or r.get("subtype")}
    game.log(rec)
    with _lock:
        for k, kk in (("in", "in"), ("out", "out"), ("cr", "cacheRead"), ("cw", "cacheWrite")):
            _tot[k] += rec[kk] or 0
        _tot["calls"] += 1; _tot["costUsd"] += rec["costUsd"] or 0
    if r.get("is_error"):
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"claude -p 오류: {str(r.get('result'))[:300]}"})
        r["_limited"] = _limited(r, p)
    return r


def totals():
    return dict(_tot)
