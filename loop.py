#!/usr/bin/env python3
"""자동 루프(바닥 층, LLM 0토큰). 매 게임일:
  1) 상태 요약 갱신 + 상태 파일 백업 + 심장 박동
  2) 매일 운영(daily.py: 판매, 병원 장비)
  3) 이상 신호나 정기 시각이면 총괄 점검(agent.py)
  4) 하루 마감 약 40초 전 행동력 소진(apsweep.py: 인사, 경쟁사 조사)
  5) 다음 날까지 대기
루프는 돈이 크게 나가는 결정을 하지 않는다(그건 총괄과 관문). 작업이 3번 연달아 실패하면 health 가 그 작업을 멈추고 총괄 신호를 낸다.
보통 repair.py(수리 담당)가 이 루프를 띄우고 지킨다.
사용: python3 loop.py [--no-llm]"""
import sys, os, time, subprocess, signal, json, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, health, pq

CHECK_EVERY_DAYS = int(os.environ.get("CHECK_EVERY_DAYS", "7"))
FIRST_PHASE_EVERY = int(os.environ.get("FIRST_PHASE_EVERY", "2"))
AGENT_TIMEOUT = int(os.environ.get("AGENT_TIMEOUT", "2400"))

REPORT_EVERY = int(os.environ.get("REPORT_EVERY", "1800"))  # 30분마다 토큰·가치 보고를 파일로(주인 @실행 12-18)


def report():
    """logs/report-<KST 시각>.txt 로 report.py 결과 저장. 대회 뒤 제출 자료."""
    try:
        out = subprocess.run([sys.executable, os.path.join(game.HERE, "report.py")], capture_output=True, text=True, timeout=60).stdout
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)
        os.makedirs(game.LOG_DIR, exist_ok=True)
        open(os.path.join(game.LOG_DIR, now.strftime("report-%Y%m%d-%H%M.txt")), "w").write(out)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"보고 저장 실패: {str(e)[:200]}"})


def step(name, script, day, timeout):
    """하위 단계 실행. 프로세스가 죽거나 시간 초과면 실패로 세고, 3연속이면 멈춤."""
    if not health.enabled(name, day):
        return
    health.beat(name, day)
    try:
        p = subprocess.run([sys.executable, os.path.join(game.HERE, script)], timeout=timeout, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"exit {p.returncode}: {p.stderr[-300:]}")
        health.ok(name)
    except Exception as e:
        stopped = health.fail(name, e, day)
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "day": day,
                  "note": f"{name} 실패: {str(e)[:250]}" + (" → 3연속, 3일 멈춤" if stopped else "")})


_agent = {"p": None, "t0": 0, "day": None}


def agent_busy():
    """뒤에서 도는 총괄 점검을 살핀다. 끝났으면 결과를 기록하고, 제한 시간을 넘기면 끈다. 아직 돌면 True."""
    p = _agent["p"]
    if p is None:
        return False
    rc, late = p.poll(), time.time() - _agent["t0"] > AGENT_TIMEOUT
    if rc is None and not late:
        return True
    if rc is None:
        p.terminate()  # 점검이 돌리던 claude 까지 스스로 정리하게
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill(); p.wait()
    _agent["p"] = None
    if rc == 0:
        health.ok("agent")
    else:
        err = "시간 초과" if late and rc is None else f"exit {rc}"
        stopped = health.fail("agent", err, _agent["day"])
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "day": _agent["day"],
                  "note": f"agent 실패: {err}" + (" → 3연속, 3일 멈춤" if stopped else "")})
    return False


def start_agent(day):
    """총괄 점검을 뒤에서 시작한다(기다리지 않음). 시작했으면 True."""
    if not health.enabled("agent", day):
        return False
    with open(os.path.join(game.HERE, "agent.out"), "a") as out:
        _agent.update(p=subprocess.Popen([sys.executable, os.path.join(game.HERE, "agent.py")], stdout=out, stderr=out),
                      t0=time.time(), day=day)
    return True


_prop = {"p": None}


