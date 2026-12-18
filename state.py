#!/usr/bin/env python3
"""단기 기억: 상태 요약 1장(state.json). 담당·총괄은 이것만 읽고 시작한다(계획 11-6). LLM 없음."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

PATH = os.path.join(game.HERE, "state.json")
CONTEST_DAYS = os.environ.get("CONTEST_DAYS")  # 게임일로 정할 때만. 대회 날엔 CONTEST_END 를 쓴다
CONTEST_END = os.environ.get("CONTEST_END")    # 대회 끝 시각(epoch 초). contest_start.sh 가 그날 17:00 KST 로 넣는다(주인 @실행 12-18)
SEC_PER_DAY = float(os.environ.get("SEC_PER_DAY", "120"))  # 게임 하루 = 실제 2분


def seconds_left():
    import time
    return float(CONTEST_END) - time.time() if CONTEST_END else None


def monthly_fixed(report):
    """월 보고서 한 달치에서 매달 나가는 비용만(법인세 연말 정산 kind tax 는 뺌)."""
    items = report.get("items") or []
    if not items:
        return -report.get("total", 0)
    return -sum(i.get("amount", 0) for i in items if i.get("kind") != "tax")


def _polish_ratio(v):
    """서버 다듬기는 퍼센트, polishMax 는 비율 → 맞춰 비교(주인 @실행 12-18)."""
    return (v or 0) / 100.0  # 늘 퍼센트(1 = 1%) — 예전엔 1 이하를 비율로 읽어 1%를 100%로 봄


def build(prev=None):
    st = game.raw_call("get_status")
    rep = game.raw_call("get_company_report")
    cr = game.raw_call("get_credit")
    day = st["gameDate"]["dayIndex"]
    start = int(os.environ.get("CONTEST_START_DAY", str((prev or {}).get("startDay", day))))
    fac = rep.get("operations", {}).get("facilities", [])
    daily = sum(f.get("yesterdayProfit", 0) for f in fac)
    mr = rep.get("pnl", {}).get("monthlyReports", [])
    # 월 고정비 = 지난달 비용에서 법인세(연 1회, kind "tax")를 뺀 것. 법인세는 실제 내는 날이 30일 안이면 예측에서만 뺀다(주인 @실행 12-18)
    fixed = monthly_fixed(mr[0]) if mr else (prev or {}).get("monthlyFixed", 0)
    tax = st.get("tax") or {}
    tax30 = (tax.get("estimatedDue") or 0) if (tax.get("nextDueDay") or 10**9) - day <= 30 else 0
    fin = rep.get("finance", {})
    eco = game.raw_call("get_economy")
    eco_loans = eco.get("loans")  # loanId 포함(repay_loan 에 필요)
    rsv = game.reserves(eco.get("buildings") or [])  # 예약 현금(주인 승인 대기 건설), 대상 건물이 생기면 자동 해제
    rsv_amt = sum(r.get("amount", 0) for r in rsv)
    cash = st["company"]["cash"]
    season_left = st.get("season", {}).get("fullDaysLeft")
    if CONTEST_END:  # 시계 기준: 남은 실제 시간을 게임일로(게임 속도가 달라도 17:00 에 맞춰 단계가 바뀜)
        left = int(seconds_left() // SEC_PER_DAY)
    elif CONTEST_DAYS:
        left = int(CONTEST_DAYS) - (day - start)
    else:
        left = season_left
    if (CONTEST_END or CONTEST_DAYS) and season_left is not None:
        left = min(left, season_left)
    s = {
        "day": day, "startDay": start, "daysLeft": left,
        # 단계는 남은 일수 기준(대회 210일이면 0~3일 선점, ~100일 확장, ~150일 소형만, 그 뒤 현금화와 같음)
        "phase": "선점" if day - start < 3 else "확장" if left > 110 else "소형만" if left > 60 else "현금화",
        "secondsToMonthlySettlement": st["gameDate"].get("secondsToMonthlySettlement"),
        "cash": round(cash), "value": rep.get("value", {}).get("value"), "rank": rep.get("value", {}).get("rank"),
        "valueBreakdown": rep.get("value", {}).get("breakdown"),
        "monthlyFixed": round(fixed), "dailyOperatingProfit": round(daily),
        "cash30dForecast": round(cash + daily * 30 - fixed - tax30),  # 생존 신호용이라 예약분은 안 뺌(예약 때문에 감원·매각 신호가 뜨지 않게)
        "reservedCash": round(rsv_amt), "spendableCash": round(cash - rsv_amt),
        "reserves": [f"{r.get('id')}: {r.get('amount', 0):,.0f} 달러 묶임 — {r.get('why', '')} (쓸 수 있는 현금 = 현금 - 예약)" for r in rsv],
        "taxDueIn30d": round(tax30), "taxNextDueDay": tax.get("nextDueDay"),
        "loans": eco_loans or fin.get("loans"), "loanLimits": fin.get("loanLimits"),
        "grade": cr.get("grade"), "newRates": cr.get("rates"),
        "actionPoints": st["actionPoints"]["left"],
        "facilities": [{k: f.get(k) for k in ("buildingId", "x", "y", "type", "periodProfit", "yesterdayProfit")} for f in fac],
        "inventory": fin.get("inventory", {}).get("items"),
    }
    # 이상 신호: 총괄을 깨울 조건
    sig = []
    if s["cash30dForecast"] < 0.5 * fixed: sig.append("현금 예측이 고정비 0.5배 미만")
    if prev and prev.get("cash") and cash < prev["cash"] * 0.8: sig.append("현금 20% 넘게 감소")
    for f in fac:
        p = next((x for x in (prev or {}).get("facilities", []) if x["buildingId"] == f.get("buildingId")), None)
        if p and p.get("yesterdayProfit", 0) > 0 and f.get("yesterdayProfit", 0) < 0:
            sig.append(f"시설 {f.get('buildingId')} 적자 전환")
    if (s["secondsToMonthlySettlement"] or 9e9) < 3 * 120: sig.append("월 정산 3일 전")
    mail = game.raw_call("get_mail", {"unreadOnly": True, "limit": 10})
    n_unread = len(mail.get("mails", mail.get("mail", []))) if isinstance(mail, dict) else 0
    if n_unread: sig.append(f"안 읽은 메일 {n_unread}건(계약 제안 가능)")
    if os.path.exists(os.path.join(game.HERE, "pending_deal.json")): sig.append("대외 제안 대기(메일 응답)")
    try:
        import health
        sig += health.signals()  # 자동 작업 멈춤, 판매 체결률 저하
        import doctor
        sig += doctor.signals()  # 복구 담당 미해결 알림
    except Exception:
        pass
    try:
        sig += software_signals(s, prev)  # SW 개발 진행·출시 가능(주인 @실행 12-18: 출시는 총괄이 결정)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"SW 감시 오류: {str(e)[:200]}"})
    try:
        sig += exit_signals(s, fac, prev)  # 손절 신호(I-9, 주인 12-18 @실행)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"손절 감시 오류: {str(e)[:200]}"})
    try:
        sig += experiment_signals(s)  # 블루오션 실험 판정일(주인 @실행 12-18)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"실험 감시 오류: {str(e)[:200]}"})
    try:  # 노동시장 경보(주인 @실행 12-18): 막혔던 직군이 열리면 신사업 재검토 신호
        import labor
        lsig, _ = labor.check(s["day"])
        sig += lsig
        s["labor"] = labor.brief()
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"노동시장 감시 오류: {str(e)[:200]}"})
    try:  # 미뤄 둔 일 기한 도래(주인 @실행 12-18)
        import memory
        sig += memory.followup_signals(s["day"])
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"미뤄 둔 일 감시 오류: {str(e)[:200]}"})
    w = (s.get("cashForecast") or {}).get("warning")
    if w:
        sig.append("현금 예측 경고: " + w)
    s["signals"] = sig
    try:
        import intel
        s["competitors"] = intel.summary()  # 경쟁사 장부 요약: 총괄은 점검마다 읽고 결론 한 줄
    except Exception:
        pass
    try:  # 신사업 부서의 전략 메모: 총괄·담당이 매 점검 맨 먼저 읽는다
        st_memo = json.load(open(os.path.join(game.HERE, "strategy.json")))
        s["strategy"] = {k: st_memo.get(k) for k in ("updatedDay", "direction", "hypotheses", "checkedCandidates", "experimentIdeas", "watch", "lessons")}
        if len(json.dumps(s["strategy"], ensure_ascii=False)) > 2500:
            s["strategy"]["experimentIdeas"] = (st_memo.get("experimentIdeas") or [])[:3]
    except Exception:
        pass
    try:
        ex = json.load(open(os.path.join(game.HERE, "experiments.json")))
        s["experiments"] = [{k: e.get(k) for k in ("x", "y", "type", "item", "total", "successMetric", "judgeDay", "status")} for e in ex][-6:]
    except Exception:
        pass
    try:
        import ads
        s["ads"] = ads.active_brief(s.get("day") or 0)
    except Exception:
        pass
    try:  # 현금 흐름 예측(주인 @실행 12-18): 30·60일 현금, 정산·법인세 날짜, 60일 최저 현금, 투자 여력
        import cashflow
        s["cashForecast"] = cashflow.forecast(st, rep, reserved=rsv_amt)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"현금 예측 오류: {str(e)[:200]}"})
    try:
        import scorer
        s["scores"] = scorer.brief()
    except Exception:
        pass
    try:  # 과거 기록(주인 @실행 12-18): 결정 일지·시설 카드·후보 이력·교훈, 6,000자 한도
        import memory
        s["history"] = memory.build(s["day"], ((s.get("strategy") or {}).get("lessons")), eco)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"과거 기록 오류: {str(e)[:200]}"})
    try:  # 일 없는 인건비(주인 @실행 12-18): 자동 단계가 줄이지만 남은 게 있으면 총괄도 본다
        import idle
        s["idle"] = idle.scan(s.get("day") or 0, game.raw_call("get_economy"), idle.saved_state(), count=False)
    except Exception:
        pass
    try:  # 본사 직원 부서 현황·겹침 시험·총괄 계획(주인 @실행 12-18)
        import staffing
        s["staff"] = staffing.brief(game.raw_call("get_staff"))
    except Exception:
        pass
    for k in ("doNotTouch", "day1", "cycleNo", "lastExecution"):  # 사람이 정한 금지 목록·첫날 스캔은 날마다 이어 간다
        if prev and k in prev:
            s[k] = prev[k]
    return s


def software_signals(s, prev):
    """내 SW 프로젝트 진행을 상태 요약에 넣고, 출시 가능해질 때와 다듬기가 상한에 닿을 때 한 번씩 총괄을 깨운다."""
    m = game.raw_call("get_software_market")
    pmax = (m.get("rules") or {}).get("polishMax", 0.5)
    sent = dict((prev or {}).get("swSignaled") or {})
    out, projs = [], []
    for p in ((m.get("mine") or {}).get("projects") or []):
        projs.append({k: p.get(k) for k in ("id", "name", "kind", "scale", "state", "progress", "effort", "polish", "canRelease")})
        if p.get("state") != "dev" or not p.get("canRelease"):
            continue
        key = str(p["id"])
        if sent.get(key) is None:
            out.append(f"SW 출시 가능: {p['name']}(id {p['id']}) 공수 다 참, 다듬기 {_polish_ratio(p.get('polish')):.2f}/{pmax}(서버 값 {p.get('polish')}%). 자동 단계가 상한 근처 또는 15일 뒤 출시")
            sent[key] = "ready"
        elif sent[key] == "ready" and _polish_ratio(p.get("polish")) >= pmax * 0.98:
            out.append(f"SW 다듬기 상한: {p['name']}(id {p['id']}) 더 미뤄도 품질이 안 오름 → 출시 결정")
            sent[key] = "max"
    s["software"] = {"projects": projs, "polishMax": pmax,
                     "exportQuality": ((m.get("rules") or {}).get("market") or {}).get("exportQualityNow")}
    s["swSignaled"] = sent
    try:  # 자동 출시가 경쟁작 하위 25%에 못 미쳐 멈춘 프로젝트 → 총괄 판단(출시 또는 cancel_project)
        hold = json.load(open(os.path.join(game.HERE, "sw_hold.json")))
    except Exception:
        hold = {}
    for k, h in hold.items():
        out.append(f"SW 출시 판단 필요: {h.get('name')}(id {k}) {h.get('why')} (예측 {h.get('q')}, 상한 {h.get('qmax')}, 하위25% {h.get('p25')}, 중앙값 {h.get('p50')}). "
                   f"세 안 — ① {h.get('opt_release')} ② {h.get('opt_cancel')} ③ {h.get('opt_skill')}. "
                   f"release_project / cancel_project / configure_building trainingPerHead 중 결정(다듬기 끝난 뒤 3일 안에 없으면 자동 출시)")
    return out


EXIT_DAYS = 15  # 조건이 15게임일 이어지면 신호(그 뒤 15일마다 다시)


def experiment_signals(s):
    """판정일이 된 진행 중 실험을 총괄에게 알린다(성공이면 실측 근거로 일반 관문 거쳐 확장, 실패면 매각)."""
    try:
        ex = json.load(open(os.path.join(game.HERE, "experiments.json")))
    except Exception:
        return []
    out = []
    for e in ex:
        if e.get("status") == "active" and s["day"] >= (e.get("judgeDay") or 9e9):
            f = next((x for x in s.get("facilities", []) if x.get("x") == e.get("x") and x.get("y") == e.get("y")), {})
            out.append(f"실험 판정: {e.get('type')} ({e.get('x')},{e.get('y')}) 성공 기준 '{e.get('successMetric')}' vs 30일 순이익 {f.get('periodProfit')}, "
                       f"어제 {f.get('yesterdayProfit')} — 성공이면 실측 근거로 확장 검토, 실패면 매각(post_sale). 판정 뒤 experiments.json status 를 바꿀 것")
    return out


def exit_signals(s, fac, prev):
    """손절 신호: 투자 때 적은 퇴출 조건(exitrules.json) 또는 기본 조건(30일 순이익 < 0)이 15게임일 이어지면 총괄을 깨운다.
    가동 초기(checkAfterDay 전, 기본은 첫 30일)는 감시하지 않는다. 결정(매각 등)은 총괄이 한다."""
    try:
        rules = json.load(open(os.path.join(game.HERE, "exitrules.json")))
    except Exception:
        rules = {}
    watch = dict((prev or {}).get("exitWatch") or {})
    first = dict((prev or {}).get("firstSeen") or {})
    out, ratios = [], {}
    for f in fac:
        key = f"{f.get('x')},{f.get('y')}"
        first.setdefault(key, s["day"])
        r = rules.get(key, {})
        after = r.get("checkAfterDay", first[key] + 30)
        if s["day"] < after:
            watch.pop(key, None); continue
        why = []
        if (f.get("periodProfit") or 0) < r.get("minMonthlyProfit", 0):
            why.append(f"30일 순이익 {f.get('periodProfit'):,.0f} < {r.get('minMonthlyProfit', 0):,.0f}")
        item, lo = r.get("item"), r.get("minPriceRatio")
        if item and lo:
            if item not in ratios:
                it = (game.raw_call("get_market", {"item": item, "days": 31}).get("items") or [{}])[0]
                h = it.get("history") or []
                ratios[item] = (it.get("ratio"), (h[-1][1] < h[0][1]) if len(h) > 1 else False)
            ratio, falling = ratios[item]
            if ratio is not None and ratio < lo and falling:
                why.append(f"{item} 시세 {ratio}배 < {lo}배, 30일 하락")
        n = watch.get(key, 0) + 1 if why else 0
        watch[key] = n
        if n and n % EXIT_DAYS == 0:
            out.append(f"손절 검토: 시설 {f.get('buildingId')} {f.get('type')} ({key}) — {'; '.join(why)} 가 {n}일째")
    s["exitWatch"], s["firstSeen"] = watch, first
    return out


def save(s):
    tmp = PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def load():
    try:
        return json.load(open(PATH))
    except Exception:
        return None


if __name__ == "__main__":
    s = build(load()); save(s); print(json.dumps(s, ensure_ascii=False)[:2000])
