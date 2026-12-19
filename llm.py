#!/usr/bin/env python3
"""LLM 호출 + 토큰 측정(계획 11-4). 주인 요청 12-19: 딥시크가 느려 클로드로.
기본 LLM_BACKEND=api: Anthropic SDK. 인증은 `ant auth login` 프로필(키 불필요). 도구는 프로그램 안에서 policy.execute 로 직접.
한도·과부하면 하던 대화를 그대로 들고 한 단계 낮은 모델로 이어가고, 그것도 안 되면 구독(claude -p) → 딥시크(llm_deepseek.py) 순서.
인증·크레딧 오류면 10분 동안 구독으로 돌리고 다시 API 를 본다. usage 를 type=token 으로 기록."""
import datetime, json, os, shutil, subprocess, sys, tempfile, threading, time
import game

MODELS = {"chief": "claude-opus-5-5", "invest": "claude-sonnet-5-5", "strategy": "claude-sonnet-5-5", "deal": "claude-haiku-5-5",
          "finance": "claude-sonnet-5-5", "ops": "claude-haiku-5-5", "repair": "claude-haiku-5-5"}
MODELS = {r: os.environ.get(f"CLAUDE_MODEL_{r.upper()}", m) for r, m in MODELS.items()}
EFFORT = {"chief": "medium", "invest": "medium", "strategy": "medium", "deal": "low", "finance": "low", "ops": "low", "repair": "low"}
MAX_TURNS = {"chief": 25, "invest": 12, "strategy": 12, "deal": 10, "finance": 6, "ops": 10, "repair": 2}
CLAUDE = os.environ.get("CLAUDE_BIN") or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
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