def keep_proposer():
    """담당 상시 제안(proposer.py)이 꺼져 있으면 띄운다."""
    if _prop["p"] is not None and _prop["p"].poll() is None:
        return
    if _prop["p"] is not None:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"담당 제안 프로세스 종료(exit {_prop['p'].returncode}) → 다시 띄움"})
    with open(os.path.join(game.HERE, "proposer.out"), "a") as out:
        _prop["p"] = subprocess.Popen([sys.executable, os.path.join(game.HERE, "proposer.py")], stdout=out, stderr=out)


def maybe_agent(day, due):
    """총괄이 놀고 있고 부를 이유(정기·신호·새 급한 제안)가 있으면 바로 부른다. 시작했으면 True."""
    if agent_busy() or not (due or pq.fresh()):
        return False
    return start_agent(day)


# 총괄을 깨우는 신호는 돈이 걸린 것만(주인 @실행 12-18). 메일은 대외 담당이 쉬지 않고 바로 본다(proposer.py)
CHIEF_WORDS = ("현금", "적자", "월 정산", "손절", "실험 판정", "멈춤", "대외 제안", "출시", "미뤄 둔 일", "복구 알림", "인력 열림")
STRATEGY_EVERY = 15    # 게임일(실제 약 30분)
DOCTOR_EVERY = 300     # 초
_bg = {}               # 이름 -> Popen (신사업 부서·복구 담당)
_strat = {"day": -999}


def start_bg(name, script):
    """뒤에서 띄우고 기다리지 않는다. 이미 돌면 False."""
    if name in _bg and _bg[name].poll() is None:
        return False
    with open(os.path.join(game.HERE, "logs", name + ".out"), "a") as out:
        _bg[name] = subprocess.Popen([sys.executable, os.path.join(game.HERE, script)], stdout=out, stderr=out)
    return True


def strategy_due(s):
    """시작 직후 1번, 15게임일마다, 막혔던 인력이 열리거나 실험 판정·사건 신호 때. 실패해도 3게임일은 쉰다."""
    import strategy
    if strategy.running() or s["day"] - _strat["day"] < 3:
        return False
    last = strategy.load_memo().get("updatedDay")
    if last is None or s["day"] - last >= STRATEGY_EVERY:
        return True
    sig = " ".join(s.get("signals") or [])
    return "인력 열림" in sig or (("실험 판정" in sig or "사건" in sig) and s["day"] - last >= 3)


def doctor_due():
    """복구 담당은 5분마다. 수리 담당(repair.py)이 이미 돌렸으면 건너뛴다."""
    try:
        return time.time() - json.load(open(os.path.join(game.HERE, "doctor.json"))).get("lastRun", 0) >= DOCTOR_EVERY
    except Exception:
        return True


