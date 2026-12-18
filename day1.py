#!/usr/bin/env python3
"""첫날 시장 스캔(LLM 0토큰, 정보만 모음 — 무엇을 할지는 총괄이 판단): 빈 매장지를 품질×시세로 줄 세우고, 의료 공급 0 진료과와 인력 상황을 뽑아
state.json 의 day1 에 넣는다. 총괄은 첫 점검에서 이 목록부터 invest_with_gate 로 잡는다.
사용: python3 day1.py"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state


def block_of(x, y):  # 블록 이름: 글자 = y//10 (A=0), 숫자 = x//10 + 1  (예: (80,50) → F9)
    return f"{chr(65 + y // 10)}{x // 10 + 1}"


def main():
    mo = game.raw_call("get_map_overview")
    cols = mo["depositCols"]
    deps = [dict(zip(cols, d)) for d in mo["deposits"]]
    mk = {i["key"]: i for i in game.raw_call("get_market", {}).get("items", [])}
    blocks = {}
    cands = []
    for d in sorted(deps, key=lambda d: -d["quality"]):
        b = block_of(d["x"], d["y"])
        if b not in blocks:
            blocks[b] = game.raw_call("get_block", {"block": b})
        owner = None
        for c in blocks[b].get("cells", []):
            if c[0] == d["x"] and c[1] == d["y"]:
                owner = next((t.split(":")[1] for t in c[6].split() if t.startswith("owner:")), None) if len(c) > 6 else None
        m = mk.get(d["resource"], {})
        ratio = m.get("ratio")
        h = m.get("history") or []
        trend = (h[-1][1] - h[0][1]) / h[0][1] if len(h) > 1 and h[0][1] else None
        # 품질이 높을수록 판매 단가가 높다(시장 원리). 시세 0.9배 미만은 뒤로.
        score = d["quality"] / 100 * (m.get("spotSell") or 0) * (1 if (ratio or 0) >= 0.9 else 0.3)
        cands.append({**d, "block": block_of(d["x"], d["y"]), "owner": owner, "priceRatio": ratio,
                      "trend14d": round(trend, 3) if trend is not None else None,
                      "spotSell": m.get("spotSell"), "score": round(score, 3)})
    free = [c for c in cands if not c["owner"]]
    free.sort(key=lambda c: -c["score"])
    lab = game.raw_call("get_labor_market").get("jobs", {})
    # 첫날 속도(12-18 @실행): 관문에서 어차피 막힐 자리는 총괄에게 넘기지 않는다(품질<50, 인력 막힘, 시세<0.9배).
    # 회사 69 리허설: 1위 후보가 품질 18 구리였고, 광업 인력(실업 1%, 미충원 1452)에 모두 막혔음.
    def job_of(d):
        return "mining" if d["kind"] in ("광산", "유정") else "primary"
    def pre_block(d):
        j = lab.get(job_of(d)) or {}
        why = []
        if d["quality"] < 50:
            why.append(f"품질 {d['quality']}<50")
        if j and j.get("unemployment", 9) < 2 and j.get("unfilled", 0) > 50:
            why.append(f"{job_of(d)} 인력 막힘(실업 {j['unemployment']}%, 미충원 {j['unfilled']})")
        if (d["priceRatio"] or 0) < 0.9:
            why.append(f"시세 {d['priceRatio']}배<0.9")
        return why
    for c in free:
        c["job"] = job_of(c)
        c["preBlock"] = pre_block(c)
    ready = [c for c in free if not c["preBlock"]]
    blocked = [{"resource": c["resource"], "x": c["x"], "y": c["y"], "why": c["preBlock"]} for c in free if c["preBlock"]][:5]

    med = game.raw_call("get_medical_market")
    gaps = sorted([{"specialty": s["specialty"], "demand": s["demand"], "playerClinics": s["playerClinics"],
                    "unserved": s["demand"] - s["playerClinics"]} for s in med.get("specialties", [])],
                  key=lambda s: -s["unserved"])
    tight = {k: {"unemployment": v["unemployment"], "unfilled": v["unfilled"], "wage": v["wage"]}
             for k, v in lab.items() if v["unemployment"] < 4 or v["unfilled"] > 0}

    s = state.load() or state.build()
    owned_by = {}
    for c in cands:
        if c["owner"]:
            owned_by[c["resource"]] = owned_by.get(c["resource"], 0) + 1
    s["day1"] = {"deposits": ready[:10], "depositsBlocked": blocked, "ownedByResource": owned_by, "medicalGaps": gaps[:8], "tightLabor": tight,
                 "cancerFee": med.get("cancer", {}).get("fee"), "erGapBlocks": len(med.get("hospital", {}).get("erGapBlocks", []))}
    state.save(s)
    game.set_cycle(f"d{s['day']}-day1")
    game.log({"type": "observation", "role": "day1", "topDeposits": ready[:5], "blocked": blocked, "medicalGaps": gaps[:5], "llmTokens": 0})
    print(json.dumps(s["day1"], ensure_ascii=False, indent=1)[:4000])


if __name__ == "__main__":
    main()
