#!/usr/bin/env python3
"""광고 관문과 효과 측정(주인 @실행 12-18: 광고가 필요한 물품은 광고한다).
서버 규칙(get_media_market adKinds, start_ad_campaign 설명):
- 광고는 노출된 블록의 인지도를 올리고, 인지도는 우리 상점 방문을 늘린다(방문 배수 상한 1.3, 선호 상한 0.6).
- branch(시설 반경 방문, 반감기 60일·인터넷 30일), line(품목군 손님 선호·수출, 180일), product(품목 세대 신제품 화제, 21일),
  corporate(기업 이미지, 365일, 효과가 넓고 얇아 우리 매출로 측정이 안 됨).
- 현물 시장(NPC spot)에 파는 원자재는 방문이 없어 광고로 값이 안 오른다.
규칙:
1 대상: 우리 시설 하나의 매출을 올리려는 광고만(facilityId 필수). corporate·auto(수수료 미확인)는 막음.
  원자재 시설(광산·유정·농장·목장·과수원·벌목)은 막음, 공장은 line 만. branch 의 subject 는 그 시설 id.
2 한도: 처음 광고는 실험 등급과 같은 한도(1건 = 현금 5%와 소형 최저 건물비 중 큰 값, 30일 이하),
  진행 중 광고 남은 예산 + 진행 중 실험 합계가 현금 15% 이내. 같은 시설 이전 광고가 성공이면 60일까지.
3 회수: 기대 추가 매출총이익 = 30일 평균 하루 매출 x 기대 증가율(최대 0.3) x 매출총이익률(최대 0.8) x 일수 >= 광고비 x 1.5.
4 측정: 시작 전 14일 평균 하루 매출을 기준으로 ads.json 에 기록. 14일째(중간)와 끝날 때 daily.py 가
  (기간 평균 매출 - 기준) x 이익률 x 경과일 / 쓴 광고비 를 계산해, 중간 0.5 미만이면 stop_ad_campaign, 끝나면 성공(1 이상)/실패로 로그."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

AD_FILE = os.path.join(game.HERE, "ads.json")
RAW_TYPES = {"mine", "oilwell", "farm", "ranch", "orchard", "lumber"}
MED_TYPES = {"clinic", "beauty_clinic", "plastic_surgery", "hospital", "cancer_center"}
UPLIFT_MAX = 0.3      # 서버 방문 배수 상한 1.3
MARGIN_MAX = 0.8
PAYBACK_MIN = 1.5     # 기대 추가 이익 >= 광고비 x 1.5
FIRST_DAYS_MAX, NEXT_DAYS_MAX = 30, 60
REVIEW_AFTER = 14
MID_STOP = 0.5        # 중간 회수율 0.5 미만이면 멈춤
BASE_DAYS = 14


def load():
    try:
        return json.load(open(AD_FILE))
    except Exception:
        return []


def save(ads):
    tmp = AD_FILE + ".tmp"; json.dump(ads, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, AD_FILE)


def points(x, y):
    return game.raw_call("get_facility_finance", {"x": x, "y": y, "period": "30d"}).get("points") or []


def check(req):
    """req = {campaign:{kind,subject,target,days,dailyBudget,area?}, facilityId, grossMargin, expectedUplift, bottleneck, why}
    돌려줌: (통과 여부, 줄 목록, 기록용 정보)"""
    import gate
    c = req.get("campaign") or {}
    kind, target = c.get("kind"), str(c.get("target") or "")
    days, budget = int(c.get("days") or 0), float(c.get("dailyBudget") or 0)
    spend = days * budget
    res = {}
    fid = req.get("facilityId")
    fac = next((f for f in game.raw_call("get_facility_finance", {}).get("facilities") or [] if f.get("buildingId") == fid), None)
    # 1 대상
    why = []
    if kind == "corporate":
        why.append("기업 이미지 광고는 우리 매출로 효과를 잴 수 없음")
    if target == "auto" or not target:
        why.append("target auto(수수료 미확인)·빈 값 금지: b:<매체 id> 나 default:<newspaper|radio|tv|internet>")
    if not fac:
        why.append(f"facilityId {fid} 는 우리 시설이 아님(광고로 올릴 매출의 시설 id 필수)")
    else:
        t = fac.get("type")
        if t in RAW_TYPES:
            why.append(f"{t} 는 현물 시장 원자재라 광고로 값·판매가 안 늘어남")
        if t == "factory" and kind != "line":
            why.append("공장은 line(품목군 선호·수출) 광고만")
        if t in MED_TYPES and kind != "branch":
            why.append("의료 시설은 branch(지점 인지도) 광고만")
        if kind == "product" and t not in ("studio", "shop", "mall", "retail", "factory"):
            why.append(f"product 광고는 우리가 파는 품목이 있는 시설만({t} 불가)")
    if kind == "branch" and c.get("subject") not in (fid, str(fid)):
        why.append("branch 광고 subject 는 그 시설 id")
    if not req.get("bottleneck"):
        why.append("bottleneck(매출을 막는 게 방문·선호라는 근거) 빠짐 — 정원·재고가 꽉 찬 시설은 광고해도 안 늘어남")
    res["target"] = (not why, "; ".join(why) or f"{kind} 광고, 시설 {fid}({fac.get('type') if fac else '?'}), {target}")
    # 2 한도
    why = []
    ads = load()
    prev_ok = any(a.get("facilityId") == fid and a.get("verdict") == "success" for a in ads)
    dmax = NEXT_DAYS_MAX if prev_ok else FIRST_DAYS_MAX
    if not (1 <= days <= dmax):
        why.append(f"기간 {days}일 > {dmax}일({'이전 성공 있음' if prev_ok else '처음 광고'})")
    if gate.days_left() < days + 5:
        why.append(f"남은 {gate.days_left()}일 < 기간 {days}+5일")
    st = game.raw_call("get_status")
    cash = st["company"]["cash"] - game.reserved_cash()
    each = max(gate.EXP_CASH_EACH * cash, gate.smallest_small_build(game.raw_call("get_rules")))
    if spend > each:
        why.append(f"광고비 {spend:,.0f} > 1건 한도 {each:,.0f}(현금 5%와 소형 최저 건물비 중 큰 값)")
    day = st["gameDate"]["dayIndex"]
    act_ads = sum(a["dailyBudget"] * max(0, a["endDay"] - day) for a in ads if a.get("status") == "active")
    act_exp = sum(e.get("total", 0) for e in gate.load_experiments() if e.get("status") == "active")
    if act_ads + act_exp + spend > gate.EXP_CASH_ALL * cash:
        why.append(f"진행 중 광고 {act_ads:,.0f} + 실험 {act_exp:,.0f} + 이번 {spend:,.0f} > 현금 15% {gate.EXP_CASH_ALL * cash:,.0f}")
    res["budget"] = (not why, "; ".join(why) or f"광고비 {spend:,.0f}(하루 {budget:,.0f} x {days}일), 한도 {each:,.0f}")
    # 3 회수
    base30 = (fac.get("periodRevenue") or 0) / 30 if fac else 0
    up = min(float(req.get("expectedUplift") or 0), UPLIFT_MAX)
    mg = min(float(req.get("grossMargin") or 0), MARGIN_MAX)
    gain = base30 * up * mg * days
    ok = base30 > 0 and spend > 0 and gain >= PAYBACK_MIN * spend
    res["payback"] = (ok, f"하루 매출 {base30:,.0f} x 증가 {up:.0%} x 이익률 {mg:.0%} x {days}일 = 기대 추가 이익 {gain:,.0f} "
                          f"(기준 광고비 x{PAYBACK_MIN} = {PAYBACK_MIN * spend:,.0f})")
    passed = all(v[0] for v in res.values())
    lines = [f'[{"통과" if v[0] else "불통과"}] {k}: {v[1]}' for k, v in res.items()]
    info = {"facilityId": fid, "x": fac.get("x") if fac else None, "y": fac.get("y") if fac else None,
            "type": fac.get("type") if fac else None, "day": day, "spend": spend, "expectedGain": round(gain)}
    return passed, lines, info


def ad_with_gate(req, dry=False):
    try:
        passed, lines, info = check(req)
    except Exception as e:
        game.log({"type": "authority", "role": "chief", "rule": "광고 관문", "result": f"관문 오류로 차단: {str(e)[:300]}", "dry": dry})
        return {"passed": False, "error": f"광고 관문 오류로 차단: {str(e)[:300]}"}
    game.log({"type": "authority", "role": "chief", "rule": "광고 관문(ads.py)", "subject": req.get("campaign"),
              "gate": lines, "result": "통과" if passed else "차단", "dry": dry})
    out = {"passed": passed, "gate": "\n".join(lines)}
    if not passed or dry:
        return out
    c = dict(req["campaign"])
    # 기준 매출: 시작 전 14일 평균(기록용)
    pts = points(info["x"], info["y"])
    base = [p["revenue"] for p in pts if p.get("day", 0) < info["day"]][-BASE_DAYS:]
    r = game.raw_call("start_ad_campaign", c)
    out["result"] = str(r)[:400]
    if isinstance(r, dict) and "error" not in r:
        cid = r.get("campaignId") or (r.get("campaign") or {}).get("id") or r.get("id")
        if not cid:
            mine = game.raw_call("get_media_market").get("myCampaigns") or []
            cid = (mine[-1] or {}).get("id") if mine else None
        ads = load()
        ads.append({**info, "campaignId": cid, "kind": c.get("kind"), "subject": c.get("subject"), "target": c.get("target"),
                    "dailyBudget": c.get("dailyBudget"), "startDay": info["day"], "endDay": info["day"] + int(c.get("days")),
                    "reviewDay": info["day"] + min(REVIEW_AFTER, int(c.get("days"))), "baseline": round(sum(base) / len(base)) if base else 0,
                    "grossMargin": min(float(req.get("grossMargin") or 0), MARGIN_MAX), "why": str(req.get("why"))[:200],
                    "status": "active"})
        save(ads)
        game.log({"type": "decision", "role": "chief", "tool": "start_ad_campaign", "args": c, "ok": True,
                  "result": str(r)[:300], "baseline": ads[-1]["baseline"], "llmTokens": 0})
    return out


def review(day):
    """daily.py 가 매일 부름: 중간(14일)·끝에 회수율 계산, 중간 0.5 미만이면 멈춤. 돌려줌: 한 일 목록."""
    ads, used, changed = load(), [], False
    for a in ads:
        if a.get("status") != "active":
            continue
        mid = day >= a["reviewDay"] and not a.get("midChecked")
        end = day >= a["endDay"]
        if not (mid or end):
            continue
        pts = [p for p in points(a["x"], a["y"]) if a["startDay"] < p.get("day", 0) <= min(day, a["endDay"])]
        n = len(pts)
        avg = sum(p["revenue"] for p in pts) / n if n else 0
        spent = a["dailyBudget"] * n
        incr = (avg - a["baseline"]) * a["grossMargin"] * n
        ratio = incr / spent if spent else 0
        note = (f"광고 {a.get('campaignId')} 시설 {a['facilityId']}: 기준 하루 매출 {a['baseline']:,.0f} → 광고 중 {avg:,.0f}, "
                f"추가 이익 {incr:,.0f} / 광고비 {spent:,.0f} = 회수율 {ratio:.2f}")
        if end:
            a["status"], a["verdict"] = "done", ("success" if ratio >= 1 else "fail")
            game.log({"type": "evaluation", "subtype": "ad", "role": "daily", "day": day, "note": note + f" → {a['verdict']}", "llmTokens": 0})
            if a["verdict"] == "fail":
                game.log({"type": "evaluation", "subtype": "lesson", "role": "daily", "day": day,
                          "note": f"광고 실패({a.get('kind')}, {a.get('type')}): 회수율 {ratio:.2f}. 같은 시설·같은 종류 광고 반복 금지"})
            used.append(f"ad_end {a.get('campaignId')} {a['verdict']}")
        else:
            a["midChecked"] = True
            if ratio < MID_STOP and a.get("campaignId"):
                r = game.raw_call("stop_ad_campaign", {"campaignId": a["campaignId"]})
                a["status"], a["verdict"] = "stopped", "fail"
                game.log({"type": "decision", "role": "daily", "day": day, "tool": "stop_ad_campaign", "ok": "error" not in r,
                          "why": note + f" < {MID_STOP} → 멈춤", "result": str(r)[:200], "llmTokens": 0})
                used.append(f"ad_stop {a['campaignId']}")
            else:
                game.log({"type": "observation", "role": "daily", "day": day, "note": note + " (중간, 계속)", "llmTokens": 0})
        changed = True
    if changed:
        save(ads)
    return used


def active_brief(day):
    """state.py 요약용: 진행 중 광고."""
    return [{"campaignId": a.get("campaignId"), "facilityId": a["facilityId"], "kind": a.get("kind"), "dailyBudget": a["dailyBudget"],
             "daysLeft": a["endDay"] - day, "baseline": a["baseline"]} for a in load() if a.get("status") == "active"]
