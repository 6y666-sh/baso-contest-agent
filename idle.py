#!/usr/bin/env python3
"""일 없는 인건비 정리(주인 @실행 12-18, LLM 0토큰). daily 가 매일 부르고, doctor 가 남은 게 있는지 점검한다.
1 스튜디오: 개발 중(dev) 프로젝트가 없으면 목표 인원 = 라이브 서비스 운영에 필요한 인원(MAU / usersPerDev, 올림), 최소 인원 아래로는 안 감.
  예) 호수 퍼즐 1호 출시(817일차) 뒤 개발자 20명이 그대로 남아 월 약 12.7만 달러가 나갔음 — 이걸 막는다.
2 다른 생산 시설(공장·농장·목장·과수원·벌목장·광산·유정): 만들 것(recipe)이 없어야 하는 시설에 recipe 가 없거나,
  30일 매출이 0인 날이 IDLE_DAYS 일 이어지면 목표 인원을 최소로.
3 비용 확인: 감원 때 월급 일부(서버 설명상 한 달 치 미만)를 따로 내므로, 60일 절감액(2개월 치) >= 수수료의 2배가 늘 성립 → 줄인다.
4 병원·의원·상가·창고·발전소는 건드리지 않음(인원이 곧 진료·처리량이거나 최소 인원 고정).
모든 조정은 사유와 함께 로그, 총괄은 상태 요약(idle)에서 본다."""
import os, sys, json, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

IDLE_DAYS = 7
PRODUCERS = ("factory", "farm", "ranch", "orchard", "lumber", "mine", "oilwell")
NEEDS_RECIPE = ("factory", "farm", "ranch", "orchard")


def scan(day, eco, ss=None, m=None, fin=None, count=True):
    """돌려줌: [{id, type, target, want, why, monthlySave}] (아직 안 줄인 것)."""
    m = m or game.raw_call("get_software_market")
    fin = fin or game.raw_call("get_facility_finance")
    rev = {f.get("buildingId"): f.get("periodRevenue") for f in (fin.get("facilities") or [])}
    upd = ((m.get("rules") or {}).get("live") or {}).get("usersPerDev") or 5000
    projs = (m.get("mine") or {}).get("projects") or []
    track = ss.setdefault("_idle", {}) if ss is not None else {}
    out = []
    for b in eco.get("buildings") or []:
        c = b.get("crew") or {}
        tgt, mn, wph = c.get("target"), c.get("min") or 0, c.get("wagePerHead") or 0
        if tgt is None:
            continue
        bid, t = b.get("id"), b.get("type")
        want, why = None, None
        if t == "studio":
            mine = [p for p in projs if p.get("studioId") == bid]
            if not any(p.get("state") == "dev" for p in mine):
                need = sum(math.ceil((p.get("mau") or 0) / upd) for p in mine if p.get("live"))
                want = max(mn, need)
                why = f"개발 중 프로젝트 없음(출시 {[p.get('name') for p in mine if p.get('state') == 'released']}), 라이브 운영 필요 {need}명"
        elif t in PRODUCERS:
            ramping = ((b.get("ramp") or {}).get("daysLeft") or 0) > 0  # 막 지었거나 바꾼 시설은 아직 판단 안 함
            idle_now = not ramping and ((t in NEEDS_RECIPE and not b.get("recipe")) or (rev.get(bid) == 0 and not (t in ("farm", "orchard") and b.get("recipe"))))  # 농장·과수원은 수확 철 전이면 매출 0이 정상
            k = str(bid)
            if count and ss is not None:
                if idle_now:
                    if (track.get(k) or {}).get("last") != day:
                        track[k] = {"days": (track.get(k) or {}).get("days", 0) + 1, "last": day}
                else:
                    track.pop(k, None)
            if idle_now and (track.get(k) or {}).get("days", 0 if ss is not None else IDLE_DAYS) >= IDLE_DAYS:
                want = mn
                why = f"{t} {'만들 것(recipe) 없음' if t in NEEDS_RECIPE and not b.get('recipe') else '30일 매출 0'} {IDLE_DAYS}일 넘게"
        if want is not None and tgt > want:
            out.append({"id": bid, "type": t, "target": tgt, "want": want, "why": why, "monthlySave": round((tgt - want) * wph)})
    return out


def apply(day, items, role="daily"):
    done = []
    for it in items:
        r = game.call("configure_building", {"buildingId": it["id"], "crewTarget": it["want"]}, role=role)
        ok = "error" not in str(r)[:300].lower()
        game.log({"type": "decision", "role": "idle", "tool": "configure_building", "day": day, "ok": ok,
                  "args": {"buildingId": it["id"], "crewTarget": it["want"]},
                  "why": f"일 없는 인건비: {it['type']} {it['id']} 목표 인원 {it['target']}→{it['want']} ({it['why']}), 월 약 {it['monthlySave']:,}달러 절약",
                  "result": str(r)[:200], "llmTokens": 0})
        if ok:
            done.append(f"감원 {it['type']} {it['id']} {it['target']}→{it['want']}(월 {it['monthlySave']:,} 절약)")
        else:
            raise RuntimeError(f"{it['id']} 목표 인원 조정 실패: {str(r)[:200]}")
    return done


def saved_state():
    try:
        return json.load(open(os.path.join(game.HERE, "sellstate.json")))
    except Exception:
        return {}


def run(day, eco, ss):
    return apply(day, scan(day, eco, ss))
