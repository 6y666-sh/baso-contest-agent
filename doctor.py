#!/usr/bin/env python3
"""복구 담당(주인 @실행 12-18: 재시작만 하는 게 아니라 이상을 찾아 고치는 담당). repair.py 가 5분마다 띄운다.
코드는 고치지 않는다(주인 카드 선택: '코드는 안 고침, 정해진 수리만').

1 탐지(LLM 없음): 판매 빠진 날 / 같은 서버 오류 반복 / 상태 파일 손상 / 재고 적체(판매 체결률 저하) /
  설명 안 되는 현금 급감 / 작업 반복 실패(멈춤) / 시간당 LLM 비용 초과.  (루프 정지·박동 끊김은 repair.py 가 본다)
2 진단: 증상·오류 문구로 규칙표에서 고칠 방법 목록을 찾는다. 규칙표에 없는 오류는 진단 담당(Haiku, 도구 없음)이
  아래 메뉴에서만 고른다.
3 고칠 수 있는 것(메뉴): 상태 파일 복구 / 설정값 조정(game.TUN 범위 안: 마감 대기, 단계 시한, 재시도 간격, 총괄 호출 간격) /
  품목 판매 잠시 건너뛰기(최대 3일) / 멈춘 작업 다시 켜기 / 안전 모드(판매·마감만, 총괄·신사업·대외 쉼).
  안 하는 것: 투자·매각·대출·매매 같은 게임 판단, 관문·규칙·프롬프트·코드 수정, 허점 사용. 게임 도구는 조회만 쓴다.
4 같은 원인 반복: 1번째 첫 방법 → 2번째 다른 방법 → 3번째(또는 방법이 다 떨어지면) 안전 모드 + '미해결' 알림.
  고친 뒤 10분 지나 같은 증상이 없으면 '고쳐짐'으로 확인. 안전 모드는 큰 문제가 30분 없으면 스스로 푼다.
5 기록: 탐지·진단·고친 값의 전후·확인 결과를 로그(evaluation/subtype doctor)와 doctor.json 에, 미해결은 alerts 로
  (state.py 신호와 30분 보고서에 올라간다).
사용: python3 doctor.py [--dry]"""
import os, sys, json, time, glob, re, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, health

DRY = "--dry" in sys.argv
STATE = os.path.join(game.HERE, "doctor.json")
VERIFY_AFTER = 600          # 고친 뒤 10분 지나 확인
SAFE_CLEAR = 1800           # 큰 문제 30분 없으면 안전 모드 해제
ERR_WINDOW = 1800           # 같은 오류 반복을 보는 창(30분)
ERR_REPEAT = 3
COST_CAP_HOUR = float(os.environ.get("COST_CAP_HOUR", "4"))   # 시간당 LLM 비용 상한(달러)
SKIP_DAYS = 3
HIGH = ("missed_sales", "server_error", "cash_drop")             # 안전 모드까지 가는 큰 문제
LLM_GAP = 1800


def now():
    return time.time()


def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {"issues": {}, "alerts": [], "lastLlm": 0}


def save_state(s):
    if DRY:
        return
    tmp = STATE + ".tmp"; json.dump(s, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, STATE)


def recent_logs(seconds):
    """최근 로그(오늘·어제 KST 파일)에서 seconds 안의 기록."""
    out = []
    cut = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9) - datetime.timedelta(seconds=seconds)
    for p in sorted(glob.glob(os.path.join(game.LOG_DIR, "*.jsonl")))[-2:]:
        try:
            for line in open(p, errors="replace"):
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                try:
                    t = datetime.datetime.strptime(r.get("t", "")[:19], "%Y-%m-%d %H:%M:%S").replace(
                        tzinfo=datetime.timezone(datetime.timedelta(hours=9)))
                except Exception:
                    continue
                if t >= cut:
                    r["_ts"] = t.timestamp(); out.append(r)
        except Exception:
            pass
    return out


