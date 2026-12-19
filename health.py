#!/usr/bin/env python3
"""건강 기록(LLM 없음): 자동 작업별 연속 실패 수, 멈춘 작업, 심장 박동, 상태 파일 백업·복구.
- 같은 작업이 3번 연달아 실패하면 그 작업을 멈추고(disabled) 총괄을 깨우는 신호를 남긴다.
- 수리 담당(repair.py)과 루프(loop.py)가 같이 쓴다."""
import json, os, time, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "health.json")
HEART = os.path.join(HERE, "heartbeat.json")
BAK = os.path.join(HERE, "backup")
MAX_FAILS = 3
# 루프가 만들고 읽는 상태 파일: 깨지면 백업에서 되살리고, 백업도 없으면 비운다(다시 만들어짐)
STATE_FILES = ["state.json", "health.json", "apsweep_state.json", "sellstate.json", "intel/competitors_latest.json", "tunables.json", "doctor.json"]


def _load():
    try:
        return json.load(open(PATH))
    except Exception:
        return {"tasks": {}, "events": []}


def _save(h):
    tmp = PATH + ".tmp"
    json.dump(h, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def ok(task):
    h = _load()
    t = h["tasks"].setdefault(task, {"fails": 0})
    t["fails"] = 0; t["lastOk"] = time.time()
    _save(h)


def err_sig(err):
    """오류 묶음 키: 숫자·id 를 지운 앞 60자(같은 원인인지 보려고)."""
    import re
    return re.sub(r"\d+", "#", str(err))[:60]


def fail(task, err, day=None):
    """실패 1회 기록. 연속 MAX_FAILS 번이면 멈추고 True.
    같은 오류로 다시 멈추면 멈춤 기간을 3일 → 6일 → 12일로 늘린다(주인 @실행 12-18: 실패·멈춤·재개 무한 반복 방지)."""
    h = _load()
    t = h["tasks"].setdefault(task, {"fails": 0})
    t["fails"] += 1; t["lastErr"] = str(err)[:300]; t["lastFail"] = time.time()
    stopped = False
    if t["fails"] >= MAX_FAILS and not t.get("disabledUntilDay"):
        sig = err_sig(err)
        st = t.setdefault("strikes", {})
        st[sig] = st.get(sig, 0) + 1
        days = min(12, 3 * 2 ** (st[sig] - 1))
        t["disabledUntilDay"] = (day or 0) + days  # 멈춤 뒤 자동 재개
        t["lastSig"] = sig
        h["events"].append({"t": time.time(), "task": task, "event": f"멈춤 {days}일({st[sig]}번째 같은 오류)", "err": t["lastErr"]})
        stopped = True
    h["events"] = h["events"][-50:]
    _save(h)
    return stopped


def enabled(task, day):
    t = _load()["tasks"].get(task, {})
    until = t.get("disabledUntilDay")
    if until and day is not None and day >= until:
        h = _load(); h["tasks"][task].pop("disabledUntilDay", None); h["tasks"][task]["fails"] = 0; _save(h)
        return True
    return not until


def disable(task, day, days, why):
    h = _load()
    t = h["tasks"].setdefault(task, {"fails": 0})
    t["disabledUntilDay"] = (day or 0) + days
    h["events"].append({"t": time.time(), "task": task, "event": f"멈춤 {days}일", "err": why[:300]})
    _save(h)


def signals():
    """총괄을 깨울 신호: 멈춘 작업, 판매 체결률 저하. 같은 일로 날마다 깨우지 않게 처음 한 번만(체결률은 7일마다 다시)."""
    h = _load(); out = []; sent = h.setdefault("signaled", {})
    for k, t in h["tasks"].items():
        u = t.get("disabledUntilDay")
        key = "task:" + k + ":" + str(t.get("lastSig") or err_sig(t.get("lastErr", "")))
        if u and not sent.get(key):  # 같은 작업·같은 오류는 총괄을 한 번만 깨움(주인 @실행 12-18)
            out.append(f"자동 작업 {k} 멈춤(연속 실패: {t.get('lastErr', '')[:80]})")
            sent[key] = u
    for item, r in h.get("fill", {}).items():
        n = r.get("lowDays", 0)
        if n >= 3 and (n - 3) % 7 == 0 and sent.get("fill:" + item) != n:
            out.append(f"{item} 판매 체결률 {n}일 연속 30% 미만(시세·판로 점검 필요)")
            sent["fill:" + item] = n
    if out:
        _save(h)
    return out


def fill(item, rate):
    h = _load()
    f = h.setdefault("fill", {}).setdefault(item, {"lowDays": 0})
    f["last"] = round(rate, 2)
    f["lowDays"] = f["lowDays"] + 1 if rate < 0.3 else 0
    _save(h)


def beat(where, day=None):
    json.dump({"t": time.time(), "where": where, "day": day, "pid": os.getpid()}, open(HEART, "w"))


def heartbeat():
    try:
        return json.load(open(HEART))
    except Exception:
        return None


def backup():
    """정상으로 읽히는 상태 파일만 backup/ 에 복사(깨진 걸 백업으로 덮지 않게)."""
    os.makedirs(BAK, exist_ok=True)
    for f in STATE_FILES:
        p = os.path.join(HERE, f)
        try:
            json.load(open(p))
        except Exception:
            continue
        shutil.copy2(p, os.path.join(BAK, f.replace("/", "__")))


def check_files():
    """깨진 상태 파일을 찾아 백업에서 되살림. 백업도 깨졌으면 옆으로 치움(루프가 새로 만듦). 한 일 목록 반환."""
    done = []
    for f in STATE_FILES:
        p = os.path.join(HERE, f)
        if not os.path.exists(p):
            continue
        try:
            json.load(open(p)); continue
        except Exception:
            pass
        b = os.path.join(BAK, f.replace("/", "__"))
        bad = p + f".broken-{int(time.time())}"
        os.replace(p, bad)
        try:
            json.load(open(b)); shutil.copy2(b, p); done.append(f"{f} 깨짐 → 백업에서 복구")
        except Exception:
            done.append(f"{f} 깨짐, 백업 없음 → 치워 둠({os.path.basename(bad)}), 루프가 새로 만듦")
    return done
