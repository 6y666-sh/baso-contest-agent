#!/usr/bin/env python3
"""빈 시장 스캔(LLM 0토큰, 주인 @실행 12-18 신사업 부서): 블루오션 후보를 숫자로 모은다. 결정은 하지 않는다.
- 빈 업종: 플레이어(사람·AI) 회사들의 시설 종류별 회사 수·시설 수(get_world). NPC 언론사 등은 뺀다.
- 부족 품목: 기준가 대비 시세(ratio)가 높고 14일 추세가 내리지 않는 품목(NPC 수요 근거) + 만드는 시설·라인·소형 총비용 추정.
결과: scan.json (신사업 담당이 읽음). 사용: python3 market_scan.py"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

OUT = os.path.join(game.HERE, "scan.json")
SHORT_RATIO = 1.05
LINE_BUFFER = 1.2  # 실험 비용은 넉넉히(라인비 누락 사고 L-17): 라인 목록가 x 규모 배율 x 1.2


def build_types():
    w = game.raw_call("get_world")
    by = {}
    for c in w.get("companies", []):
        if str(c.get("createdBy", "")).startswith("npc") or c.get("bankrupt"):
            continue
        for t, n in (c.get("buildings") or {}).items():
            d = by.setdefault(t, {"companies": 0, "buildings": 0})
            d["companies"] += 1
            d["buildings"] += n
    return by


def main():
    rules = game.raw_call("get_rules")
    fac, bld = rules["facilities"], rules["buildings"]
    fs = rules["production"]["facilitySizes"]
    small = max(fs["small"]["cost"], 0.1)
    players = build_types()
    mk = game.raw_call("get_market", {}).get("items", [])
    recipes = game.raw_call("get_catalog").get("recipes", [])
    makers = {}
    for r in recipes:
        for part in str(r.get("out", "")).split("+"):
            item = part.split("×")[0].strip()
            makers.setdefault(item, []).append(r)

    def line_of(ftype, rkey):
        for k, v in (fac.get(ftype, {}).get("lines") or {}).items():
            if rkey in v.get("recipes", []) or rkey == k:
                return k, v.get("cost", 0)
        return None, 0

    short = []
    for it in mk:
        h = it.get("history") or []
        trend = (h[-1][1] - h[0][1]) / h[0][1] if len(h) > 1 and h[0][1] else 0
        if (it.get("ratio") or 0) < SHORT_RATIO or trend < 0:
            continue
        opts = []
        for r in makers.get(it["key"], [])[:3]:
            ft = r.get("facility")
            lk, lc = line_of(ft, r["key"])
            base = (bld.get(ft, {}).get("cost") or 0) * fs["small"]["cost"]
            opts.append({"recipe": r["key"], "facility": ft, "line": lk, "in": r.get("in"), "out": r.get("out"),
                         "smallCostEst": round(base + lc * small * LINE_BUFFER),
                         "playerCompanies": players.get(ft, {}).get("companies", 0)})
        short.append({"item": it["key"], "name": it.get("name"), "ratio": it.get("ratio"), "trend14d": round(trend, 3),
                      "price": it.get("price"), "makers": opts})
    short.sort(key=lambda x: -(x["ratio"] or 0))
    empty = sorted([{"type": t, **players.get(t, {"companies": 0, "buildings": 0})} for t in bld
                    if players.get(t, {}).get("companies", 0) <= 1], key=lambda x: x["companies"])
    out = {"day": game.raw_call("get_status")["gameDate"]["dayIndex"], "emptyIndustries": empty[:15],
           "shortItems": short[:12], "playerIndustries": players}
    tmp = OUT + ".tmp"
    json.dump(out, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    game.log({"type": "observation", "role": "scan", "emptyIndustries": [e["type"] for e in empty[:15]],
              "shortItems": [s["item"] for s in short[:12]], "llmTokens": 0})
    return out


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=1)[:3000])