# ---------------- 설정값 바꾸기(범위 안) ----------------
def set_tun(name, value, why):
    d, lo, hi = game.TUN[name]
    tf = game.tunables(); vals = tf.setdefault("values", {})
    old = vals.get(name, game.tun(name))
    new = type(d)(min(hi, max(lo, value)))
    if new == old:
        return None
    vals[name] = new
    tf.setdefault("history", []).append({"t": now(), "name": name, "old": old, "new": new, "why": why[:200]})
    tf["history"] = tf["history"][-50:]
    if not DRY:
        tmp = game.TUN_FILE + ".tmp"; json.dump(tf, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, game.TUN_FILE)
    return f"{name} {old} → {new}"


def skip_item(item, day, why):
    tf = game.tunables(); sk = tf.setdefault("skipSell", {})
    sk[item] = (day or 0) + SKIP_DAYS
    tf.setdefault("history", []).append({"t": now(), "name": f"skipSell:{item}", "new": sk[item], "why": why[:200]})
    if not DRY:
        tmp = game.TUN_FILE + ".tmp"; json.dump(tf, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, game.TUN_FILE)
    return f"{item} 판매 {SKIP_DAYS}일 건너뜀(~{sk[item]}일차)"


def reenable(task, why):
    h = health._load(); t = h["tasks"].get(task)
    if not t or not t.get("disabledUntilDay"):
        return None
    t.pop("disabledUntilDay", None); t["fails"] = 0
    h["events"].append({"t": now(), "task": task, "event": "복구 담당이 다시 켬", "err": why[:200]})
    if not DRY:
        health._save(h)
    return f"작업 {task} 다시 켬"


