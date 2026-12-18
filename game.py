#!/usr/bin/env python3
"""BASO 게임 MCP 호출 래퍼: 도구 화이트리스트, 조회/행동 구분, 4단계 확인, 로그.
환경변수 BASO_MCP_URL 에 대회 회사 연결 주소(…/mcp?token=lnk_…)를 넣는다. 토큰은 파일에 쓰지 않는다."""
import json, os, time, urllib.request, datetime, uuid, threading
_log_lock = threading.Lock()

URL = os.environ.get("BASO_MCP_URL", "")
HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")

# ---- 도구 세트 (계획 11-3) ----
READ = {  # 행동력 없음 또는 조회 전용
    "state": ["get_status", "get_economy", "get_company_report", "get_facility_finance", "get_credit"],
    "market": ["get_rules", "get_market", "get_catalog", "get_map_overview", "get_medical_market", "get_labor_market", "get_ranking",
               "get_software_market", "get_media_market", "get_brand"],
    "deal": ["get_world", "get_mail", "get_contracts"],
}
ACT = {  # 담당별 권한
    "invest": ["buy_land", "build", "configure_building", "upgrade_building", "lease_clinic", "post_sale",
               "release_project", "cancel_project", "set_software_pricing", "stop_ad_campaign",
               "buy_truck", "set_freight_rate",
               "sell_truck", "cancel_sale", "sell_land", "start_project", "assign_developers"],  # 정리·다음 게임(주인 @실행 12-18, 해고 fire 는 넣지 않음)  # 건물 없는 돈벌이(트럭 운송, 주인 @실행 12-18)  # SW 출시는 총괄이 결정(주인 @실행 12-18)
    "finance": ["take_loan", "repay_loan"],
    "ops": ["spot_trade", "post_listing", "hire", "update_employee", "install_medical_equipment",
            "cancel_spot_order", "cancel_listing", "cancel_export"],
    "deal": ["send_mail", "respond_contract", "cancel_contract"],
}
ON_DEMAND = ["survey_facility", "survey_block", "quote_land", "post_export", "set_delivery", "apply_subsidy", "list_subsidy_programs",
             "get_trade_log", "get_staff", "get_block", "wait_for_next_day", "get_listings"]
ALL_READ = [t for v in READ.values() for t in v]
ALL_ACT = [t for v in ACT.values() for t in v]
WHITELIST = set(ALL_READ + ALL_ACT + ON_DEMAND)
# 투자 행동은 관문(gate.py)을 거쳐야 한다
GATED = {"buy_land", "build", "upgrade_building", "lease_clinic"}
# 광고 시작은 광고 관문(ads.py, ad_with_gate)을 거쳐야 한다(주인 @실행 12-18)
AD_GATED = {"start_ad_campaign"}

# ---- 4단계 확인: 행동별 사전 확인과 결과 재확인 도구 ----
PRECHECK = {"buy_land": ("quote_land", lambda a: {"x": a.get("x"), "y": a.get("y")}),
            "take_loan": ("get_credit", lambda a: {})}
VERIFY = {"buy_land": "get_economy", "build": "get_economy", "upgrade_building": "get_economy",
          "lease_clinic": "get_economy", "configure_building": "get_economy", "post_sale": "get_economy",
          "take_loan": "get_status", "repay_loan": "get_status", "hire": "get_staff", "update_employee": "get_staff",
          "install_medical_equipment": "get_economy", "spot_trade": "get_status", "post_listing": "get_listings",
          "send_mail": "get_contracts", "respond_contract": "get_contracts", "stop_ad_campaign": "get_media_market", "buy_truck": "get_status", "set_freight_rate": "get_status",
          "sell_truck": "get_status", "sell_land": "get_economy", "cancel_sale": "get_economy", "start_project": "get_economy"}

_cycle = {"id": None}


def set_cycle(cid):
    _cycle["id"] = cid


