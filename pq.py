#!/usr/bin/env python3
"""제안 큐(주인 @실행 12-19): 담당들이 쌓고 총괄이 꺼내 처리한다. 파일 잠금으로 여러 프로세스가 같이 써도 안전하다. LLM 없음.
상태: new(총괄이 아직 안 봄) → seen(봤지만 처리 안 함) → done / rejected / blocked / expired"""
import json, os, time, fcntl
from contextlib import contextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "queue.json")
MAX_AGE_DAYS = int(os.environ.get("QUEUE_MAX_AGE", "5"))   # 이보다 오래된 제안은 시세가 달라져 버린다(게임일)
MAX_VIEWS = 3                                              # 총괄이 3번 보고도 안 하면 버린다
OPEN = ("new", "seen")
FINAL = ("done", "rejected", "blocked")


@contextmanager
def _locked():
    with open(PATH + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            q = json.load(open(PATH))
        except Exception:
            q = {"next": 1, "items": []}
        yield q
        tmp = PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(q, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PATH)


def _key(role, p):
    a = p.get("args") or {}
    return json.dumps([role, p.get("action")] + [a.get(k) for k in ("block", "x", "y", "type", "resource", "companyId", "dept", "subject")],
                      ensure_ascii=False)


def add(role, day, proposals):
    """같은 제안이 열려 있으면 새 내용으로 바꾸고(상태 유지), 아니면 새로 넣는다. 새로 넣은 수를 돌려준다."""
    n = 0
    with _locked() as q:
        for p in proposals or []:
            if not isinstance(p, dict) or not p.get("action") or str(p["action"]).lower() in ("none", "hold"):
                continue
            k = _key(role, p)
            old = next((i for i in q["items"] if i["key"] == k and i["status"] in OPEN), None)
            body = {f: p.get(f) for f in ("action", "args", "why", "cost", "expectedDailyProfit", "urgency")}
            if old:
                old.update(body, day=day)
                continue
            q["items"].append({"id": f"q{q['next']}", "key": k, "role": role, "day": day, "t": time.time(),
                               "status": "new", "views": 0, **body})
            q["next"] += 1; n += 1
        q["items"] = [i for i in q["items"] if i["status"] in OPEN] + [i for i in q["items"] if i["status"] not in OPEN][-80:]
    return n


def open_items(day, limit=16):
    """총괄에게 보여 줄 열린 제안. 오래된 것은 만료시키고 급한 것부터."""
    rank = {"now": 0, "soon": 1, "later": 2}
    with _locked() as q:
        for i in q["items"]:
            if i["status"] in OPEN and day - (i.get("day") or 0) > MAX_AGE_DAYS:
                i["status"] = "expired"
        items = [dict(i) for i in q["items"] if i["status"] in OPEN]
    items.sort(key=lambda i: (rank.get(i.get("urgency"), 1), -(i.get("expectedDailyProfit") or 0)))
    return items[:limit]


def finish(shown_ids, verdicts):
    """verdicts: {"q3": "done", "q4": "rejected: 이유"}. 말이 없는 것은 seen, 3번 보면 만료."""
    with _locked() as q:
        for i in q["items"]:
            if i["id"] not in shown_ids or i["status"] not in OPEN:
                continue
            v = str((verdicts or {}).get(i["id"]) or "")
            st = v.split(":")[0].strip().lower()
            if st in FINAL:
                i["status"], i["note"] = st, v[:300]
            else:
                i["views"] += 1
                i["status"] = "expired" if i["views"] >= MAX_VIEWS else "seen"


def fresh():
    """총괄이 아직 안 본, 급한 제안이 있나 → 루프가 총괄을 바로 부른다."""
    try:
        return any(i["status"] == "new" and i.get("urgency") != "later" for i in json.load(open(PATH))["items"])
    except Exception:
        return False


def history(role, n=8):
    """그 담당이 낸 제안의 처리 결과(다음 제안 때 참고)."""
    try:
        its = [i for i in json.load(open(PATH))["items"] if i["role"] == role]
    except Exception:
        return []
    return [{k: i.get(k) for k in ("id", "action", "args", "status", "note")} for i in its[-n:]]