# ---------------- 탐지 ----------------
def detect(day, logs):
    """돌려줌: [{key, kind, note, fixes:[(설명, 함수)]}]"""
    issues = []
    # 1 판매 빠진 날: 최근 6게임일 중 daily 기록이 없는 날(판매 작업이 켜져 있을 때만)
    dd = sorted({r.get("day") for r in logs if r.get("role") == "daily" and r.get("type") == "decision" and r.get("day")})
    if dd and health.enabled("daily", day):
        lo = max(dd[0], day - 6)
        miss = [d for d in range(lo, day) if d not in dd]
        if miss:
            issues.append({"key": "missed_sales", "kind": "missed_sales", "days": miss,
                           "note": f"판매 빠진 날 {miss}(최근 기록 {dd[-6:]})",
                           "fixes": [("마감 소진을 더 일찍 시작(SWEEP_BEFORE +15초)", lambda: set_tun("SWEEP_BEFORE", game.tun("SWEEP_BEFORE") + 15, "판매 빠짐")),
                                     ("마감 소진 시한 줄이기(APSWEEP_TIMEOUT -40초)", lambda: set_tun("APSWEEP_TIMEOUT", game.tun("APSWEEP_TIMEOUT") - 40, "판매 빠짐"))]})
    # 2 같은 서버 오류 반복(30분에 3번 이상)
    errs = {}
    for r in logs:
        if r["_ts"] < now() - ERR_WINDOW:
            continue
        if r.get("role") in ("chief", "ops", "invest", "deal", "finance", "strategy", "langfuse"):
            continue  # LLM 담당의 서버 거절·재시도는 재시도 상한과 llm.py 가 맡는다. 여기선 자동 단계만(총괄 거절 때문에 안전 모드가 켜지지 않게)
        txt = None
        if r.get("type") == "decision" and r.get("ok") is False:
            txt = f"{r.get('tool')}: {r.get('result')}"
        elif r.get("subtype") == "lesson" and "실패" in str(r.get("note", "")):
            txt = str(r.get("note"))
        if txt:
            sig = health.err_sig(txt)
            errs.setdefault(sig, []).append((r["_ts"], txt))
    for sig, xs in errs.items():
        if len(xs) < ERR_REPEAT:
            continue
        times = [t for t, _ in xs]
        txt = xs[-1][1]
        m = re.search(r"([a-z_]+) 판매 실패", txt)
        if m:  # 한 품목만 계속 막힘 → 그 품목만 잠시 건너뜀(나머지는 계속 판매)
            item = m.group(1)
            fixes = [(f"{item} 판매 {SKIP_DAYS}일 건너뛰기", lambda item=item: skip_item(item, day, txt))]
        elif re.search(r"502|503|504|시간 초과|timed out|timeout|일시 오류|Connection", txt, re.I):
            fixes = [("서버 재시도 간격 늘리기(RETRY_SCALE 1.5)", lambda: set_tun("RETRY_SCALE", 1.5, "서버 일시 오류 반복")),
                     ("총괄 호출 간격 +2일(서버 부담 줄이기)", lambda: set_tun("CHIEF_EXTRA_GAP", game.tun("CHIEF_EXTRA_GAP") + 2, "서버 일시 오류 반복"))]
        else:
            fixes = [("진단 담당이 메뉴에서 고름", lambda txt=txt: llm_fix(txt, day))]
        issues.append({"key": "server_error:" + sig, "kind": "server_error", "times": times, "note": f"같은 오류 {len(xs)}번/30분: {txt[:160]}", "fixes": fixes})
    # 3 상태 파일 손상
    fixed = [] if DRY else health.check_files()
    if fixed:
        issues.append({"key": "state_file", "kind": "state_file", "note": f"상태 파일 손상 복구: {fixed}", "fixes": [], "selfFixed": True})
    # 4 작업 멈춤(반복 실패)
    for task, t in health._load().get("tasks", {}).items():
        if not t.get("disabledUntilDay"):
            continue
        e = t.get("lastErr", "")
        tk = {"daily": "DAILY_TIMEOUT", "apsweep": "APSWEEP_TIMEOUT"}.get(task)
        if tk and re.search(r"TimeoutExpired|timed out|시간 초과", e):
            fixes = [(f"{task} 시한 +50% 후 다시 켜기", lambda tk=tk, task=task: (set_tun(tk, game.tun(tk) * 1.5, f"{task} 시간 초과") or "") + "; " + (reenable(task, "시한 늘림") or ""))]
        else:
            fixes = [("진단 담당이 메뉴에서 고름", lambda e=e, task=task: llm_fix(f"작업 {task} 반복 실패: {e}", day))]
        issues.append({"key": f"task:{task}:{t.get('lastSig') or health.err_sig(e)}", "kind": "task_fail",
                       "note": f"작업 {task} 멈춤(~{t['disabledUntilDay']}일차): {e[:160]}", "fixes": fixes})
    # 5 재고 적체: 체결률 30% 미만이 3일 넘게(판매는 daily 가 값 조정 중) → 판매 작업이 꺼져 있거나 품목이 건너뛰어졌으면 되살림, 아니면 총괄에 알림
    for item, f in (health._load().get("fill") or {}).items():
        if f.get("lowDays", 0) >= 3:
            fixes = []
            if item in game.skip_items(day):
                fixes.append((f"{item} 건너뛰기 풀기", lambda item=item: _unskip(item)))
            fixes.append(("판매 판단은 총괄 몫: 알림만", lambda item=item: alert(f"{item} 재고 적체(체결률 낮음 {f.get('lowDays')}일) — 값·판로는 총괄 판단")))
            issues.append({"key": f"stock:{item}", "kind": "stock", "note": f"{item} 체결률 {f.get('last')} {f.get('lowDays')}일 연속 30% 미만", "fixes": fixes})
    # 6 설명 안 되는 현금 급감: 하루 새 20% 넘게 줄었는데 그 사이 돈 쓴 결정 기록이 없음
    obs = [r for r in logs if r.get("role") == "auto" and r.get("type") == "observation" and r.get("cash") is not None]
    if len(obs) >= 2:
        a, b = obs[0], obs[-1]
        if a["cash"] and b["cash"] < 0.8 * a["cash"]:
            spent = [r for r in logs if r["_ts"] >= a["_ts"] and r.get("type") == "decision" and r.get("ok")
                     and r.get("tool") in ("invest_with_gate", "build", "buy_land", "lease_clinic", "upgrade_building", "buy_truck", "repay_loan", "ad_with_gate", "spot_trade", "hire")]
            if not spent:
                issues.append({"key": "cash_drop", "kind": "cash_drop",
                               "note": f"현금 {a['cash']:,.0f} → {b['cash']:,.0f}, 돈 쓴 결정 기록 없음(정산·세금이면 정상일 수 있음)",
                               "fixes": [("총괄에 알림(정산·세금인지 확인)", lambda: alert("현금 20% 넘게 감소, 결정 기록 없음 — 월 정산·세금인지 확인"))]})
    # 8 일 없는 인건비(주인 @실행 12-18): daily 의 idle 단계가 줄였어야 할 인원이 남아 있음 → 1차 직접 정리, 2차 총괄 알림
    try:
        import idle
        left = idle.scan(day, game.raw_call("get_economy"), idle.saved_state(), count=False)
    except Exception as e:
        left = []
    if left:
        note = "; ".join(f"{x['type']} {x['id']} 목표 {x['target']}→{x['want']}({x['why'][:40]}, 월 {x['monthlySave']:,})" for x in left)
        issues.append({"key": "idle_payroll", "kind": "idle_payroll", "note": f"일 없이 인건비만 나감: {note}",
                       "fixes": [("목표 인원 최소로 바로 조정", lambda left=left: "; ".join(idle.apply(day, left, role="doctor")) if not DRY else "dry"),
                                 ("총괄에 알림", lambda note=note: alert(f"일 없는 인건비 정리 실패 — {note}"))]})
    # 7 LLM 비용 초과
    cost = sum(r.get("costUsd") or 0 for r in logs if r.get("type") == "token" and r["_ts"] >= now() - 3600)
    if cost > COST_CAP_HOUR:
        issues.append({"key": "cost", "kind": "cost", "note": f"최근 1시간 LLM 비용 ${cost:.2f} > ${COST_CAP_HOUR}",
                       "fixes": [("총괄 호출 간격 +2일", lambda: set_tun("CHIEF_EXTRA_GAP", game.tun("CHIEF_EXTRA_GAP") + 2, f"비용 ${cost:.2f}/시간")),
                                 ("총괄 호출 간격 +2일 더", lambda: set_tun("CHIEF_EXTRA_GAP", game.tun("CHIEF_EXTRA_GAP") + 2, f"비용 ${cost:.2f}/시간"))]})
    elif cost < COST_CAP_HOUR / 2 and game.tun("CHIEF_EXTRA_GAP") > 0:
        r = set_tun("CHIEF_EXTRA_GAP", game.tun("CHIEF_EXTRA_GAP") - 1, f"비용 ${cost:.2f}/시간로 내려감")
        if r:
            game.log({"type": "evaluation", "subtype": "doctor", "role": "doctor", "event": "되돌림", "change": r, "dry": DRY})
    return issues


