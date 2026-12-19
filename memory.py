#!/usr/bin/env python3
"""총괄의 과거 기록(주인 @실행 12-18, LLM 0토큰). 로그·장부에서 자동으로 만들어 상태 요약 history 에 넣는다.
1 최근 결정 일지: 지난 총괄 점검 5번의 요약·결정·결과(성공/실패 사유).
2 시설 카드: 우리 시설마다 한 줄 — 지은 날·이유(예측 장부·실험), 예상 대비 실제(채점), 퇴출 조건, 최근 행동(성공/실패).
3 미뤄 둔 일: 총괄이 결정 JSON followUps[{day, what, buildingId}] 로 남기면 followups.json 에 쌓고, 그날이 오면 신호로 다시 올린다.
4 후보 이력: 관문을 거친 투자 후보(통과/차단, 막힌 항목) — 같은 걸 또 시도하지 않게, 막힌 이유가 풀리면 다시 보게.
5 교훈·채점: 신사업 메모 교훈 + 채점기 교훈(중복 빼고 최근 10개).
6 search(word): 지난 로그를 단어로 찾는 조회(총괄 도구 search_history).
한도: 결정 5건, 시설당 1줄, 후보 15개, 교훈 10개, 전체 HISTORY_MAX_CHARS 자. 항목마다 '며칠 전'을 붙이고, 60일 지난 끝난 일은 뺀다."""
import os, sys, json, glob, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

FOLLOW = os.path.join(game.HERE, "followups.json")
KEEP_DAYS = 60
HISTORY_MAX_CHARS = 6000
N_DECISIONS, N_CAND, N_LESSON = 5, 15, 10


def _day(r):
    d = r.get("day") or r.get("gameDay")
    if d:
        return d
    m = re.match(r"d(\d+)", str(r.get("cycle") or ""))
    return int(m.group(1)) if m else None


def read_logs(files=4):
    out = []
    for p in sorted(glob.glob(os.path.join(game.LOG_DIR, "20*.jsonl")))[-files:]:
        try:
            for line in open(p, errors="replace"):
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
        except Exception:
            pass
    return out


def _ago(day, d):
    return f"{day - d}일 전" if d is not None else "날짜 모름"


def decisions(logs, day):
    out, did = [], {}
    for r in logs:
        if r.get("type") == "decision" and r.get("role") == "chief" and r.get("tool") and "ok" in r:
            did.setdefault(r.get("cycle"), []).append(r)
    for r in logs:
        if r.get("type") == "decision" and r.get("role") == "chief" and r.get("summary") is not None:
            d = _day(r)
            if d is not None and day - d > KEEP_DAYS:
                continue
            acts = [f"{x.get('tool')} {'성공' if x.get('ok') else '실패: ' + str(x.get('result'))[:70]}" for x in (r.get("executed") or did.get(r.get("cycle")) or [])][-6:]
            out.append({"day": d, "ago": _ago(day, d), "summary": str(r.get("summary")).split("결정 요약")[-1].strip(" :*\n")[:240], "acts": acts})
    return out[-N_DECISIONS:]


def facility_cards(logs, day, eco=None, fin=None):
    eco = eco or game.raw_call("get_economy")
    fin = fin or game.raw_call("get_facility_finance")
    pf = {f.get("buildingId"): f for f in fin.get("facilities") or []}
    try:
        preds = [json.loads(l) for l in open(os.path.join(game.HERE, "predictions.jsonl")) if l.strip()]
    except Exception:
        preds = []
    try:
        ex = json.load(open(os.path.join(game.HERE, "experiments.json")))
    except Exception:
        ex = []
    try:
        sc = json.load(open(os.path.join(game.HERE, "scores.json"))).get("invest") or {}
    except Exception:
        sc = {}
    acts = {}
    for r in logs:
        a = r.get("args") or {}
        bid = a.get("buildingId") or a.get("hospitalId") or (a.get("args") or {}).get("buildingId")
        if bid and r.get("type") == "decision" and r.get("tool"):
            d = _day(r)
            if d is None or day - d <= KEEP_DAYS:
                acts.setdefault(bid, []).append(f"{d}일 {r['tool']} {'성공' if r.get('ok') else '실패: ' + str(r.get('result'))[:60]}")
    cards = []
    for b in eco.get("buildings") or []:
        bid, t = b.get("id"), b.get("type")
        f = pf.get(bid) or {}
        x, y = f.get("x", b.get("x")), f.get("y", b.get("y"))
        parts = [f"{bid} {t}{'(' + str(b.get('recipe')) + ')' if b.get('recipe') else ''} ({x},{y})"]
        if f:
            parts.append(f"30일 순이익 {f.get('periodProfit', 0):,.0f}")
        p = next((p for p in reversed(preds) if (p.get("x"), p.get("y")) == (x, y)), None)
        if p:
            parts.append(f"{p['day']}일 지음({_ago(day, p['day'])}), 예상 월 {p.get('monthlyProfit') or 0:,.0f}")
        s = next((v for v in sc.values() if (v.get("x"), v.get("y")) == (x, y)), None)
        if s:
            parts.append(f"채점 {s.get('verdict')}")
        e = next((e for e in ex if bid in (e.get("buildingIds") or []) or (e.get("x"), e.get("y")) == (x, y)), None)
        if e:
            parts.append(f"실험({e.get('status')}) 판정일 {e.get('judgeDay')}, 성공 기준 {str(e.get('successMetric'))[:60]}")
        crew = b.get("crew") or {}
        if crew.get("target") is not None:
            parts.append(f"인원 {crew.get('actual')}/{crew.get('target')}")
        if acts.get(bid):
            parts.append("최근: " + "; ".join(acts[bid][-2:]))
        cards.append(" | ".join(parts))
    return cards


