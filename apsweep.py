#!/usr/bin/env python3
"""행동력 소진 단계(LLM 0토큰): 하루 마감 직전 남은 행동력을 ① 인사 ② 조사 순서로 다 쓴다.
행동력은 이월되지 않으므로 남기면 손해(룰북 P-6). 인사 규칙은 룰북 H·R·S(기존 apdays 에서 옮김, 해고·교체는 하지 않음).
사용: python3 apsweep.py   (loop.py 가 하루 마감 약 40초 전에 부름)
환경변수: SWEEP_HR=0 이면 인사 건너뜀, SWEEP_SURVEY=0 이면 조사 건너뜀."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, intel, staffing

RANGE = [[4000, 6000], [8000, 10000], [10000, 12000], [15000, 25000], [30000, 50000]]  # 직급별 급여 범위
PATH = os.path.join(game.HERE, "apsweep_state.json")


def busy(r):
    return "모자" in str(r) or "부족" in str(r)


def main():
    sw = json.load(open(PATH)) if os.path.exists(PATH) else {"bi": 0}
    st = game.raw_call("get_status")
    me = st["company"]["id"]; day = st["gameDate"]["dayIndex"]; ap = st["actionPoints"]["left"]
    s = state.load() or {}
    fixed = s.get("monthlyFixed") or 2000000
    game.set_cycle(f"d{day}-apsweep")
    used = []

    if os.environ.get("SWEEP_HR", "1") != "0":
        staff = game.raw_call("get_staff")
        emps = staff.get("staff", [])
        payroll = sum(e["salary"] for e in emps)
        cap = 0.05 * fixed  # H-5: 본사 인건비 ≤ 월 고정비 5%
        for e in emps:  # S-1: 기대 급여보다 낮으면 맞춤(행동력 안 듦)
            if e["salary"] < e.get("expected", 0) and payroll + e["expected"] - e["salary"] <= cap:
                r = game.call("update_employee", {"employeeId": e["id"], "salary": e["expected"]}, role="apsweep")
                payroll += e["expected"] - e["salary"]; used.append(f"S-1 {e['name']}")
        for e in emps:  # R-1·R-2: 승진 욕심 직원만, 능력 기준 직급 아래, 만족도 낮을 때, 급여는 다음 직급 최저
            if ap < 1:
                break
            if ("승진 욕심" in e.get("traits", []) or "야망" in e.get("traits", [])) and e["rank"] < min(4, e["ability"] // 25) and e["satisfaction"] < 56:
                sal = max(RANGE[e["rank"] + 1][0], e["salary"])
                if payroll + sal - e["salary"] > cap:
                    continue
                r = game.call("update_employee", {"employeeId": e["id"], "promote": True, "salary": sal}, role="apsweep")
                if not busy(r):
                    ap -= 1; payroll += sal - e["salary"]; used.append(f"승진 {e['name']}")
        try:  # 부서 배치(주인 @실행 12-18): 필요 부서 최소 1명, 총괄 계획 목표 쪽으로 하루 2명까지(행동력 안 듦)
            used += staffing.run(day, staff, ap)
            staff = game.raw_call("get_staff"); emps = staff.get("staff", [])
        except Exception as ex:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "staffing", "day": day, "note": f"부서 배치 실패: {str(ex)[:200]}"})
        depts = [e["dept"] for e in emps]
        try:
            short = staffing.short_depts(day, emps)  # 계획·필요 대비 모자란 부서(채용은 여기 먼저)
        except Exception:
            short = set()
        for c in sorted(staff.get("candidates", []), key=lambda c: (c["dept"] not in short, -c["ability"])):  # H-1~3 채용, 모자란 부서 먼저
            if ap < 2:
                break
            ok = None
            if c["rank"] >= 1:
                ok = "H-3" if c["ability"] >= 85 and c["salary"] <= RANGE[c["rank"]][0] * 1.2 else None
            elif c["ability"] >= 85:
                ok = "H-1"
            elif c["ability"] >= 70 and (c["dept"] not in depts or c["dept"] in short):
                ok = "H-2"  # 없는 부서이거나 총괄 계획·필요 대비 모자란 부서
            if ok and payroll + c["salary"] <= cap:
                r = game.call("hire", {"candidateId": c["id"], "dept": c["dept"]}, role="apsweep")
                if "employed" in str(r):
                    ap -= 2; payroll += c["salary"]; depts.append(c["dept"]); used.append(f"{ok} 채용 {c['name']}")
        ap = game.raw_call("get_status")["actionPoints"]["left"]

    if os.environ.get("SWEEP_SURVEY", "1") != "0" and ap >= 1:
        world = game.raw_call("get_world", {"withLand": True})
        seen = intel.surveyed_days()
        targets = [(b["x"], b["y"]) for b in world.get("buildings", [])
                   if b.get("companyId") != me and b.get("type") not in ("retail", "house", "newspaper", "radio", "tv")]
        targets.sort(key=lambda t: seen.get(f"{t[0]},{t[1]}", -1))  # 안 본 곳 먼저, 그다음 오래된 순
        blocks = [f"{r}{c}" for r in "ABCDEFGHIJ" for c in range(1, 11)]
        n = 0
        for x, y in targets:
            if ap < 1:
                break
            r = game.call("survey_facility", {"x": x, "y": y}, role="apsweep")  # game.call 이 장부에 기록
            if busy(r):
                break
            if isinstance(r, dict) and "revenue" in r:
                n += 1
                ap = game.raw_call("get_status")["actionPoints"]["left"]  # 조사 할인(surveyDiscount)이 있어 실제 값을 다시 읽음
                if n % 4 == 0 and ap >= 1:  # 네 번에 한 번은 블록 조사(수요·인력)
                    b = blocks[sw["bi"] % len(blocks)]; sw["bi"] += 1
                    rb = game.call("survey_block", {"block": b}, role="apsweep")
                    if isinstance(rb, dict) and "topGroups" in rb:
                        ap = game.raw_call("get_status")["actionPoints"]["left"]
                        game.log({"type": "observation", "subtype": "block", "day": day, "block": b,
                                  "topGroups": rb.get("topGroups"), "labor": rb.get("labor")})
        used.append(f"시설 조사 {n}곳")

    json.dump(sw, open(PATH, "w"))
    left = game.raw_call("get_status")["actionPoints"]["left"]
    game.log({"type": "decision", "role": "apsweep", "day": day, "used": used, "apLeft": left, "llmTokens": 0})
    print(day, used, "남은 행동력", left)


if __name__ == "__main__":
    main()