def _unskip(item):
    tf = game.tunables(); (tf.get("skipSell") or {}).pop(item, None)
    if not DRY:
        tmp = game.TUN_FILE + ".tmp"; json.dump(tf, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, game.TUN_FILE)
    return f"{item} 건너뛰기 풂"


_alerts = []


def alert(text):
    _alerts.append(text)
    return "알림: " + text


def llm_fix(problem, day):
    """규칙표에 없는 오류: 진단 담당(Haiku, 도구 없음)이 메뉴에서 하나만 고른다. 30분에 한 번만."""
    st = load_state()
    if now() - st.get("lastLlm", 0) < LLM_GAP or os.environ.get("REPAIR_LLM", "1") == "0":
        return None
    st["lastLlm"] = now(); save_state(st)
    menu = ("set_tunable(name, value) — name: " + ", ".join(f"{k}[{v[1]}~{v[2]}]" for k, v in game.TUN.items() if k != "SAFE_MODE") +
            " / skip_item(item) — 그 품목만 3일 판매 건너뜀 / reenable_task(task: daily|apsweep|agent) / none")
    schema = {"type": "object", "additionalProperties": False, "required": ["action", "why"],
              "properties": {"action": {"type": "string", "enum": ["set_tunable", "skip_item", "reenable_task", "none"]},
                             "name": {"type": "string"}, "value": {"type": "number"}, "item": {"type": "string"},
                             "task": {"type": "string"}, "why": {"type": "string"}}}
    try:
        import llm
        r = llm.run("repair", "너는 경영 에이전트의 복구 담당이다. 코드·규칙·관문을 고치거나 게임 판단(투자·매각·대출·매매)을 할 수 없다. "
                              "메뉴에서 가장 안전한 것 하나만 고른다. 확실하지 않으면 none.",
                    f"문제: {problem[:600]}\n\n지금 설정값: {json.dumps({k: game.tun(k) for k in game.TUN}, ensure_ascii=False)}\n\n메뉴: {menu}\nJSON 하나로 답하라.",
                    json_schema=schema, cycle="doctor", dry=DRY)
        d = r.get("structured_output") or {}
    except Exception as e:
        return f"진단 실패: {str(e)[:120]}"
    a = d.get("action")
    if a == "set_tunable" and d.get("name") in game.TUN and d.get("name") != "SAFE_MODE" and d.get("value") is not None:
        return set_tun(d["name"], d["value"], "진단: " + str(d.get("why"))[:150])
    if a == "skip_item" and re.fullmatch(r"[a-z_]+", str(d.get("item") or "")):
        return skip_item(d["item"], day, "진단: " + str(d.get("why"))[:150])
    if a == "reenable_task" and d.get("task") in ("daily", "apsweep", "agent"):
        return reenable(d["task"], "진단: " + str(d.get("why"))[:150])
    return f"진단 결과 손대지 않음({str(d.get('why'))[:100]})"


