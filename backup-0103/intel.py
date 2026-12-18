#!/usr/bin/env python3
"""경쟁사 장부: survey_facility 결과를 날짜별로 쌓고(intel/competitors.jsonl), 시설별 최신 값과 변화(intel/competitors_latest.json)를 유지.
누가 조사했든(투자 담당, 행동력 소진 단계) 모두 여기로 들어온다."""
import json, os, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "intel")
LEDGER = os.path.join(DIR, "competitors.jsonl")
LATEST = os.path.join(DIR, "competitors_latest.json")
KEYS = ("x", "y", "type", "size", "company", "companyId", "revenue", "profit", "daysWithData", "crew",
        "recipe", "soldPerDay", "outputPerDay")


def _load():
    try:
        return json.load(open(LATEST))
    except Exception:
        return {}


def record(r, day=None, by=None):
    """survey_facility 응답 하나를 장부에 기록. 응답에 revenue 가 없으면(실패) 무시."""
    if not isinstance(r, dict) or "revenue" not in r:
        return None
    os.makedirs(DIR, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)
    row = {k: r.get(k) for k in KEYS}
    row.update({"t": now.strftime("%Y-%m-%d %H:%M KST"), "gameDay": day, "by": by})
    with open(LEDGER, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    lat = _load()
    key = f"{row['x']},{row['y']}"
    prev = lat.get(key)
    row["change"] = None
    if prev:
        row["change"] = {"profit": (row.get("profit") or 0) - (prev.get("profit") or 0),
                         "sizeChanged": prev.get("size") != row.get("size"),
                         "typeChanged": prev.get("type") != row.get("type"),
                         "sinceDay": prev.get("gameDay")}
    lat[key] = row
    tmp = LATEST + ".tmp"
    json.dump(lat, open(tmp, "w"), ensure_ascii=False)
    os.replace(tmp, LATEST)
    return row


def surveyed_days():
    """시설 위치 → 마지막 조사 게임일 (조사 순서 정하기용)."""
    return {k: v.get("gameDay") or 0 for k, v in _load().items()}


def summary(n=8):
    """상태 요약에 넣을 것: 순이익 상위 n개, 최근 크게 변한 곳 n개, 업종별 집계."""
    lat = list(_load().values())
    top = sorted(lat, key=lambda r: -(r.get("profit") or 0))[:n]
    moved = sorted([r for r in lat if r.get("change")], key=lambda r: -abs(r["change"]["profit"]))[:n]
    by_type = {}
    for r in lat:
        t = by_type.setdefault(r.get("type"), {"count": 0, "profitSum": 0})
        t["count"] += 1; t["profitSum"] += r.get("profit") or 0
    slim = lambda r: {k: r.get(k) for k in ("x", "y", "type", "size", "company", "profit", "revenue", "crew", "recipe", "gameDay", "change")}
    return {"facilitiesKnown": len(lat), "topProfit": [slim(r) for r in top],
            "bigChanges": [slim(r) for r in moved], "byType": by_type}
