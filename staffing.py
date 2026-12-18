#!/usr/bin/env python3
"""본사 직원 부서 배치(주인 @실행 12-18: 직원 부서도 필요에 따라 분배). LLM 없음, apsweep 가 인사 단계에서 부른다.
서버 사실(get_staff/get_rules staff): 부서 효과 effects = 조사 할인(survey)·영업 +10%(sales)·이자 x0.8(finance)·건설비 x0.9(construction)·
만족도 하락 x0.5(hr). 연구(research)·시설관리(facility)는 효과 값이 안 보임. 직원마다 행동력 +1(능력 70 이상 +2 더), 부서 무관.
부서 이동(update_employee dept)은 행동력이 안 든다(승진만 듦).

1 겹침 시험(한 번): 같은 부서 사람이 늘면 효과가 커지는지 모른다 → 재무 1명을 조사로 옮기고 다음 날 effects 를 비교해
  staffing.json stacking 에 기록(재무 7→6, 조사 1→2). 결과가 나오기 전엔 다른 이동을 하지 않는다.
2 필요 계산: 대출 있음 → finance, 건설 계획(총괄 staffPlan·진행 중 실험·최근 투자) → construction, 판매 품목 있음 → sales,
  매일 조사 → survey, 직원 5명 이상 → hr. 필요한 효과 부서마다 능력 좋은 사람 최소 1명.
3 총괄 계획(staffPlan: {dept: 목표 인원}, decisions tool=set_staff_plan)이 있으면 그 목표 쪽으로, 겹침 효과가 없는 부서는 1명만 남기고 옮긴다.
4 제약: 하루 이동 최대 MOVES_PER_DAY 명, 만족도가 위험선+5 아래인 사람은 안 옮김, 효과 부서의 마지막 1명은 안 뺌. 모든 이동은 사유와 함께 로그."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

PATH = os.path.join(game.HERE, "staffing.json")
EFFECT = {"finance": "interestMul", "construction": "buildCostMul", "sales": "salesBonus", "survey": "surveyDiscount", "hr": "hrDecayMul"}
MOVES_PER_DAY = 2


def load():
    try:
        return json.load(open(PATH))
    except Exception:
        return {}


def save(d):
    tmp = PATH + ".tmp"; json.dump(d, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, PATH)


def set_plan(args, dry=False):
    """총괄 결정 tool=set_staff_plan {targets:{dept:n}, why}. 부서 이름·인원만 받고 실제 이동은 apsweep 가 하루 몇 명씩."""
    t = args.get("targets") or {}
    depts = set(game.raw_call("get_rules")["staff"]["depts"])
    bad = [k for k in t if k not in depts or not isinstance(t[k], int) or t[k] < 0]
    if bad:
        return {"error": f"부서 이름·인원이 잘못됨: {bad} (부서: {sorted(depts)})"}
    d = load()
    d["plan"] = {"targets": t, "why": str(args.get("why"))[:300], "day": game.raw_call("get_status")["gameDate"]["dayIndex"]}
    if not dry:
        save(d)
    game.log({"type": "decision", "role": "chief", "tool": "set_staff_plan", "args": args, "dry": dry})
    return {"ok": True, "plan": d["plan"]}


def safe(e):
    return e.get("status") == "employed" and e.get("satisfaction", 0) >= e.get("danger", 0) + 5 and e.get("state") != "danger"


def needs(day):
    """효과가 필요한 부서(이유)."""
    import state as _st
    s = _st.load() or {}
    out = {}
    if s.get("loans"):
        out["finance"] = "대출이 있어 이자 x0.8"
    try:
        ex = [e for e in json.load(open(os.path.join(game.HERE, "experiments.json"))) if e.get("status") == "active"]
    except Exception:
        ex = []
    plan = (load().get("plan") or {}).get("targets") or {}
    if plan.get("construction") or ex or (s.get("phase") in ("선점", "확장")):
        out["construction"] = "건설 계획·확장 단계라 건설비 x0.9"
    if s.get("inventory") or s.get("facilities"):
        out["sales"] = "판매 품목이 있어 영업 +10%"
    out["survey"] = "매일 경쟁사 조사라 조사 할인"
    out["hr"] = "직원 만족도 하락 절반"
    return out


def run(day, staff, ap_left, dry=False):
    """하루 한 번. 돌려줌: 한 일 목록."""
    d = load()
    emps = [e for e in staff.get("staff", []) if e.get("status") == "employed"]
    eff = staff.get("effects") or {}
    by = {}
    for e in emps:
        by.setdefault(e["dept"], []).append(e)
    used = []

    def move(e, dept, why):
        if dry:
            used.append(f"(dry) {e['name']} {e['dept']}→{dept}"); return True
        r = game.call("update_employee", {"employeeId": e["id"], "dept": dept}, role="apsweep")
        ok = "error" not in str(r)[:200].lower()
        game.log({"type": "decision", "role": "staffing", "tool": "update_employee", "day": day, "ok": ok,
                  "args": {"employeeId": e["id"], "dept": dept}, "why": f"{e['name']}(능력 {e['ability']}) {e['dept']}→{dept}: {why}",
                  "result": str(r)[:200], "llmTokens": 0})
        if ok:
            by[e["dept"]].remove(e); by.setdefault(dept, []).append(e); e["dept"] = dept
            used.append(f"{e['name']} {dept}")
        return ok

    # 1 겹침 시험
    t = d.get("stackTest")
    if t is None and len(by.get("finance", [])) >= 2 and by.get("survey"):
        cand = sorted([e for e in by["finance"] if safe(e)], key=lambda e: e["ability"])
        if cand:
            e = cand[0]
            before = dict(eff)
            if move(e, "survey", "겹침 시험: 재무 인원 1명 줄이고 조사 1명 늘려 효과 값 변화 확인"):
                d["stackTest"] = {"day": day, "before": before, "moved": e["id"], "from": "finance", "to": "survey"}
                if not dry:
                    save(d)
                game.log({"type": "observation", "role": "staffing", "day": day, "note": f"겹침 시험 시작, 효과 {before}", "llmTokens": 0})
                return used  # 결과 나올 때까지 다른 이동 없음(옮길 안전한 사람이 없으면 시험은 미루고 아래 배치는 진행)
    if t and "result" not in t:
        if day <= t["day"]:
            return used  # 효과는 다음 날 바뀔 수 있어 기다림
        after = dict(eff)
        res = {k: {"before": t["before"].get(k), "after": after.get(k)} for k in EFFECT.values()}
        stacking = {"finance": after.get("interestMul") != t["before"].get("interestMul"),
                    "survey": after.get("surveyDiscount") != t["before"].get("surveyDiscount")}
        t["result"] = res; t["stacking"] = stacking; t["checkedDay"] = day
        d["stacking"] = stacking
        if not dry:
            save(d)
        game.log({"type": "evaluation", "subtype": "lesson", "role": "staffing", "day": day,
                  "note": f"부서 겹침 시험 결과: 재무 7→6 이자 {res['interestMul']}, 조사 1→2 할인 {res['surveyDiscount']} → "
                          f"{'인원 수가 효과에 영향' if any(stacking.values()) else '1명이면 효과 같음(겹침 없음)'}", "llmTokens": 0})
    stack_any = any((d.get("stacking") or {}).values())

    # 2·3 필요 부서 최소 1명, 계획 목표 쪽으로
    need = needs(day)
    plan = (d.get("plan") or {}).get("targets") or {}
    moves = 0
    for dept, why in need.items():
        if moves >= MOVES_PER_DAY:
            break
        if by.get(dept):
            continue
        # 사람이 가장 많은 부서(1명 넘게)에서 능력 높은 안전한 사람을 데려옴
        donors = sorted([k for k, v in by.items() if len(v) > max(1, plan.get(k, 0))], key=lambda k: -len(by[k]))
        for k in donors:
            cand = sorted([e for e in by[k] if safe(e)], key=lambda e: -e["ability"])
            if cand and move(cand[0], dept, f"{why} — 부서에 사람이 없음"):
                moves += 1
                break
    for dept, n in plan.items():
        while moves < MOVES_PER_DAY and len(by.get(dept, [])) < n:
            donors = sorted([k for k, v in by.items() if k != dept and len(v) > max(1, plan.get(k, 1 if k in need else 0))],
                            key=lambda k: -(len(by[k]) - plan.get(k, 1)))
            cand = [e for k in donors for e in sorted(by[k], key=lambda e: -e["ability"]) if safe(e)]
            if not cand or not move(cand[0], dept, f"총괄 계획 {dept} {n}명({(d.get('plan') or {}).get('why', '')[:80]})"):
                break
            moves += 1
    if not stack_any and d.get("stacking") is not None and not plan:
        pass  # 겹침이 없으면 남는 사람은 행동력만 내므로 그대로 둠(옮길 이득 없음)
    return used


def short_depts(day, emps):
    """채용 우선 부서: 필요한데 사람이 없거나, 총괄 계획 목표보다 적은 부서."""
    cnt = {}
    for e in emps:
        if e.get("status", "employed") == "employed":
            cnt[e["dept"]] = cnt.get(e["dept"], 0) + 1
    plan = (load().get("plan") or {}).get("targets") or {}
    out = {k for k in needs(day) if not cnt.get(k)}
    out |= {k for k, n in plan.items() if cnt.get(k, 0) < n}
    return out


def brief(staff=None):
    """state.py 요약용."""
    d = load()
    out = {}
    if staff:
        cnt = {}
        for e in staff.get("staff", []):
            cnt[e["dept"]] = cnt.get(e["dept"], 0) + 1
        out = {"depts": cnt, "effects": staff.get("effects"), "payrollMonthly": sum(e.get("salary", 0) for e in staff.get("staff", []))}
    return {**out, "stacking": d.get("stacking"), "plan": d.get("plan"), "stackTest": {k: v for k, v in (d.get("stackTest") or {}).items() if k != "before"}}