# ---------------- 처리 ----------------
def main():
    st = load_state()
    try:
        day = game.raw_call("get_status")["gameDate"]["dayIndex"]
    except Exception:
        day = (health.heartbeat() or {}).get("day")
    game.set_cycle(f"d{day}-doctor")
    logs = recent_logs(4 * 3600)
    found = detect(day, logs)
    keys = {i["key"] for i in found}
    done = []
    for i in found:
        it = st["issues"].setdefault(i["key"], {"attempts": 0, "first": now(), "fixes": [], "status": "new"})
        if i.get("selfFixed"):
            it.update(status="fixed", last=now()); it["attempts"] += 1
            game.log({"type": "evaluation", "subtype": "doctor", "role": "doctor", "event": "탐지·복구", "key": i["key"], "note": i["note"], "dry": DRY})
            continue
        if it.get("status") == "fixed" and now() - it.get("last", 0) > 3600:
            it["attempts"] = 0  # 한 시간 넘게 멀쩡했으면 새 문제로 센다(가끔 하루 빠진 게 쌓여 안전 모드가 되지 않게)
        if it.get("status") == "fixed":  # 고쳐졌던 게 다시 생김 → 같은 원인 반복으로 이어서 셈
            it["status"] = "fixing"
        if now() - it.get("last", 0) < VERIFY_AFTER:
            continue  # 방금 고쳤으면 효과를 기다림
        # 고친 뒤에 새로 생긴 증상만 센다(창 안에 남은 옛 기록으로 다시 고치지 않게)
        if i["kind"] == "missed_sales" and it.get("lastDay") is not None and not [d for d in i["days"] if d > it["lastDay"]]:
            keys.discard(i["key"]); continue
        if i["kind"] == "server_error" and it.get("last") and len([t for t in i["times"] if t > it["last"]]) < ERR_REPEAT:
            keys.discard(i["key"]); continue
        if it.get("status") == "unresolved" and it.get("alerted"):
            continue  # 미해결 알림은 한 번만
        it["attempts"] += 1; it["last"] = now(); it["lastDay"] = day; it["note"] = i["note"]
        n = it["attempts"]
        fixes = i["fixes"]
        if n <= 2 and fixes:
            desc, fn = fixes[min(n - 1, len(fixes) - 1)]
            if n == 2 and len(fixes) == 1:
                desc, fn = fixes[0]  # 다른 방법이 없으면 같은 방법 한 번 더
            try:
                res = fn()
            except Exception as e:
                res = f"수리 오류: {str(e)[:150]}"
            it["status"] = "fixing"
            it["fixes"].append({"t": now(), "how": desc, "result": res})
            game.log({"type": "evaluation", "subtype": "doctor", "role": "doctor", "event": f"수리 {n}번째", "key": i["key"],
                      "detected": i["note"], "fix": desc, "change": res, "dry": DRY})
            done.append(f"{i['key']}: {desc} → {res}")
        else:
            it["status"] = "unresolved"
            msg = f"미해결({n}번째): {i['note'][:150]}"
            if i["kind"] in HIGH:
                r = set_tun("SAFE_MODE", 1, msg)
                if r:
                    msg += " → 안전 모드(판매·마감만)"
                    st["safeSince"] = now()
            alert(msg); it["alerted"] = True
            game.log({"type": "evaluation", "subtype": "doctor", "role": "doctor", "event": "미해결", "key": i["key"],
                      "detected": i["note"], "attempts": n, "dry": DRY})
            done.append(msg)
    # 고친 뒤 증상이 사라졌으면 확인 기록
    for k, it in st["issues"].items():
        if it.get("status") in ("fixing", "unresolved") and k not in keys and now() - it.get("last", 0) >= VERIFY_AFTER:
            it["status"] = "fixed"; it.pop("alerted", None)
            game.log({"type": "evaluation", "subtype": "doctor", "role": "doctor", "event": "고쳐짐 확인", "key": k,
                      "attempts": it.get("attempts"), "fixes": it.get("fixes"), "dry": DRY})
            done.append(f"고쳐짐 {k}")
    # 안전 모드 풀기: 큰 문제가 30분 없으면
    if game.tun("SAFE_MODE") == 1:
        open_high = [k for k, it in st["issues"].items() if it.get("status") in ("fixing", "unresolved")
                     and any(k.startswith(h) for h in HIGH) and k in keys]
        if not open_high and now() - st.get("safeSince", 0) >= SAFE_CLEAR:
            r = set_tun("SAFE_MODE", 0, "큰 문제 30분 없음")
            game.log({"type": "evaluation", "subtype": "doctor", "role": "doctor", "event": "안전 모드 해제", "change": r, "dry": DRY})
            done.append("안전 모드 해제")
    for a in _alerts:
        if a not in [x.get("text") for x in st["alerts"][-20:]]:
            st["alerts"].append({"t": now(), "day": day, "text": a, "sent": False})
            game.log({"type": "evaluation", "subtype": "alert", "role": "doctor", "note": a, "dry": DRY})
    st["alerts"] = st["alerts"][-30:]
    st["lastRun"] = now()
    save_state(st)
    game.log({"type": "observation", "role": "doctor", "day": day, "found": [i["key"] for i in found], "done": done, "llmTokens": 0, "dry": DRY})
    print(day, [i["key"] for i in found], done)


def signals():
    """state.py 용: 아직 총괄에 안 알린 미해결 알림(한 번씩)."""
    st = load_state(); out = []
    for a in st.get("alerts", []):
        if not a.get("sent"):
            out.append("복구 알림: " + a["text"][:120]); a["sent"] = True
    if out:
        tmp = STATE + ".tmp"; json.dump(st, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, STATE)
    return out


if __name__ == "__main__":
    main()
