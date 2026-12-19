#!/usr/bin/env python3
"""BASO 게임 MCP 호출 래퍼: 도구 화이트리스트, 조회/행동 구분, 4단계 확인, 로그.
환경변수 BASO_MCP_URL 에 대회 회사 연결 주소(…/mcp?token=lnk_…)를 넣는다. 토큰은 파일에 쓰지 않는다."""
import json, os, sys, time, urllib.request, datetime, uuid

URL = os.environ.get("BASO_MCP_URL", "")
HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")

# ---- 도구 세트 (계획 11-3) ----
READ = {  # 행동력 없음 또는 조회 전용
    "state": ["get_status", "get_economy", "get_company_report", "get_facility_finance", "get_credit"],
    "market": ["get_rules", "get_market", "get_catalog", "get_map_overview", "get_medical_market", "get_labor_market", "get_ranking"],
    "deal": ["get_world", "get_mail", "get_contracts"],
}
ACT = {  # 담당별 권한
    "invest": ["buy_land", "build", "configure_building", "upgrade_building", "lease_clinic", "post_sale"],
    "finance": ["take_loan", "repay_loan"],
    "ops": ["spot_trade", "post_listing", "hire", "update_employee", "install_medical_equipment"],
    "deal": ["send_mail", "respond_contract"],
}
ON_DEMAND = ["survey_facility", "survey_block", "quote_land", "post_export", "set_delivery", "apply_subsidy",
             "get_trade_log", "get_staff", "get_block", "wait_for_next_day", "get_listings"]
ALL_READ = [t for v in READ.values() for t in v]
ALL_ACT = [t for v in ACT.values() for t in v]
WHITELIST = set(ALL_READ + ALL_ACT + ON_DEMAND)
# 투자 행동은 관문(gate.py)을 거쳐야 한다
GATED = {"buy_land", "build", "upgrade_building", "lease_clinic"}

# ---- 4단계 확인: 행동별 사전 확인과 결과 재확인 도구 ----
PRECHECK = {"buy_land": ("quote_land", lambda a: {"x": a.get("x"), "y": a.get("y")}),
            "take_loan": ("get_credit", lambda a: {})}
VERIFY = {"buy_land": "get_economy", "build": "get_economy", "upgrade_building": "get_economy",
          "lease_clinic": "get_economy", "configure_building": "get_economy", "post_sale": "get_economy",
          "take_loan": "get_status", "repay_loan": "get_status", "hire": "get_staff", "update_employee": "get_staff",
          "install_medical_equipment": "get_economy", "spot_trade": "get_status", "post_listing": "get_listings",
          "send_mail": "get_contracts", "respond_contract": "get_contracts"}

_cycle = {"id": None}


def set_cycle(cid):
    _cycle["id"] = cid


# ---- Langfuse: LLM 을 거치지 않는 자동 작업(day1·daily·apsweep·loop·state·repair)까지 모든 게임 도구 호출과 로그를 남긴다 ----
# 키(LANGFUSE_PUBLIC_KEY·LANGFUSE_SECRET_KEY)가 없거나 langfuse 가 없거나 서버가 안 되면 조용히 건너뛴다(게임은 계속).
# trace 는 (스크립트, cycle) 마다 하나: 이름 contest-auto-<스크립트>, session = cycle. LLM 담당 안의 호출은 metadata.llmRole 로 표시.
_lf = {"client": None, "traces": {}, "llmRole": None}
SCRIPT = os.path.splitext(os.path.basename(sys.argv[0] if sys.argv and sys.argv[0] else "python"))[0] or "python"


def _lf_client():
    if _lf["client"] is None:
        _lf["client"] = False
        if os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"):
            try:
                from langfuse import Langfuse
                _lf["client"] = Langfuse(host=os.environ.get("LANGFUSE_HOST", "https://langfuse.bluestar.games"),
                                         timeout=5, max_retries=3)
            except Exception:
                pass
    return _lf["client"] or None


def _lf_trace():
    c = _lf_client()
    if not c:
        return None
    cid = _cycle["id"] or "no-cycle"
    key = (SCRIPT, cid)
    if key not in _lf["traces"]:
        _lf["traces"][key] = c.trace(name=f"contest-auto-{SCRIPT}", session_id=cid,
                                     user_id=os.environ.get("TEAM_ID", "baso-contest-agent"),
                                     tags=["contest", "auto", SCRIPT], metadata={"cycle": cid, "script": SCRIPT})
    return _lf["traces"][key]


def _lf_span(tool, args, out, t0, t1, err=None):
    try:
        tr = _lf_trace()
        if tr:
            bad = err or (isinstance(out, dict) and "error" in out)
            tr.span(name=f"game.{tool}", input=args or {}, output=err or json.dumps(out, ensure_ascii=False)[:6000],
                    start_time=t0, end_time=t1, level="ERROR" if bad else "DEFAULT",
                    metadata={"llmRole": _lf["llmRole"], "act": tool in ALL_ACT})
    except Exception:
        pass


