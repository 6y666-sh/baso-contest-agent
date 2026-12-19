#!/usr/bin/env python3
"""로그 채점기(주인 @실행 12-18, LLM 0토큰): 결정 때 적은 예측을 30게임일 뒤 실제와 비교해 점수를 매긴다.
1 투자: invest_with_gate 가 통과·실행되면 predictions.jsonl 에 {day, tool, x, y, type, monthlyProfit, cost} 를 남긴다(game.py).
  30게임일이 지나면 get_facility_finance 의 그 자리 시설 30일 순이익과 비교 → 오차율, 판정(맞음 ±30% / 낙관 / 비관).
2 현금 예측: cashflow.json 의 30일 전 cash30 과 오늘 실제 현금 비교(그사이 투자·상환은 로그 금액으로 보정).
결과 scores.json, 새 채점은 evaluation/score 로그. 낙관 오차가 2번 넘게 같은 업종에서 나오면 교훈 후보(lesson) 로그와 총괄 신호."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

PRED = os.path.join(game.HERE, "predictions.jsonl")
PATH = os.path.join(game.HERE, "scores.json")
WAIT = 30
TOL = 0.3


def record(req, day):
    """game.invest_with_gate 가 실행 성공 뒤 부른다."""
    a = req.get("args") or {}
    mp = req.get("monthlyProfit")
    if mp is None and req.get("annualProfit"):
        mp = req["annualProfit"] / 12
    rec = {"day": day, "tool": req.get("tool"), "x": a.get("x"), "y": a.get("y"), "type": a.get("type") or req.get("tool"),
           "size": a.get("size"), "monthlyProfit": mp, "cost": req.get("cost"), "experiment": bool(req.get("experiment"))}
    with open(PRED, "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _load():
    try:
        return json.load(open(PATH))
    except Exception:
        return {"invest": {}, "cash": {}, "lessonSent": []}


def run(day, fin=None, cash=None, save=True):
    sc = _load(); new = []
    try:
        preds = [json.loads(l) for l in open(PRED) if l.strip()]
    except Exception:
        preds = []
    if any(day - p["day"] >= WAIT for p in preds):
        fin = fin or game.raw_call("get_facility_finance")
        at = {(f.get("x"), f.get("y"), f.get("type")): f for f in fin.get("facilities") or []}
        for p in preds:
            key = f"{p['day']}:{p['x']},{p['y']}:{p['type']}"
            if key in sc["invest"] or day - p["day"] < WAIT or p.get("monthlyProfit") in (None, 0) or p.get("x") is None:
                continue
            f = at.get((p["x"], p["y"], p["type"]))
            if not f:
                sc["invest"][key] = {**p, "actual": None, "verdict": "시설 없음(매각·소멸)"}
            else:
                act = f.get("periodProfit") or 0
                err = (act - p["monthlyProfit"]) / abs(p["monthlyProfit"])
                v = "맞음" if abs(err) <= TOL else ("낙관(실제가 낮음)" if err < 0 else "비관(실제가 높음)")
                sc["invest"][key] = {**p, "actual": round(act), "error": round(err, 2), "verdict": v, "scoredDay": day}
            new.append(("invest", key, sc["invest"][key]))
    try:
        cf = json.load(open(os.path.join(game.HERE, "cashflow.json")))
    except Exception:
        cf = {}
    old = cf.get(str(day - WAIT))
    if old and old.get("cash30") is not None and str(day - WAIT) not in sc["cash"]:
        cash = cash if cash is not None else game.raw_call("get_status")["company"]["cash"]
        spent = sum((p.get("cost") or 0) for p in preds if day - WAIT < p["day"] <= day)
        adj = cash + spent  # 예측은 투자를 빼지 않으므로 그사이 투자액을 되더함
        err = (adj - old["cash30"]) / max(1, abs(old["cash30"]))
        sc["cash"][str(day - WAIT)] = {"forecast": old["cash30"], "actual": round(cash), "investAdded": round(spent),
                                       "error": round(err, 2), "verdict": "맞음" if abs(err) <= 0.15 else ("낙관" if err < 0 else "비관")}
        new.append(("cash", str(day - WAIT), sc["cash"][str(day - WAIT)]))
    sig = []
    for kind, key, r in new:
        game.log({"type": "evaluation", "subtype": "score", "role": "scorer", "day": day, "kind": kind, "key": key, "score": r, "llmTokens": 0})
    by = {}
    for k, r in sc["invest"].items():
        if str(r.get("verdict", "")).startswith("낙관"):
            by.setdefault(r["type"], []).append(k)
    for t, ks in by.items():
        if len(ks) >= 2 and t not in sc["lessonSent"]:
            msg = f"채점: {t} 투자 예측이 {len(ks)}번 낙관(실제 순이익이 예측보다 30% 넘게 낮음) → 이 업종 monthlyProfit 추정을 낮춰 잡을 것"
            game.log({"type": "evaluation", "subtype": "lesson", "role": "scorer", "day": day, "note": msg, "keys": ks, "llmTokens": 0})
            sc["lessonSent"].append(t); sig.append(msg)
    if save:
        tmp = PATH + ".tmp"; json.dump(sc, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, PATH)
    return [f"채점 {k} {key}: {r.get('verdict')}" for k, key, r in new], sig


def brief():
    sc = _load()
    inv = list(sc["invest"].values())
    ok = sum(1 for r in inv if r.get("verdict") == "맞음")
    return {"investScored": len(inv), "investRight": ok, "recent": inv[-3:], "cashRecent": list(sc["cash"].values())[-2:]}