def _trace(role, system, prompt, r, t0, t1, cycle, dry, error=None, model=None, name="claude -p"):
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
        tr.generation(name=name, model=model or MODELS[role], start_time=t0, end_time=t1,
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


_lock = threading.Lock()
FALLBACK = {"claude-opus-5-5": "claude-sonnet-5-5", "claude-sonnet-5-5": "claude-haiku-5-5"}
LIMIT_WORDS = ("usage limit", "rate limit", "rate_limit", "overloaded", "limit reached", "hit your limit", "quota", "api error: 429", "api error: 529",
               "invalid api key", "please run /login", "authentication")
PASS_ENV = ("BASO_MCP_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST", "TEAM_ID")
_active = set()


def kill_all():
    """끌 때 돌던 claude 도 같이 끈다(혼자 남아 게임 행동을 계속하지 않게)."""
    for p in list(_active):
        try:
            p.terminate()
        except Exception:
            pass


BACKEND = os.environ.get("LLM_BACKEND", "api")
_api_off = {"until": 0}


def _note(role, note):
    game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": note[:400]})


def run(role, system, prompt, json_schema=None, cycle=None, dry=False):
    """담당 한 명의 작업 한 번. API(한도면 낮은 모델) → 구독(한도면 낮은 모델) → 딥시크."""
    if BACKEND == "api" and time.time() >= _api_off["until"]:
        r = _run_api(role, MODELS[role], system, prompt, json_schema, cycle, dry)
        if not (r.get("_auth") or r.get("_limited")):
            return r
        if r.get("_auth"):
            _api_off["until"] = time.time() + 600
        _note(role, f"API {'인증·크레딧' if r.get('_auth') else '한도'} 오류 → 구독(claude -p)으로: {r.get('error')}")
        if r.get("_acted"):  # 처음부터 다시 하므로 같은 행동을 두 번 하지 않게 알려준다
            prompt += "\n\n# 방금 네가 이미 실행한 행동(다시 하지 말 것)\n" + "\n".join(r["_acted"])[:6000]
    model = MODELS[role]
    r = _once(role, model, system, prompt, json_schema, cycle, dry)
    while r.get("_limited") and model in FALLBACK:
        _note(role, f"{model} 한도·과부하 → {FALLBACK[model]} 로 다시")
        model = FALLBACK[model]
        r = _once(role, model, system, prompt, json_schema, cycle, dry)
    if r.get("_limited") and os.environ.get("LLM_API_KEY"):
        _note(role, "Claude 구독 한도 → 딥시크로 다시")
        import llm_deepseek
        r = llm_deepseek.run(role, system, prompt, json_schema, cycle, dry)
    return r


# ---------------- API 방식 ----------------
PRICE = {  # 달러 / 100만 토큰: 입력, 출력, 캐시 읽기. 캐시 쓰기 1시간 = 입력 x2, 5분 = x1.25
    "claude-opus-5-5": (4.0, 20.0, 0.20), "claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-haiku-5-5": (0.10, 0.50, 0.01)}
FALLBACK_OK = {"claude-opus-5-5", "claude-sonnet-5-5"}  # 안전 거절 때 서버 쪽 대체 모델
_client = {}


def _api():
    with _lock:
        if "c" not in _client:
            import anthropic
            # 주소를 직접 적는다: 루프가 물려받은 ANTHROPIC_BASE_URL(다른 중계 주소)을 쓰지 않게
            _client["c"] = anthropic.Anthropic(base_url="https://api.anthropic.com", timeout=300, max_retries=2)
        return _client["c"]


def _parse_last_json(text, need=None):
    """글 속 마지막 JSON 객체(필수 키가 다 있는 것만)."""
    dec, i, found = json.JSONDecoder(), 0, None
    text = text or ""
    while (i := text.find("{", i)) >= 0:
        try:
            obj, n = dec.raw_decode(text[i:])
            if isinstance(obj, dict) and all(k in obj for k in need or ()):
                found = obj
            i += n
        except ValueError:
            i += 1
    return found


def _mark_tail(messages):
    """대화 끝에만 캐시 표시(앞 표시는 지워 상한 4개를 지킨다). 다음 턴은 앞부분을 캐시로 읽는다."""
    for m in messages:
        if m["role"] == "user":
            for b in m["content"]:
                b.pop("cache_control", None)
    if messages[-1]["role"] == "user":
        messages[-1]["content"][-1]["cache_control"] = {"type": "ephemeral"}


def _run_api(role, model, system, prompt, json_schema, cycle, dry):
    """Messages API 도구 루프. 도구 = policy.tools_for(role), 실행 = policy.execute(role, ...)."""
    import policy
    t0 = datetime.datetime.now(datetime.timezone.utc)
    use = {"in": 0, "out": 0, "cr": 0, "cw": 0}
    pushed = False
    cost, turns, text, stop, acted, flag, err = 0.0, 0, "", None, [], {}, None
    try:
        import anthropic
        policy.DRY = bool(dry) or os.environ.get("AGENT_DRY") == "1"
        tools = [dict(t) for t in policy.tools_for(role)] if role != "repair" else []
        if tools:
            tools[-1]["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
        sys_txt = system
        if json_schema:
            sys_txt += ("\n\n# 마지막 답 형식\n도구 확인이 끝나면 마지막 답은 아래 JSON 스키마에 맞는 JSON 하나만 쓴다(설명 문장 없이).\n"
                        + json.dumps(json_schema, ensure_ascii=False))
        system_blocks = [{"type": "text", "text": sys_txt, "cache_control": {"type": "ephemeral", "ttl": "1h"}}]
        messages = [{"role": "user", "content": [{"type": "text", "text": prompt}]}]
        c = _api()
        while True:
            turns += 1
            last = turns >= MAX_TURNS[role]
            if last and tools and turns > 1 and messages[-1]["role"] == "user":
                messages[-1]["content"].append({"type": "text", "text": "도구는 더 쓰지 말고 지금까지로 최종 답만."})
            _mark_tail(messages)
            while True:
                req = {"model": model, "max_tokens": 16000, "system": system_blocks, "messages": messages,
                       "output_config": {"effort": EFFORT[role]}}
                if tools:
                    req["tools"] = tools
                    if last:
                        req["tool_choice"] = {"type": "none"}
                try:
                    if model in FALLBACK_OK:
                        resp = c.beta.messages.create(betas=["server-side-fallback-2026-07-01"], extra_body={"fallbacks": "default"}, **req)
                    else:
                        resp = c.messages.create(**req)
                    break
                except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as e:
                    if model not in FALLBACK:
                        raise
                    _note(role, f"{model} 한도·과부하({type(e).__name__}) → {FALLBACK[model]} 로 이어서")
                    model = FALLBACK[model]
            u = resp.usage
            i5 = getattr(getattr(u, "cache_creation", None), "ephemeral_5m_input_tokens", 0) or 0
            inn, outt, cr, cw = u.input_tokens or 0, u.output_tokens or 0, u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
            p_in, p_out, p_cr = PRICE.get(model, (0, 0, 0))
            cost += (inn * p_in + outt * p_out + cr * p_cr + (cw - i5) * p_in * 2 + i5 * p_in * 1.25) / 1e6
            use["in"] += inn; use["out"] += outt; use["cr"] += cr; use["cw"] += cw
            stop = resp.stop_reason
            text = "".join(b.text for b in resp.content if b.type == "text") or text
            calls = [b for b in resp.content if b.type == "tool_use"]
            if stop == "refusal":
                _note(role, "API 안전 거절"); break
            if role == "invest" and not calls and turns == 1 and not last and stop == "end_turn" and not pushed:
                pushed = True  # 투자 담당이 도구를 한 번도 안 쓰고 '제안 없음'으로 끝내면 한 번 돌려보낸다(주인 @실행 12-19)
                messages += [{"role": "assistant", "content": resp.content}, {"role": "user", "content": [{"type": "text", "text":
                    "도구를 하나도 쓰지 않았다. 이 답은 받지 않는다. 지금 get_market, get_labor_market, get_block, quote_land 로 직접 확인해, "
                    "자리(x,y)까지 정한 후보를 1~3개 찾은 뒤 마지막 답을 내라. 이미 막힌 후보 말고 다른 업종·품목도 본다. 확인한 뒤에도 정말 없으면 확인한 숫자를 적는다."}]}]
                continue
            if last or (not calls and stop != "pause_turn"):
                break
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for b in calls:
                if stop == "max_tokens" and b is calls[-1]:
                    out = {"error": "답이 길이 제한에 잘려 실행하지 않았습니다. 짧게 다시 부르세요."}
                else:
                    try:
                        out = policy.execute(role, b.name, b.input or {})
                    except Exception as e:
                        out = {"error": str(e)[:300]}
                    if b.name in ("invest_with_gate", "ad_with_gate", "judge_experiment", "set_staff_plan", "add_followup") or b.name in game.ALL_ACT:
                        acted.append(f"- {b.name} {json.dumps(b.input, ensure_ascii=False)[:300]} → {json.dumps(out, ensure_ascii=False, default=str)[:200]}")
                results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": isinstance(out, dict) and "error" in out,
                                "content": json.dumps(out, ensure_ascii=False, default=str)[:8000]})
            if results:
                messages.append({"role": "user", "content": results})
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:300]
        low = err.lower()
        if type(e).__name__ in ("RateLimitError", "InternalServerError", "APIConnectionError", "APITimeoutError", "OverloadedError"):
            flag = {"_limited": True}
        elif type(e).__name__ in ("AuthenticationError", "PermissionDeniedError", "ModuleNotFoundError") or "credit" in low or "billing" in low or "api_key" in low or "credential" in low:
            flag = {"_auth": True}
        else:  # 요청 형식 오류 등: 기록하고 구독 방식으로
            flag = {"_limited": True}
        _note(role, f"API 오류: {err}")
    t1 = datetime.datetime.now(datetime.timezone.utc)
    r = {"result": text, "structured_output": _parse_last_json(text, json_schema.get("required")) if json_schema else None, "num_turns": turns, "is_error": bool(err),
         "total_cost_usd": round(cost, 5), "stop_reason": stop, "error": err, "_acted": acted, **flag,
         "usage": {"input_tokens": use["in"], "output_tokens": use["out"], "cache_read_input_tokens": use["cr"], "cache_creation_input_tokens": use["cw"]}}
    game.log({"type": "token", "role": role, "model": model, "backend": "api", "in": use["in"], "out": use["out"], "cacheRead": use["cr"],
              "cacheWrite": use["cw"], "turns": turns, "seconds": round((t1 - t0).total_seconds()), "costUsd": round(cost, 5), "isError": bool(err), "stop": stop})
    with _lock:
        for k in use:
            _tot[k] += use[k]
        _tot["calls"] += 1; _tot["costUsd"] += cost
    _trace(role, system, prompt, r, t0, t1, cycle, dry, error=err, model=model, name="anthropic api")
    return r


