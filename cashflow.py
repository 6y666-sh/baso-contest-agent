#!/usr/bin/env python3
"""현금 흐름 예측 계산기(주인 @실행 12-18, LLM 0토큰). 재무 담당이 어림하던 30·60일 현금을 숫자로 계산한다.
서버 사실(get_company_report pnl):
- 매일 들고 나는 돈 = last30 의 매출(spotSales·freightIncome 등) - 변동비(spotPurchases·freight·crewFees·storage) → 30으로 나눔.
- 월 정산(30게임일마다, dayIndex % 30 == 0): 현장 인건비·운영비·직원 급여·이자·재산세·부가세 등 monthlyReports 한 달치(법인세 kind tax 제외).
  최근 3달 중앙값을 다음 정산액으로 본다.
- 법인세: get_status tax.nextDueDay 에 estimatedDue.
- 투자(build·land)와 대출 상환은 예측에 넣지 않는다(결정이므로). 예약 현금은 따로 보여 준다.
결과는 forecast() 가 돌려주고 cashflow.json 에 날짜별로 쌓는다(채점기가 30일 뒤 실제와 비교)."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

PATH = os.path.join(game.HERE, "cashflow.json")
MONTH = 30
VAR = ("spotPurchases", "freight", "crewFees", "storage")


def _median(v):
    v = sorted(v)
    return v[len(v) // 2] if v else 0


def settlement_amount(rep):
    mr = (rep.get("pnl") or {}).get("monthlyReports") or []
    vals = [-sum(i.get("amount", 0) for i in m.get("items") or [] if i.get("kind") != "tax") for m in mr[:3]]
    return _median([v for v in vals if v > 0])


def daily_flow(rep):
    l30 = (rep.get("pnl") or {}).get("last30") or {}
    rev = l30.get("totalRevenue")
    if rev is None:
        rev = sum((l30.get("revenue") or {}).values())
    var = sum((l30.get("costs") or {}).get(k, 0) for k in VAR)
    return (rev - var) / 30.0, rev / 30.0, var / 30.0


def forecast(st=None, rep=None, reserved=0.0, horizon=60, save=True):
    st = st or game.raw_call("get_status")
    rep = rep or game.raw_call("get_company_report")
    day = st["gameDate"]["dayIndex"]; cash = st["company"]["cash"]
    flow, rev, var = daily_flow(rep)
    settle = settlement_amount(rep)
    tax = st.get("tax") or {}
    tax_day, tax_amt = tax.get("nextDueDay"), tax.get("estimatedDue") or 0
    path, c, low, low_day, events = [], cash, cash, day, []
    for d in range(day + 1, day + horizon + 1):
        c += flow
        if d % MONTH == 0:
            c -= settle; events.append(f"{d}일차 월 정산 -{settle:,.0f}")
        if tax_day == d:
            c -= tax_amt; events.append(f"{d}일차 법인세 -{tax_amt:,.0f}")
        path.append(round(c))
        if c < low:
            low, low_day = c, d
    out = {"day": day, "cash": round(cash), "dailyFlow": round(flow), "dailyRevenue": round(rev), "dailyVariableCost": round(var),
           "settlement": round(settle), "nextSettlementDay": (day // MONTH + 1) * MONTH,
           "tax": {"day": tax_day, "amount": round(tax_amt), "inHorizon": bool(tax_day and tax_day <= day + horizon)},
           "cash30": path[29] if len(path) >= 30 else None, "cash60": path[-1] if path else None,
           "minCash": round(low), "minCashDay": low_day, "events": events[:6],
           "survivalLine": round(0.5 * settle),  # 룰북 F-1: 월 고정비 0.5배
           "investRoom": round(max(0, low - reserved - settle)),  # 60일 최저 현금에서 예약분과 한 달 정산을 남기고 쓸 수 있는 돈
           "reserved": round(reserved)}
    out["warning"] = (f"60일 안 최저 현금 {low:,.0f}({low_day}일차) < 생존선 {out['survivalLine']:,.0f}" if low < out["survivalLine"] else None)
    if save:
        try:
            h = json.load(open(PATH))
        except Exception:
            h = {}
        h[str(day)] = {k: out[k] for k in ("cash", "cash30", "cash60", "minCash", "dailyFlow", "settlement")}
        keep = sorted(h, key=int)[-120:]
        h = {k: h[k] for k in keep}
        tmp = PATH + ".tmp"; json.dump(h, open(tmp, "w")); os.replace(tmp, PATH)
    return out


if __name__ == "__main__":
    print(json.dumps(forecast(save=False), ensure_ascii=False, indent=1))
