#!/usr/bin/env python3
"""단기 기억: 상태 요약 1장(state.json). 담당·총괄은 이것만 읽고 시작한다(계획 11-6). LLM 없음."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

PATH = os.path.join(game.HERE, "state.json")
CONTEST_DAYS = os.environ.get("CONTEST_DAYS")  # 대회 날엔 210. 없으면 시즌 남은 일수(fullDaysLeft)를 쓴다


def build(prev=None):
    st = game.raw_call("get_status")
    rep = game.raw_call("get_company_report")
    cr = game.raw_call("get_credit")
    day = st["gameDate"]["dayIndex"]
    start = int(os.environ.get("CONTEST_START_DAY", str((prev or {}).get("startDay", day))))
    fac = rep.get("operations", {}).get("facilities", [])
    daily = sum(f.get("yesterdayProfit", 0) for f in fac)
    mr = rep.get("pnl", {}).get("monthlyReports", [])
    fixed = -mr[0]["total"] if mr else (prev or {}).get("monthlyFixed", 0)
    fin = rep.get("finance", {})
    eco_loans = game.raw_call("get_economy").get("loans")  # loanId 포함(repay_loan 에 필요)
    cash = st["company"]["cash"]
    season_left = st.get("season", {}).get("fullDaysLeft")
    left = int(CONTEST_DAYS) - (day - start) if CONTEST_DAYS else season_left
    if CONTEST_DAYS and season_left is not None:
        left = min(left, season_left)
    s = {
        "day": day, "startDay": start, "daysLeft": left,
        # 단계는 남은 일수 기준(대회 210일이면 0~3일 선점, ~100일 확장, ~150일 소형만, 그 뒤 현금화와 같음)
        "phase": "선점" if day - start < 3 else "확장" if left > 110 else "소형만" if left > 60 else "현금화",
        "secondsToMonthlySettlement": st["gameDate"].get("secondsToMonthlySettlement"),
        "cash": round(cash), "value": rep.get("value", {}).get("value"), "rank": rep.get("value", {}).get("rank"),
        "valueBreakdown": rep.get("value", {}).get("breakdown"),
        "monthlyFixed": round(fixed), "dailyOperatingProfit": round(daily),
        "cash30dForecast": round(cash + daily * 30 - fixed),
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
    try:
        import health
        sig += health.signals()  # 자동 작업 멈춤, 판매 체결률 저하
    except Exception:
        pass
    s["signals"] = sig
    try:
        import intel
        s["competitors"] = intel.summary()  # 경쟁사 장부 요약: 총괄은 점검마다 읽고 결론 한 줄
    except Exception:
        pass
    for k in ("doNotTouch", "day1"):  # 사람이 정한 금지 목록·첫날 스캔은 날마다 이어 간다
        if prev and k in prev:
            s[k] = prev[k]
    return s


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