def candidates(logs, day):
    seen = {}
    for r in logs:
        if r.get("type") == "authority" and r.get("subject") and isinstance(r.get("gate"), dict) and not r.get("dry"):
            d = _day(r)
            if d is not None and day - d > KEEP_DAYS:
                continue
            bad = [f"{k}: {str(v.get('note'))[:70]}" for k, v in r["gate"].items() if isinstance(v, dict) and not v.get("pass")]
            seen[r["subject"][:120]] = {"day": d, "ago": _ago(day, d), "result": r.get("result"), "blockedBy": bad[:2]}
    return [{"subject": k, **v} for k, v in list(seen.items())[-N_CAND:]]


def lessons(logs, memo_lessons=None):
    out = list(memo_lessons or [])
    for r in logs:
        if r.get("subtype") == "lesson" and r.get("role") in ("scorer", "staffing", "chief") and r.get("note"):
            n = str(r["note"])
            if "실패" in n[:30] or "오류" in n[:30]:
                continue
            out.append(n[:200])
    dedup = []
    for x in out:
        if x not in dedup:
            dedup.append(x)
    return dedup[-N_LESSON:]


# ---- 미뤄 둔 일 ----
def _load_follow():
    try:
        return json.load(open(FOLLOW))
    except Exception:
        return []


def add_followups(items, day, dry=False):
    """총괄 결정 JSON 의 followUps 를 쌓는다."""
    fs = _load_follow()
    for it in items or []:
        try:
            due = int(it.get("day"))
        except Exception:
            continue
        what = str(it.get("what") or "")[:200]
        if not what:
            continue
        fs.append({"made": day, "day": due, "what": what, "buildingId": it.get("buildingId"), "status": "open"})
    if not dry:
        tmp = FOLLOW + ".tmp"; json.dump(fs[-60:], open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, FOLLOW)
    return len(items or [])


def followup_signals(day, dry=False):
    """기한이 된 미뤄 둔 일을 신호로(한 번), 60일 지난 끝난 일은 지움."""
    fs = _load_follow(); out = []
    due = [f for f in fs if f.get("status") == "open" and day >= f["day"]]
    acts = {}
    if any(f.get("buildingId") for f in due):  # 그 시설의 그사이 행동 결과를 붙임: 매각 등이 실제로 됐는지부터 보게(주인 @실행 12-18)
        for r in read_logs():
            a = r.get("args") or {}
            bid = a.get("buildingId") or (a.get("args") or {}).get("buildingId")
            if bid and r.get("type") == "decision" and r.get("tool"):
                acts.setdefault(bid, []).append(f"{_day(r)}일 {r['tool']} {'성공' if r.get('ok') else '실패: ' + str(r.get('result'))[:80]}")
    for f in due:
        b = f.get("buildingId")
        if True:
            hist = ""
            if b:
                xs = [x for x in acts.get(b, []) if (int(x.split("일")[0]) if x.split("일")[0].isdigit() else 0) >= f["made"]]
                hist = (" — 그사이 이 시설 행동: " + "; ".join(xs[-3:])) if xs else " — 그사이 이 시설에 성공한 행동 기록 없음(요청이 실제로 됐는지부터 확인)"
            out.append(f"미뤄 둔 일 도래: {f['what']} ({f['made']}일에 {f['day']}일로 미룸{', 시설 ' + str(b) if b else ''}){hist}")
            f["status"] = "signaled"; f["signaledDay"] = day
    fs = [f for f in fs if not (f.get("status") != "open" and day - (f.get("signaledDay") or f["day"]) > KEEP_DAYS)]
    if not dry:
        tmp = FOLLOW + ".tmp"; json.dump(fs, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, FOLLOW)
    return out


def build(day, memo_lessons=None, eco=None, fin=None):
    logs = read_logs()
    h = {"note": "과거 기록(자동, 항목마다 며칠 전). 오래된 실패는 그때 조건 때문일 수 있음 — 조건이 바뀌었으면 다시 볼 것. 더 필요하면 search_history",
         "decisions": decisions(logs, day), "facilities": facility_cards(logs, day, eco, fin),
         "openFollowUps": [f"{f['day']}일: {f['what']}" for f in _load_follow() if f.get("status") == "open"][-10:],
         "candidates": candidates(logs, day), "lessons": lessons(logs, memo_lessons)}
    # 길이 한도: 넘으면 후보 → 결정 요약 → 시설 최근 행동 순으로 줄인다
    for _ in range(12):
        if len(json.dumps(h, ensure_ascii=False)) <= HISTORY_MAX_CHARS:
            break
        if len(h["candidates"]) > 5:
            h["candidates"] = h["candidates"][-max(5, len(h["candidates"]) - 4):]
        elif len(h["decisions"]) > 2:
            h["decisions"] = h["decisions"][1:]
        elif len(h["lessons"]) > 5:
            h["lessons"] = h["lessons"][-5:]
        else:
            h["facilities"] = [c.split(" | 최근: ")[0] for c in h["facilities"]]
            for d in h["decisions"]:
                d["summary"] = d["summary"][:120]
    return h


def search(word, limit=20):
    """총괄 조회 도구: 지난 로그에서 단어(시설 id·품목·도구 이름)로 찾아 한 줄씩."""
    import logview
    limit = max(1, min(int(limit or 20), 30))
    out = []
    for p in sorted(glob.glob(os.path.join(game.LOG_DIR, "20*.jsonl"))):
        try:
            for line in open(p, errors="replace"):
                if word in line:
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if logview.kind(r) and logview.kind(r) != "비용":
                        out.append(logview.line(r))
        except Exception:
            pass
    return {"word": word, "found": len(out), "lines": out[-limit:]}