def main():
    no_llm = "--no-llm" in sys.argv
    last_check, pending, seen, last_report, bad = -999, False, set(), time.time(), 0
    while True:
        if state.CONTEST_END and time.time() >= float(state.CONTEST_END):
            report(); break  # 17:00 시계 기준 종료
        if time.time() - last_report >= REPORT_EVERY:
            report(); last_report = time.time()
        health.beat("state")
        prev = state.load()
        try:
            s = state.build(prev); bad = 0
        except Exception as e:  # 서버가 잠깐 이상해도 루프가 죽지 않게 다시 읽는다. 계속되면 수리 담당에게 맡긴다
            bad += 1
            game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"상태 읽기 실패 {bad}번째: {type(e).__name__} {str(e)[:200]}"})
            if bad >= 10:
                raise
            time.sleep(10)
            continue
        state.save(s); health.backup()
        day = s["day"]
        game.set_cycle(f"d{day}-auto")
        game.log({"type": "observation", "role": "auto", "day": day, "cash": s["cash"], "value": s["value"],
                  "signals": s["signals"], "llmTokens": 0, "gameCalls": game.calls_made()})
        if s["daysLeft"] is not None and s["daysLeft"] <= 0:
            report(); break
        safe = game.tun("SAFE_MODE") == 1  # 복구 담당이 켠 안전 모드: 판매·마감만, 총괄·담당·신사업은 쉼
        if doctor_due():
            start_bg("doctor", "doctor.py")
        if not no_llm and not safe and strategy_due(s) and start_bg("strategy", "strategy.py"):
            _strat["day"] = day
            game.log({"type": "observation", "role": "auto", "note": "신사업 부서 시작", "day": day})
        step("daily", "daily.py", day, game.tun("DAILY_TIMEOUT"))
        try:  # 사람이 읽는 로그 요약(logs/view/날짜.md, scores.md)
            import logview
            logview.update()
        except Exception as e:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"로그 요약 실패: {str(e)[:150]}"})
        every = (1 if s.get("phase") == "선점" else FIRST_PHASE_EVERY if day - s["startDay"] < 15 else CHECK_EVERY_DAYS) + game.tun("CHIEF_EXTRA_GAP")
        money = {re.sub(r"[-\d.,]+", "#", x) for x in s["signals"] or [] if any(w in x for w in CHIEF_WORDS)}  # 숫자만 바뀐 같은 신호는 한 번만 깨움
        pending = pending or bool(money - seen)  # 점검 중에 뜬 신호는 다음 점검까지 기억
        seen = money
        if safe and _prop["p"] is not None and _prop["p"].poll() is None:
            _prop["p"].terminate(); _prop["p"].wait(); _prop["p"] = None
        if not no_llm and not safe:
            keep_proposer()
            if maybe_agent(day, pending or day - last_check >= every):
                last_check, pending = day, False
        # 하루 마감 직전까지 기다렸다가 남은 행동력 소진
        g = {}
        try:
            for _ in range(30):
                health.beat("wait-sweep", day)
                if not no_llm and not safe and maybe_agent(day, False):  # 하루 중간에도 새 급한 제안이 오면 바로 총괄을 부른다
                    last_check, pending = day, False
                g = game.raw_call("get_status")["gameDate"]
                sb = game.tun("SWEEP_BEFORE")
                if g.get("secondsToNextDay", 0) <= sb:
                    break
                time.sleep(max(1, min(20, g["secondsToNextDay"] - sb)))
        except Exception as e:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"대기 중 오류: {str(e)[:200]}"})
        # 총괄 점검이 하루(약 2분)보다 길면 날이 바뀌어 있으므로, 며칠이든 그날 마감 전에 소진한다(맥 시험에서 발견)
        swept = g.get("dayIndex", day)
        if swept > day:
            # 기다리는 동안 이미 다음 날이 됐으면(앞 단계가 길었음) 소진보다 새 날 판매가 먼저
            game.log({"type": "observation", "role": "auto", "day": swept,
                      "note": f"{day}일차 마감을 놓침 — 소진 없이 {swept}일차 판매부터", "llmTokens": 0})
            continue
        step("apsweep", "apsweep.py", swept, game.tun("APSWEEP_TIMEOUT"))
        # 소진이 길어 이미 날이 바뀌었으면 다음 날을 또 기다리지 않는다(기다리면 하루를 통째로 건너뜀, 주인 @실행 12-18)
        try:
            now_day = game.raw_call("get_status")["gameDate"]["dayIndex"]
        except Exception:
            now_day = swept
        if now_day > swept:
            game.log({"type": "observation", "role": "auto", "day": now_day,
                      "note": f"소진 중 날이 바뀜({swept}→{now_day}) — 다음 날 기다리기 건너뜀", "llmTokens": 0})
            continue
        for _ in range(10):
            health.beat("next-day", day)
            try:
                r = game.raw_call("wait_for_next_day")
                if r.get("advanced"):
                    break
            except Exception as e:
                game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"다음 날 대기 오류: {str(e)[:200]}"})
            time.sleep(10)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # 끌 때 아래 정리가 돌게(0 이 아니어야 수리 담당이 다시 띄움)
    try:
        main()
    finally:
        for p in (_agent["p"], _prop["p"], *_bg.values()):
            if p and p.poll() is None:
                p.terminate()  # 루프가 죽을 때 점검·담당이 혼자 남아 두 벌이 되지 않게