# ---------------- 구독 방식(claude -p) ----------------
def _once(role, model, system, prompt, json_schema, cycle, dry):
    """claude -p 한 번. 도구 루프는 Claude Code 가 돌리고, 도구는 mcp_proxy(→ policy.execute)만 보인다."""
    work = tempfile.mkdtemp(prefix=f"cc-{role}-")  # 빈 작업 폴더: CLAUDE.md 등 자동 로드 방지
    t0 = datetime.datetime.now(datetime.timezone.utc)
    p, out, errtxt, err = None, "", "", None
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE", "CLAUDECODE"))}  # 구독 로그인만 쓰게
        # 비밀값은 파일에 쓰지 않고 ${이름} 으로만 적는다(Claude Code 가 환경변수에서 채움)
        penv = {"AGENT_ROLE": role, "AGENT_CYCLE": cycle or "", "AGENT_DRY": "1" if dry else "0", "PATH": env.get("PATH", "")}
        penv.update({k: "${" + k + "}" for k in PASS_ENV if env.get(k)})
        cfg_path = os.path.join(work, "mcp.json")
        with open(cfg_path, "w") as f:
            json.dump({"mcpServers": {"baso": {"command": sys.executable, "args": [os.path.join(game.HERE, "mcp_proxy.py")], "env": penv}}}, f)
        cmd = [CLAUDE, "-p", "--output-format", "json", "--model", model, "--effort", EFFORT[role],
               "--system-prompt", system, "--mcp-config", cfg_path, "--strict-mcp-config",
               "--tools", "", "--allowedTools", "mcp__baso", "--max-turns", str(MAX_TURNS[role]),
               "--no-session-persistence", "--disable-slash-commands", "--setting-sources", ""]
        if json_schema:
            cmd += ["--json-schema", json.dumps(json_schema)]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=work, env=env)
        _active.add(p)
        try:
            out, errtxt = p.communicate(prompt, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            p.kill(); out, errtxt = p.communicate()
            err = f"{TIMEOUT}초 시간 초과"
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:300]
    finally:
        _active.discard(p)
        shutil.rmtree(work, ignore_errors=True)
    t1 = datetime.datetime.now(datetime.timezone.utc)
    try:
        r = json.loads(out)
    except Exception:
        r = {"result": "", "is_error": True, "structured_output": None}
        err = err or f"claude -p 출력 해석 실패: {out[-200:]} {errtxt[-200:]}"
    u = r.get("usage") or {}
    rec = {"type": "token", "role": role, "model": model, "backend": "claude-p", "in": u.get("input_tokens", 0),
           "out": u.get("output_tokens", 0), "cacheRead": u.get("cache_read_input_tokens", 0),
           "cacheWrite": u.get("cache_creation_input_tokens", 0), "turns": r.get("num_turns"), "seconds": round((t1 - t0).total_seconds()),
           "costUsd": r.get("total_cost_usd"), "modelUsage": r.get("modelUsage"),
           "isError": r.get("is_error"), "stop": r.get("stop_reason") or r.get("subtype")}
    game.log(rec)
    with _lock:
        for k, kk in (("in", "in"), ("out", "out"), ("cr", "cacheRead"), ("cw", "cacheWrite")):
            _tot[k] += rec[kk] or 0
        _tot["calls"] += 1; _tot["costUsd"] += rec["costUsd"] or 0
    if r.get("is_error") or err:
        msg = err or str(r.get("result") or r.get("subtype"))
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"claude -p 오류: {msg[:300]}"})
        r["_limited"] = any(w in (msg + str(r.get("result")) + errtxt[-500:]).lower() for w in LIMIT_WORDS)
    _trace(role, system, prompt, r, t0, t1, cycle, dry, error=err, model=model)
    return r


def totals():
    return dict(_tot)
