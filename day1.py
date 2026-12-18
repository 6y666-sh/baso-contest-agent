#!/usr/bin/env python3
"""첫날 선점 스캔(LLM 0토큰, 1~2분): 빈 매장지를 품질×시세로 줄 세우고, 의료 공급 0 진료과와 인력 상황을 뽑아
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
        # 품질이 판매가를 정한다(연습 시즌 회사 40: q84 원유가 시장가 2.5배). 시세 0.9배 미만은 뒤로.
        score = d["quality"] / 100 * (m.get("spotSell") or 0) * (1 if (ratio or 0) >= 0.9 else 0.3)
        cands.append({**d, "block": block_of(d["x"], d["y"]), "owner": owner, "priceRatio": ratio,
                      "trend14d": round(trend, 3) if trend is not None else None,
                      "spotSell": m.get("spotSell"), "score": round(score, 3)})
    free = [c for c in cands if not c["owner"]]
    free.sort(key=lambda c: -c["score"])

    med = game.raw_call("get_medical_market")
    gaps = sorted([{"specialty": s["specialty"], "demand": s["demand"], "playerClinics": s["playerClinics"],
                    "unserved": s["demand"] - s["playerClinics"]} for s in med.get("specialties", [])],
                  key=lambda s: -s["unserved"])
    lab = game.raw_call("get_labor_market").get("jobs", {})
    tight = {k: {"unemployment": v["unemployment"], "unfilled": v["unfilled"], "wage": v["wage"]}
             for k, v in lab.items() if v["unemployment"] < 4 or v["unfilled"] > 0}

    s = state.load() or state.build()
    s["day1"] = {"deposits": free[:10], "medicalGaps": gaps[:8], "tightLabor": tight,
                 "cancerFee": med.get("cancer", {}).get("fee"), "erGapBlocks": len(med.get("hospital", {}).get("erGapBlocks", []))}
    state.save(s)
    game.set_cycle(f"d{s['day']}-day1")
    game.log({"type": "observation", "role": "day1", "topDeposits": free[:5], "medicalGaps": gaps[:5], "llmTokens": 0})
    print(json.dumps(s["day1"], ensure_ascii=False, indent=1)[:4000])


if __name__ == "__main__":
    main()
