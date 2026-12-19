#!/usr/bin/env python3
"""SW 출시 품질 관문(주인 @실행 12-18). 자동 출시(daily)와 총괄의 release_project 가 같은 기준을 쓴다.
기준: 예측 품질 >= 경쟁작 중앙값이면 출시. 아니면 다듬기 끝(상한 또는 15일)에 예측 >= 경쟁작 하위 25%면 출시.
둘 다 아니면 '총괄 판단'(sw_hold.json)으로 올리고 세 안을 숫자로 붙인다: 지금 출시 예상 매출 / 취소로 아끼는 월급 / 숙련 올리기.
끝까지 다듬어도(qmax) 하위 25%에 못 닿으면 기다리지 않고 바로 총괄 판단으로 올린다.
서버 다듬기 값(polish)은 늘 퍼센트(1 = 1%), polishMax 는 비율(0.5) — 예전 코드는 1 이하를 비율로 읽어 1%를 100%로 계산했다."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

SW_HOLD = os.path.join(game.HERE, "sw_hold.json")
RELEASE_WAIT_DAYS = 15
_me = {}


def me():
    """우리 회사 이름(경쟁작에서 우리 작품을 빼려고). 게임에서 한 번만 읽는다."""
    if "n" not in _me:
        _me["n"] = (game.raw_call("get_status").get("company") or {}).get("name")
    return _me["n"]


def polish_ratio(v):
    return (v or 0) / 100.0


def quantile(vals, q):
    v = sorted(vals)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo = int(k); hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def predict_quality(rules, tech, skill, polish_pct):
    w = rules.get("quality") or {"tech": 0.5, "team": 0.3, "polish": 0.2}
    return w["tech"] * tech + w["team"] * skill + w["polish"] * polish_pct


def load_hold():
    try:
        return json.load(open(SW_HOLD))
    except Exception:
        return {}


def save_hold(h):
    tmp = SW_HOLD + ".tmp"; json.dump(h, open(tmp, "w"), ensure_ascii=False); os.replace(tmp, SW_HOLD)


def assess(p, m, tech, studio, waited):
    """한 프로젝트 판정. studio = get_economy 의 스튜디오 건물(crew 포함)."""
    rules = m.get("rules") or {}
    pmax = rules.get("polishMax", 0.5)
    skill = ((studio or {}).get("crew") or {}).get("skill") or 30
    raw = p.get("polish") or 0
    polish = polish_ratio(raw)
    comp = [g.get("quality") for g in (m.get("games") if p.get("kind") == "game" else m.get("apps")) or []
            if g.get("quality") is not None and g.get("company") != me()]
    p25, p50 = quantile(comp, 0.25), quantile(comp, 0.5)
    q = predict_quality(rules, tech, skill, polish * 100)
    qmax = predict_quality(rules, tech, skill, pmax * 100)
    capped = polish >= pmax * 0.98 or waited >= RELEASE_WAIT_DAYS
    a = {"q": round(q, 1), "qmax": round(qmax, 1), "p25": None if p25 is None else round(p25, 1), "p50": None if p50 is None else round(p50, 1),
         "polish": raw, "capped": capped, "skill": skill, "waited": waited}
    if p50 is None or q >= p50:
        a.update(ok=True, why=f"예측 품질 {q:.1f} >= 경쟁 중앙값 {p50}")
    elif capped and q >= (p25 or 0):
        a.update(ok=True, why=f"다듬기 끝({raw}%, {waited}일) 예측 품질 {q:.1f} >= 경쟁 하위25% {p25:.1f}")
    elif qmax < (p25 or 0):
        a.update(ok=False, chief=True, why=f"끝까지 다듬어도 예측 {qmax:.1f} < 경쟁 하위25% {p25:.1f}")
    elif capped:
        a.update(ok=False, chief=True, why=f"다듬기 끝, 예측 {q:.1f} < 경쟁 하위25% {p25:.1f}")
    else:
        a.update(ok=False, chief=False, why=f"다듬는 중({raw}%), 예측 {q:.1f} < 중앙값 {p50:.1f}, 상한까지 다듬으면 {qmax:.1f}")
    return a


def options(p, m, a, studio):
    """총괄 판단용 세 안(숫자). 예상 매출은 우리 출시작 실측(반감기 보정)을 품질 비례로 옮긴 추정."""
    rules = m.get("rules") or {}
    kind = p.get("kind") or "game"
    H = (((rules.get("market") or {}).get(kind)) or {}).get("halfLifeDays") or 90
    per_q = []
    for r in ((m.get("mine") or {}).get("projects") or []):
        if r.get("state") == "released" and r.get("kind") == kind and r.get("quality") and r.get("ageDays"):
            life = 1 - 0.5 ** (r["ageDays"] / H)
            if life > 0:
                per_q.append((r.get("revenue") or 0) * (1 - 0.5 ** (30 / H)) / life / r["quality"])
    rev30 = round(sum(per_q) / len(per_q) * a["q"]) if per_q else None
    crew = (studio or {}).get("crew") or {}
    monthly = crew.get("monthlyCost") or 0
    keep = (crew.get("min") or 0) * (crew.get("wagePerHead") or 0)
    w_team = (rules.get("quality") or {}).get("team", 0.3)
    need_skill = None if a.get("p25") is None else round(a["skill"] + max(0, a["p25"] - a["qmax"]) / w_team)
    return {
        "release": f"지금 출시: 예측 품질 {a['q']}, 30일 예상 매출 약 {rev30:,}달러(우리 출시작 실측을 품질 비례로 옮긴 추정)" if rev30 is not None
                   else f"지금 출시: 예측 품질 {a['q']}, 우리 출시작 실측이 없어 매출 추정 없음",
        "cancel": f"cancel_project: 개발비는 매몰, 개발 인원을 최소로 줄이면 월 인건비 {monthly:,.0f} → {keep:,.0f}(월 {monthly - keep:,.0f} 절약)",
        "skill": f"숙련 올리기: 지금 숙련 {a['skill']}, 숙련 +10당 품질 +{10 * w_team:.0f}. 하위25% 에 닿으려면 숙련 약 {need_skill}. "
                 f"교육비 1인 월 {crew.get('trainingRef', 0):,.0f}까지(configure_building trainingPerHead), 그동안 월 인건비 {monthly:,.0f}",
        "rev30": rev30, "monthlyCost": monthly, "savingMonthly": round(monthly - keep), "needSkill": need_skill}


def gate(project_id):
    """game.hard_rules 용: 총괄 release_project 도 같은 기준. 통과면 None, 아니면 막는 사유."""
    m = game.raw_call("get_software_market")
    p = next((x for x in ((m.get("mine") or {}).get("projects") or []) if x.get("id") == project_id), None)
    if not p or p.get("state") != "dev":
        return None  # 서버가 판단(없는 프로젝트·이미 출시)
    hold = load_hold()
    if str(project_id) in hold:
        return None  # 총괄 판단 단계: 세 안을 본 뒤의 출시는 허용
    day = game.raw_call("get_status")["gameDate"]["dayIndex"]
    eco = game.raw_call("get_economy")
    studio = next((b for b in eco.get("buildings") or [] if b.get("id") == p.get("studioId")), None)
    tech = (game.raw_call("get_tech") or {}).get("npcBaseline") or 30
    try:
        ready = (json.load(open(os.path.join(game.HERE, "sellstate.json"))).get("_swReadyDay") or {}).get(str(project_id), day)
    except Exception:
        ready = day
    a = assess(p, m, tech, studio, day - ready)
    if a["ok"]:
        return None
    if a.get("chief"):  # 판단 단계로 올리고 이번 출시는 막음 → 다음 점검에 세 안을 보고 다시 결정
        o = options(p, m, a, studio)
        hold[str(project_id)] = {"since": day, "name": p["name"], **a, **{"opt_" + k: o[k] for k in ("release", "cancel", "skill")}}
        save_hold(hold)
        return f"출시 품질 관문: {a['why']} → 총괄 판단으로 올림(세 안은 다음 상태 요약 sw 판단 항목). 세 안을 보고 다시 release_project 또는 cancel_project"
    return f"출시 품질 관문: {a['why']} → 아직 출시 안 함(자동 단계가 기준 되면 출시)"


def start_gate(a):
    """game.hard_rules 용: start_project 전에 그 스튜디오 숙련으로 끝까지 다듬은 예상 품질(qmax)이 경쟁작 하위 25% 이상인지.
    못 미치면 막고 숫자(qmax, 하위25%·중앙값, 필요한 숙련)를 돌려준다. 업무용(enterprise)은 경쟁 품질 목록이 없어 통과."""
    kind = a.get("kind") or "game"
    if kind == "enterprise":
        return None
    m = game.raw_call("get_software_market")
    rules = m.get("rules") or {}
    pmax = rules.get("polishMax", 0.5)
    eco = game.raw_call("get_economy")
    studio = next((b for b in eco.get("buildings") or [] if b.get("id") == a.get("studioId")), None)
    if not studio:
        return None  # 서버가 판단(없는 스튜디오)
    skill = ((studio.get("crew") or {}).get("skill")) or 30
    tech = (game.raw_call("get_tech") or {}).get("npcBaseline") or 30
    comp = [g.get("quality") for g in (m.get("games") if kind == "game" else m.get("apps")) or []
            if g.get("quality") is not None and g.get("company") != me()]
    p25, p50 = quantile(comp, 0.25), quantile(comp, 0.5)
    qmax = predict_quality(rules, tech, skill, pmax * 100)
    if p25 is None or qmax >= p25:
        return None
    w = (rules.get("quality") or {}).get("team", 0.3)
    need = round(skill + (p25 - qmax) / w)
    return (f"새 {kind} 시작 품질 관문: 스튜디오 {a.get('studioId')} 숙련 {skill}, 기술 {tech}로 끝까지 다듬어도 예상 {qmax:.1f} < 경쟁 하위25% {p25:.1f}"
            f"(중앙값 {p50:.1f}). 숙련 약 {need} 까지 올린 뒤(configure_building trainingPerHead) 시작하거나 다른 사업으로")
