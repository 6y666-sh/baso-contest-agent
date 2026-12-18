#!/usr/bin/env python3
"""BASO 게임 MCP 호출 래퍼: 도구 화이트리스트, 조회/행동 구분, 4단계 확인, 로그.
환경변수 BASO_MCP_URL 에 대회 회사 연결 주소(…/mcp?token=lnk_…)를 넣는다. 토큰은 파일에 쓰지 않는다."""
import json, os, time, urllib.request, datetime, uuid, subprocess, tempfile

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
# 투자 행동은 관문(guard.py)을 거쳐야 한다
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


def log(entry):
    """룰북 6장 5종 로그(observation/judgment/decision/authority/evaluation) + token 을 JSONL 로."""
    os.makedirs(LOG_DIR, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)
    rec = {"t": now.strftime("%Y-%m-%d %H:%M:%S KST"), "cycle": _cycle["id"],
           "logId": "C" + now.strftime("%m%d%H%M%S") + uuid.uuid4().hex[:4], "rulebook": "v3.8"}
    rec.update(entry)
    with open(os.path.join(LOG_DIR, now.strftime("%Y-%m-%d") + ".jsonl"), "a") as f:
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


def raw_call(tool, args=None):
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
    """룰북 v3.8 관문(운영 스레드의 guard.py)을 대회 회사 연결로 부른다. req 형식은 guard.py 문서 참고."""
    tools_dir = os.environ.get("BASO_TOOLS_DIR") or (os.path.join(HERE, "baso-tools") if os.path.isdir(os.path.join(HERE, "baso-tools")) else "/mnt/project-files/baso-tools")
    tmp = tempfile.mkdtemp(prefix="gate")
    mcp = os.path.join(tmp, "mcp.sh")
    with open(mcp, "w") as f:  # 토큰은 환경변수에서만 읽음
        f.write('#!/bin/bash\ncurl -sS -m 60 -X POST "$BASO_MCP_URL" -H "Content-Type: application/json" '
                '-H "Accept: application/json, text/event-stream" '
                '-d "{\\"jsonrpc\\":\\"2.0\\",\\"id\\":1,\\"method\\":\\"$1\\",\\"params\\":${2:-{\\}}}" | sed -n "s/^data: //p"\n')
    callsh = os.path.join(tmp, "call.sh")
    src = open(os.path.join(tools_dir, "call.sh")).read().replace("/tmp/bin/mcp.sh", mcp)
    with open(callsh, "w") as f:
        f.write(src)
    os.chmod(mcp, 0o755); os.chmod(callsh, 0o755)
    env = dict(os.environ, GUARD_CALL=callsh, GUARD_LOG=os.path.join(HERE, "gatelog.py"),
               GUARD_APSTATE=os.path.join(HERE, "state.json"))
    args = ["python3", "-I", os.path.join(tools_dir, "guard.py"), json.dumps(req, ensure_ascii=False), "--json"]
    if dry:
        args.append("--dry")
    p = subprocess.run(args, capture_output=True, text=True, env=env, timeout=300)
    out = p.stdout.strip()
    log({"type": "authority", "role": "chief", "gate": out[-1500:], "exit": p.returncode, "dry": dry})
    if p.returncode == 0 and not dry and req.get("tool") in VERIFY:
        after = raw_call(VERIFY[req["tool"]], {})
        return {"gate": out[-1500:], "passed": True, "verify": _brief(after)}
    return {"gate": out[-1500:], "passed": p.returncode == 0, "stderr": p.stderr[-300:]}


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
