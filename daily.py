#!/usr/bin/env python3
"""매일 운영 단계(LLM 0토큰): ① 산출물 판매 ② 병원 장비 설치·부족분 매수. 돈이 크게 나가는 결정은 하지 않는다.
- 판매: 우리 시설이 만든 품목을 시장가 x1.00~1.20 지정가로(주인 결정 12-17: +20% 안쪽, autoSell 안 씀).
  전날 주문이 거의 다 팔렸으면 배수 +0.02, 많이 남았으면 -0.03. 체결률은 health 에 기록(3일 연속 30% 미만이면 총괄 신호).
- 장비: 재고 장비는 바로 설치, 부족분은 현물 매수(호가 = 오늘 spotBuy, 하루 총액은 현금 5% 안쪽까지).
- 보조금: list_subsidy_programs 의 eligible 이 생기면 바로 apply_subsidy(돈 안 나감).
- SW 출시: 출시 가능해지면 다듬기 상한에 닿거나 10게임일 지나면 참고가로 release_project.
- 작업마다 실패는 health 에 기록, 3번 연속 실패면 그 작업 3게임일 멈춤.
환경변수: DAILY_SELL=0 / DAILY_EQUIP=0 으로 끌 수 있음(다른 프로그램이 같은 일을 할 때만)."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, health

PATH = os.path.join(game.HERE, "sellstate.json")
MINUP, MAXUP = 1.00, 1.20
NOT_FOR_SALE = {"medical_equipment"}  # 우리가 쓰는 것


def failed(r):
    """game.call 은 행동 결과를 {"result": ...} 로 감싼다. 차단·실패 모두 잡는다."""
    res = r.get("result")
    return "error" in r or (isinstance(res, dict) and "error" in res)


def sell(day, eco, ss):
    inv = eco.get("inventory", {}) or {}
    prod = (eco.get("reports", {}).get("daily", {}) or {}).get("produced", {}) or {}
    items = set(ss.setdefault("_items", [])) | set(prod)
    ss["_items"] = sorted(items)
    done, errs = [], []
    for item in sorted(items - NOT_FOR_SALE):
        q = int(inv.get(item, 0) or 0)
        s = ss.setdefault(item, {"up": 1.10, "lastQty": 0, "lastDay": None})
        if s["lastDay"] is not None and s["lastDay"] < day and s["lastQty"] > 0:
            left = max(0, q - prod.get(item, 0)) / max(1, s["lastQty"])
            health.fill(item, 1 - min(1, left))
            s["up"] = min(MAXUP, s["up"] + 0.02) if left < 0.3 else max(MINUP, s["up"] - 0.03)
        if q <= 0:
            s["lastQty"] = 0
            continue
        m = (game.raw_call("get_market", {"item": item, "days": 2}).get("items") or [{}])[0]
        price = m.get("price")
        if not price:
            continue
        lp = round(price * s["up"], 2)
        r = game.call("spot_trade", {"side": "sell", "item": item, "qty": q, "limitPrice": lp}, role="daily")
        if failed(r):
            # 한 품목이 막혀도(예: 시세가 그 사이 내려 1.2배 상한 차단) 나머지 품목은 계속 판다(주인 @실행 12-18)
            errs.append(f"{item} 판매 실패: {str(r)[:200]}")
            continue
        s.update(lastQty=q, lastDay=day)
        done.append(f"{item} {q}@{lp}(x{s['up']:.2f})")
    if errs and not done:  # 전부 실패일 때만 판매 단계 실패로 센다(3연속이면 멈춤)
        raise RuntimeError("; ".join(errs))
    if errs:  # 일부만 막힘: 기록만 하고 판매 단계는 성공으로 둔다(다음 날 그 품목 다시 시도)
        game.log({"type": "evaluation", "subtype": "lesson", "role": "daily", "day": day,
                  "note": "일부 품목 판매 막힘(나머지는 판매): " + "; ".join(errs)[:400]})
    return done


def equip(day, eco, cash):
    inv = eco.get("inventory", {}) or {}
    done = []
    for b in eco.get("buildings", []):
        if b.get("type") != "hospital" or not b.get("hospital"):
            continue
        have = int(inv.get("medical_equipment", 0) or 0)
        if have:
            r = game.call("install_medical_equipment", {"hospitalId": b["id"], "qty": have}, role="daily")
            if failed(r):
                raise RuntimeError(f"장비 설치 실패: {str(r)[:200]}")
            done.append(f"설치 {have}대 → {b['id']}")
            inv["medical_equipment"] = 0
        h = b["hospital"]
        need = h.get("equipmentNeed", 0) - h.get("equipment", 0) - have
        if need > 0:
            m = (game.raw_call("get_market", {"item": "medical_equipment", "days": 2}).get("items") or [{}])[0]
            lp = m.get("spotBuy") or m.get("price")
            if not lp:
                continue
            fit = int(0.05 * cash // lp)  # 하루 장비 매수는 현금 5% 안쪽까지만
            if fit < need:
                game.log({"type": "authority", "role": "daily", "day": day,
                          "note": f"장비 {need}대 필요, 현금 5% 안쪽 {fit}대만 주문(나머지는 다음 날)"})
                need = fit
            if need <= 0:
                continue
            r = game.call("spot_trade", {"side": "buy", "item": "medical_equipment", "qty": need, "limitPrice": round(lp, 2)}, role="daily")
            if failed(r):
                raise RuntimeError(f"장비 매수 실패: {str(r)[:200]}")
            done.append(f"장비 주문 {need}대@{lp:,.0f}")
    return done


def subsidy(day):
    """보조금 즉시 신청(주인 관심사 12-17, @실행 12-18): 받을 자격(eligible)이 생긴 프로그램은 바로 신청. 돈은 안 나가고 행동력만 듦."""
    done = []
    progs = game.raw_call("list_subsidy_programs").get("programs") or []
    for p in progs:
        for e in p.get("eligible") or []:
            bid = e if isinstance(e, int) else (e.get("buildingId") or e.get("id")) if isinstance(e, dict) else None
            args = {"program": p["program"]}
            if bid:
                args["buildingId"] = bid
            r = game.call("apply_subsidy", args, role="daily")
            if "error" in r:
                raise RuntimeError(f"보조금 {args} 신청 실패: {str(r)[:200]}")
            done.append(f"보조금 신청 {p['program']} {bid or ''}")
    return done


RELEASE_WAIT_DAYS = 15  # 출시 가능해진 뒤 최대 대기(주인 @실행 12-18: 10→15)


def polish_ratio(v):
    """서버 다듬기 값은 퍼센트(예: 4)로, polishMax 는 비율(0.5)로 온다 → 1보다 크면 100으로 나눠 비율로 맞춘다(주인 @실행 12-18)."""
    v = v or 0
    return v / 100 if v > 1 else v


def release(day, ss):
    """SW 자동 출시(주인 @실행 12-18): 출시 가능해지면 다듬기 상한(polishMax)에 닿거나 10게임일이 지나면 참고가로 출시."""
    m = game.raw_call("get_software_market")
    pmax = (m.get("rules") or {}).get("polishMax", 0.5)
    ready = ss.setdefault("_swReadyDay", {})
    done = []
    for p in ((m.get("mine") or {}).get("projects") or []):
        if p.get("state") != "dev" or not p.get("canRelease"):
            continue
        key = str(p["id"])
        first = ready.setdefault(key, day)
        raw = p.get("polish") or 0
        polish = polish_ratio(raw)
        hist = ss.setdefault("_swPolish", {}).setdefault(key, [])
        if not hist or hist[-1][0] != day:
            hist.append([day, raw])  # 날마다 다듬기 값 기록(오르는 속도 확인용)
        game.log({"type": "observation", "role": "daily", "day": day,
                  "note": f"SW 다듬기 {p['name']}(id {p['id']}): {raw} → 비율 {polish:.3f}/{pmax}, 출시 가능 {day - first}일째"})
        if polish >= pmax * 0.98 or day - first >= RELEASE_WAIT_DAYS:
            r = game.call("release_project", {"projectId": p["id"]}, role="daily")  # 가격 비움 = 참고가
            if failed(r):
                raise RuntimeError(f"{p['name']} 출시 실패: {str(r)[:200]}")
            done.append(f"SW 출시 {p['name']}(다듬기 {raw}→{polish:.3f}/{pmax}, 대기 {day - first}일)")
            ready.pop(key, None)
    return done


def main():
    st = game.raw_call("get_status")
    day = st["gameDate"]["dayIndex"]; cash = st["company"]["cash"]
    game.set_cycle(f"d{day}-daily")
    try:
        ss = json.load(open(PATH))
    except Exception:
        ss = {}
    eco = game.raw_call("get_economy")
    used = []
    for name, fn, on in (("sell", lambda: sell(day, eco, ss), os.environ.get("DAILY_SELL", "1") != "0"),
                         ("equip", lambda: equip(day, eco, cash), os.environ.get("DAILY_EQUIP", "1") != "0"),
                         ("subsidy", lambda: subsidy(day), os.environ.get("DAILY_SUBSIDY", "1") != "0"),
                         ("release", lambda: release(day, ss), os.environ.get("DAILY_RELEASE", "1") != "0")):
        if not on or not health.enabled(name, day):
            continue
        try:
            used += fn(); health.ok(name)
        except Exception as e:
            stopped = health.fail(name, e, day)
            game.log({"type": "evaluation", "subtype": "lesson", "role": "daily", "day": day,
                      "note": f"{name} 실패: {str(e)[:200]}" + (" → 3연속, 3일 멈춤" if stopped else "")})
    tmp = PATH + ".tmp"; json.dump(ss, open(tmp, "w"), ensure_ascii=False); os.replace(tmp, PATH)
    game.log({"type": "decision", "role": "daily", "day": day, "used": used, "llmTokens": 0})
    print(day, used)


if __name__ == "__main__":
    main()
