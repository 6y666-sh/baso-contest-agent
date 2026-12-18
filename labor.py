#!/usr/bin/env python3
"""노동시장 경보(주인 @실행 12-18, LLM 0토큰). 직군별 실업률·미충원을 매일 보고 상태가 바뀌면 신호를 낸다.
- blocked(실업 2% 미만 & 미충원 50 초과, 관문 1번과 같은 기준) / tight(실업 2% 미만) / open.
- 막혔던 직군이 open 이 되면: "인력 열림" 신호 + 그 직군으로 일하는 업종 이름 → 신사업 부서가 바로 다시 돈다(loop.strategy_due).
- open 이던 직군이 blocked 가 되면: 그 직군 시설을 새로 짓는 계획은 관문에서 막힌다는 경보.
상태는 labor_state.json 에 남긴다."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

PATH = os.path.join(game.HERE, "labor_state.json")


def check(day, save=True):
    import strategy
    job_of, st = strategy.labor_view()
    try:
        prev = json.load(open(PATH))
    except Exception:
        prev = {}
    old = prev.get("jobs") or {}
    types_of = {}
    for t, j in job_of.items():
        types_of.setdefault(j, []).append(t)
    sig, changes = [], []
    for j, v in st.items():
        was = (old.get(j) or {}).get("status")
        now = v["status"]
        if was and was != now:
            changes.append({"job": j, "from": was, "to": now, "unemployment": v["unemployment"], "unfilled": v["unfilled"], "day": day})
            if now == "open":
                sig.append(f"인력 열림: {j} 실업 {v['unemployment']}%(이전 {was}) → 막혔던 업종 재검토 {sorted(types_of.get(j, []))}")
            elif now == "blocked":
                sig.append(f"인력 막힘: {j} 실업 {v['unemployment']}%, 미충원 {v['unfilled']} → {sorted(types_of.get(j, []))} 새 건설은 관문에서 막힘")
    for c in changes:
        game.log({"type": "observation", "subtype": "labor", "role": "auto", "day": day,
                  "note": f"직군 {c['job']} {c['from']}→{c['to']} (실업 {c['unemployment']}%, 미충원 {c['unfilled']})", "llmTokens": 0})
    if save:
        hist = (prev.get("changes") or []) + changes
        tmp = PATH + ".tmp"; json.dump({"day": day, "jobs": st, "changes": hist[-50:]}, open(tmp, "w"), ensure_ascii=False); os.replace(tmp, PATH)
    return sig, st


def brief():
    try:
        p = json.load(open(PATH))
    except Exception:
        return {}
    return {"open": sorted(j for j, v in (p.get("jobs") or {}).items() if v.get("status") == "open"),
            "blocked": sorted(j for j, v in (p.get("jobs") or {}).items() if v.get("status") == "blocked"),
            "recentChanges": (p.get("changes") or [])[-5:]}