def _lf_event(entry):
    try:
        tr = _lf_trace()
        if tr:
            tr.event(name=f"log.{entry.get('type')}", input={k: v for k, v in entry.items() if k != "proposal"},
                     output=entry.get("proposal"), metadata={"role": entry.get("role"), "llmRole": _lf["llmRole"]},
                     level="ERROR" if entry.get("subtype") == "lesson" else "DEFAULT")
    except Exception:
        pass


def log(entry):
    """룰북 6장 5종 로그(observation/judgment/decision/authority/evaluation) + token 을 JSONL 로."""
    os.makedirs(LOG_DIR, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)
    rec = {"t": now.strftime("%Y-%m-%d %H:%M:%S KST"), "cycle": _cycle["id"],
           "logId": "C" + now.strftime("%m%d%H%M%S") + uuid.uuid4().hex[:4], "rulebook": "v3.8"}
    rec.update(entry)
    with open(os.path.join(LOG_DIR, now.strftime("%Y-%m-%d") + ".jsonl"), "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    _lf_event(rec)
    return rec["logId"]


def _rpc(method, params, timeout=90):
    if not URL:
        raise RuntimeError("BASO_MCP_URL 환경변수가 없습니다")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json",
                                                          "Accept": "application/json, text/event-stream",
                                                          "User-Agent": "baso-contest-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode()
    for line in raw.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    return json.loads(raw)


def raw_call(tool, args=None):
    t0 = datetime.datetime.now(datetime.timezone.utc)
    try:
        out = _raw_call(tool, args)
    except Exception as e:
        _lf_span(tool, args, None, t0, datetime.datetime.now(datetime.timezone.utc), err=f"{type(e).__name__}: {e}"[:300])
        raise
    _lf_span(tool, args, out, t0, datetime.datetime.now(datetime.timezone.utc))
    return out


def _raw_call(tool, args=None):
    d = _rpc("tools/call", {"name": tool, "arguments": args or {}})
    if "error" in d:
        return {"error": d["error"]}
    texts = [c.get("text", "") for c in d["result"].get("content", [])]
    txt = "\n".join(texts)
    try:
        out = json.loads(txt)
    except Exception:
        out = {"text": txt}
    if d["result"].get("isError"):
        out = {"error": out}
    return out


_n_calls = {"n": 0}


def call(tool, args=None, role="chief"):
    """화이트리스트 안의 도구만 부른다. 행동이면 4단계(사전 확인 → 실행 → 재확인 → 실패 처리)."""
    if tool not in WHITELIST:
        return {"error": f"{tool} 는 이 에이전트에 열려 있지 않습니다(화이트리스트 밖)"}
    if tool in GATED:
        return {"error": f"{tool} 는 invest_with_gate 로만 실행합니다(룰북 v3.8 관문)"}
    _n_calls["n"] += 1
    if tool not in ALL_ACT:
        res = raw_call(tool, args)
        if tool == "survey_facility":  # 경쟁사 장부에 기록
            import intel
            intel.record(res, by=role)
        return res
    pre = None
    if tool in PRECHECK:
        t, f = PRECHECK[tool]
        pre = raw_call(t, f(args or {}))
    res = raw_call(tool, args)
    ok = "error" not in res
    after = raw_call(VERIFY[tool], {}) if tool in VERIFY else None
    log({"type": "decision", "role": role, "tool": tool, "args": args, "ok": ok,
         "result": str(res)[:400], "pre": str(pre)[:200] if pre else None,
         "verify": _brief(after)})
    if not ok:
        log({"type": "evaluation", "subtype": "lesson", "role": role,
             "note": f"{tool} 실패: {str(res)[:300]}. 같은 조건 재시도 금지, 원인 읽고 조건 바꿔 한 번만."})
    return {"result": res, "verify": _brief(after)}


def _brief(x):
    if not x:
        return None
    s = json.dumps(x, ensure_ascii=False)
    return s[:600]


def invest_with_gate(req, dry=False):
    """룰북 v3.8 관문(에이전트 안의 gate.py)을 거쳐 투자 행동을 한다. 통과해야만 실행."""
    import gate
    try:
        g = gate.run(req, dry=dry)
    except Exception as e:
        log({"type": "authority", "role": "chief", "gate": f"관문 오류로 차단: {str(e)[:300]}", "dry": dry})
        return {"passed": False, "error": f"관문 오류로 차단: {str(e)[:300]}"}
    out = {"passed": g["passed"], "gate": "\n".join(g["lines"]), "result": _brief(g.get("result"))}
    if g["passed"] and not dry and req.get("tool") in VERIFY:
        out["verify"] = _brief(raw_call(VERIFY[req["tool"]], {}))
    return out


def tool_schemas(names):
    """서버 도구 정의 중 names 만 Anthropic tool 형식으로. 정렬해서 캐시가 깨지지 않게."""
    d = _rpc("tools/list", {})
    by = {t["name"]: t for t in d["result"]["tools"]}
    out = []
    for n in sorted(set(names)):
        if n in by:
            t = by[n]
            out.append({"name": n, "description": t.get("description", "")[:1200],
                        "input_schema": t.get("inputSchema", {"type": "object", "properties": {}})})
    return out


def calls_made():
    return _n_calls["n"]