def log(entry):
    """룰북 6장 5종 로그(observation/judgment/decision/authority/evaluation) + token 을 JSONL 로."""
    os.makedirs(LOG_DIR, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)
    rec = {"t": now.strftime("%Y-%m-%d %H:%M:%S KST"), "cycle": _cycle["id"],
           "logId": "C" + now.strftime("%m%d%H%M%S") + uuid.uuid4().hex[:4], "rulebook": "v3.8"}
    rec.update(entry)
    with _log_lock, open(os.path.join(LOG_DIR, now.strftime("%Y-%m-%d") + ".jsonl"), "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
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


RETRY_WAIT = (3, 8)  # 일시 오류 재시도 간격(초), 2번 다시 시도(주인 @실행 12-18)

# ---- 복구 담당(doctor.py)이 조정할 수 있는 설정값(주인 @실행 12-18) ----
# 이름: (기본값, 최소, 최대). 기본값 ±50% 안(총괄 호출 간격 늘리기·안전 모드는 비용·안전용 예외). 환경변수가 있으면 그게 기본값.
TUN_FILE = os.path.join(HERE, "tunables.json")
TUN = {"SWEEP_BEFORE": (40, 20, 60), "DAILY_TIMEOUT": (180, 90, 270), "APSWEEP_TIMEOUT": (120, 60, 180),
       "RETRY_SCALE": (1.0, 0.5, 1.5), "CHIEF_EXTRA_GAP": (0, 0, 7), "SAFE_MODE": (0, 0, 1)}


def tunables():
    try:
        with open(TUN_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def tun(name):
    """설정값: tunables.json 값(범위로 자름) > 환경변수 > 기본값."""
    d, lo, hi = TUN[name]
    base = type(d)(os.environ.get(name, d))
    v = (tunables().get("values") or {}).get(name)
    if v is None:
        return base
    try:
        return type(d)(min(hi, max(lo, float(v))))
    except Exception:
        return base


def skip_items(day):
    """복구 담당이 잠시 판매를 건너뛰게 한 품목(그 품목만 계속 실패할 때): {item: untilDay}."""
    return {k: u for k, u in (tunables().get("skipSell") or {}).items() if day is None or u > day}


def _transient(e):
    import urllib.error, socket
    if isinstance(e, urllib.error.HTTPError):
        return e.code in (429, 500, 502, 503, 504)
    return isinstance(e, (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError))


def raw_call(tool, args=None):
    """서버 502·시간 초과 같은 일시 오류 처리. 조회는 2번 다시 시도.
    돈·상태를 바꾸는 행동(ALL_ACT·GATED)은 서버가 이미 처리했을 수 있어 다시 보내지 않고 오류로 돌려준다(중복 실행 방지).
    예외를 밖으로 던지지 않아 루프가 죽지 않는다."""
    act = tool in GATED or tool in ALL_ACT
    tries = 1 if act else 1 + len(RETRY_WAIT)
    for i in range(tries):
        try:
            d = _rpc("tools/call", {"name": tool, "arguments": args or {}})
            break
        except Exception as e:
            if not _transient(e):
                return {"error": f"{tool} 호출 실패: {str(e)[:200]}"}
            if act:
                return {"error": f"{tool} 일시 오류({str(e)[:80]}). 행동은 중복 위험이 있어 다시 보내지 않음 — 상태를 조회해 반영 여부 확인 후 판단"}
            if i == tries - 1:
                return {"error": f"{tool} 일시 오류 {tries}번: {str(e)[:120]}"}
            time.sleep(RETRY_WAIT[i] * tun("RETRY_SCALE"))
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
    if tool in AD_GATED:
        return {"error": f"{tool} 는 ad_with_gate 로만 실행합니다(광고 관문)"}
    _n_calls["n"] += 1
    if tool not in ALL_ACT:
        res = raw_call(tool, args)
        if tool == "survey_facility":  # 경쟁사 장부에 기록
            import intel
            intel.record(res, by=role)
        return res
    block = hard_rules(tool, args or {})
    if block:
        log({"type": "authority", "role": role, "tool": tool, "args": args, "result": "차단", "rule": block})
        return {"error": block}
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


RESERVE_FILE = os.path.join(HERE, "reserve.json")


def reserves(buildings=None):
    """주인이 승인해 묶어 둔 예약 현금 목록(reserve.json). buildings(get_economy)를 주면,
    예약할 때 없던 releaseType 건물이 새로 생긴 예약은 풀어서 파일에서 뺀다(주인 @실행 12-18)."""
    try:
        with open(RESERVE_FILE) as f:
            rs = json.load(f)
    except Exception:
        return []
    if buildings is not None:
        keep = []
        for r in rs:
            have = {b.get("id") for b in buildings if b.get("type") == r.get("releaseType")}
            if r.get("releaseType") and have - set(r.get("existingIds", [])):
                log({"type": "decision", "role": "auto", "note": f"예약 현금 해제: {r.get('id')} ({r.get('why', '')[:80]}) — {r.get('releaseType')} 건물이 생김"})
            else:
                keep.append(r)
        if len(keep) != len(rs):
            tmp = RESERVE_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(keep, f, ensure_ascii=False, indent=1)
            os.replace(tmp, RESERVE_FILE)
        rs = keep
    return rs


def reserved_cash(for_type=None):
    """묶인 현금 합계. for_type 이 그 예약의 releaseType 이면(예약 대상 건설 자체) 그 예약은 빼지 않는다."""
    return sum(r.get("amount", 0) for r in reserves() if not (for_type and r.get("releaseType") == for_type))


def hard_rules(tool, a):
    """주인님 원칙 중 코드로 강제하는 것(12-18 @실행). 걸리면 사유 문자열, 아니면 None."""
    if tool == "spot_trade" and a.get("side") == "sell" and a.get("limitPrice"):
        # 허점 금지(L-15): NPC 는 시장가 5배까지 받아 주지만 우리는 시장가 +20% 안쪽에서만 판다(주인 결정 12-17)
        it = (raw_call("get_market", {"item": a.get("item"), "days": 2}).get("items") or [{}])[0]
        p = it.get("price")
        if not p:
            return f"{a.get('item')} 시장가를 못 읽어 매도 호가를 확인할 수 없음 → 하지 않음"
        if a["limitPrice"] > p * 1.2 + 1e-9:
            return f"매도 호가 {a['limitPrice']} 가 시장가 {p} 의 1.2배 초과(허점 금지 규칙) → 거절"
    if tool == "release_project" and a.get("projectId") is not None:
        # 총괄 출시도 자동 출시와 같은 품질 관문(주인 @실행 12-18): 817일차 총괄이 품질 27(경쟁 하위25% 47)로 바로 출시한 일 막기
        import swq
        why = swq.gate(a["projectId"])
        if why:
            return why
    if tool == "set_freight_rate" and a.get("rate") is not None and not (0.5 <= float(a["rate"]) <= 1.0):
        return f"운임 배율 {a['rate']} — 기본 운임보다 싸야 배정되고 0.5배 밑은 손해 위험: 0.5~1.0 안에서만"
    if tool == "buy_truck":
        # 트럭은 건물 없는 투자지만 감가된다: 한 번에 한 대, 쓸 수 있는 현금이 월 고정비 이상 남을 때만
        try:
            import state as _st
            fixed = _st.monthly_fixed(raw_call("get_company_report"))
        except Exception:
            fixed = 0
        cash = raw_call("get_status")["company"]["cash"] - reserved_cash()
        if cash < max(fixed, 1_000_000):
            return f"트럭 사기: 쓸 수 있는 현금 {cash:,.0f} < 월 고정비 {fixed:,.0f}(최소 100만) — 하지 않음"
    if tool == "start_project":
        # 새 게임·앱 시작도 품질 관문(주인 @실행 12-18): 끝까지 다듬은 예상 품질이 경쟁작 하위 25% 이상이어야
        import swq
        why = swq.start_gate(a)
        if why:
            return why
    if tool in ("post_sale", "sell_truck", "sell_land", "cancel_sale"):
        # 진행 중 실험(주인 승인 실험 포함)은 판정일 전에 팔지 않는다 — 퇴출 조건으로만 정리(주인 @실행 12-18)
        try:
            with open(os.path.join(HERE, "experiments.json")) as f:
                ex = json.load(f)
        except Exception:
            ex = []
        day = raw_call("get_status").get("gameDate", {}).get("dayIndex") or 0
        live = [e for e in ex if e.get("status") == "active" and day < (e.get("judgeDay") or 0)]
        target = a.get("buildingId")
        if live and tool == "sell_land":  # 땅을 팔면 그 위 건물도 없어짐 → 그 자리 건물들
            here = [b.get("id") for b in raw_call("get_economy").get("buildings") or [] if (b.get("x"), b.get("y")) == (a.get("x"), a.get("y"))]
        else:
            here = []
        if live and tool == "cancel_sale":  # 거두려는 경매의 대상 시설
            for t in (raw_call("list_acquisition_targets").get("targets") or []):
                if (t.get("auction") or {}).get("auctionId") == a.get("auctionId") and str(t.get("target", "")).startswith("b:"):
                    target = int(str(t["target"])[2:])
        for e in live:
            ids = e.get("buildingIds") or []
            hit = (tool in ("post_sale", "cancel_sale") and target in ids) or \
                  (tool == "sell_truck" and a.get("truckId") in (e.get("truckIds") or [])) or \
                  (tool == "sell_land" and (set(here) & set(ids) or (e.get("x"), e.get("y")) == (a.get("x"), a.get("y"))))
            if hit:
                return f"진행 중 실험({e.get('hypothesis', '')[:40]})은 판정일 {e.get('judgeDay')}일차 전에는 팔지 않음(지금 {day}일차) — 판정 신호 때 judge_experiment 로"
    if tool == "repay_loan":
        # 예약 현금(주인 승인 대기 건설용)을 상환으로 써 버리지 않게
        rsv = reserved_cash()
        if rsv:
            cash = raw_call("get_status")["company"]["cash"]
            amt = a.get("amount") or 0
            if amt and cash - amt < rsv:
                return f"상환 {amt:,.0f} 뒤 현금 {cash - amt:,.0f} < 예약 현금 {rsv:,.0f}(reserve.json) → 예약분은 상환에 안 씀"
    if tool == "take_loan":
        # 고금리 먼저 상환: 지금 갚을 수 있는 더 비싼 기존 대출이 있으면 새 대출 대신 그걸 먼저 갚는다
        rate = (raw_call("get_credit").get("rates") or {}).get(a.get("kind"))
        cash = raw_call("get_status")["company"]["cash"] - reserved_cash()  # 예약 현금은 상환에 안 씀
        for l in raw_call("get_economy").get("loans") or []:
            r = l.get("rate") or l.get("interestRate") or 0
            bal = l.get("balance") or l.get("principal") or l.get("amount") or 0
            lid = l.get("id") or l.get("loanId")
            if rate is not None and r > rate and bal and cash >= bal:
                return f"기존 대출 {lid}(금리 {r:.2%}, 잔액 {bal:,.0f})가 새 대출 금리 {rate:.2%}보다 비싸고 현금으로 갚을 수 있음 → 먼저 repay_loan"
    return None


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
    if g["passed"] and not dry and req.get("tool") in ("build", "lease_clinic"):
        try:  # 채점기용 예측 장부(30게임일 뒤 실제와 비교, 주인 @실행 12-18)
            import scorer
            scorer.record(req, raw_call("get_status")["gameDate"]["dayIndex"])
        except Exception as e:
            log({"type": "evaluation", "subtype": "lesson", "role": "scorer", "note": f"예측 기록 실패: {str(e)[:150]}"})
    return out


TOOLS_CACHE = os.path.join(HERE, "tools_cache.json")
TOOLS_TTL = 6 * 3600  # 서버 도구 정의는 대회 중 안 바뀜 → 6시간마다만 새로 받음(주인 @실행 12-18)


def _server_tools():
    """서버 tools/list 를 파일에 한 번 저장해 두고 쓴다. 서버가 느리거나 502 여도 점검이 안 멈추게.
    캐시가 없거나 오래됐으면 받아 오고(일시 오류 2번 재시도), 받기 실패 땐 오래된 캐시라도 쓴다."""
    old = None
    try:
        with open(TOOLS_CACHE) as f:
            old = json.load(f)
        if time.time() - old.get("savedAt", 0) < TOOLS_TTL and old.get("tools"):
            return old["tools"]
    except Exception:
        old = None
    err = None
    for i in range(1 + len(RETRY_WAIT)):
        try:
            tools = _rpc("tools/list", {})["result"]["tools"]
            tmp = f"{TOOLS_CACHE}.{os.getpid()}.tmp"
            with open(tmp, "w") as f:
                json.dump({"savedAt": time.time(), "tools": tools}, f, ensure_ascii=False)
            os.replace(tmp, TOOLS_CACHE)
            return tools
        except Exception as e:
            err = e
            if not _transient(e) or i >= len(RETRY_WAIT):
                break
            time.sleep(RETRY_WAIT[i] * tun("RETRY_SCALE"))
    if old and old.get("tools"):
        log({"type": "evaluation", "subtype": "lesson", "role": "system",
             "note": f"tools/list 실패, 저장된 도구 목록 사용: {str(err)[:200]}"})
        return old["tools"]
    raise err


def tool_schemas(names):
    """서버 도구 정의 중 names 만 Anthropic tool 형식으로. 정렬해서 캐시가 깨지지 않게."""
    by = {t["name"]: t for t in _server_tools()}
    out = []
    for n in sorted(set(names)):
        if n in by:
            t = by[n]
            out.append({"name": n, "description": t.get("description", "")[:1200],
                        "input_schema": t.get("inputSchema", {"type": "object", "properties": {}})})
    return out


def calls_made():
    return _n_calls["n"]
