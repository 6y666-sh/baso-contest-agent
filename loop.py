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
import sys, os, time, subprocess, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, health

CHECK_EVERY_DAYS = int(os.environ.get("CHECK_EVERY_DAYS", "7"))
FIRST_PHASE_EVERY = int(os.environ.get("FIRST_PHASE_EVERY", "2"))
SWEEP_BEFORE = int(os.environ.get("SWEEP_BEFORE", "40"))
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


STRATEGY_EVERY = 15  # 게임일(실제 약 30분)


def strategy_due(s):
    if os.path.exists(os.path.join(game.HERE, "strategy.pid")):
        return False
    try:
        m = json.load(open(os.path.join(game.HERE, "strategy.json")))
    except Exception:
        return True  # 시작 직후 1번
    last = m.get("updatedDay") or 0
    if s["day"] - last >= STRATEGY_EVERY:
        return True
    sig = " ".join(s.get("signals") or [])
    return ("실험 판정" in sig or "사건" in sig) and s["day"] - last >= 3


def main():
    no_llm = "--no-llm" in sys.argv
    last_check = -999
    last_report = time.time()
    while True:
        if state.CONTEST_END and time.time() >= float(state.CONTEST_END):
            report(); break  # 17:00 시계 기준 종료
        if time.time() - last_report >= REPORT_EVERY:
            report(); last_report = time.time()
        health.beat("state")
        prev = state.load()
        s = state.build(prev); state.save(s); health.backup()
        day = s["day"]
        game.set_cycle(f"d{day}-auto")
        game.log({"type": "observation", "role": "auto", "day": day, "cash": s["cash"], "value": s["value"],
                  "signals": s["signals"], "llmTokens": 0, "gameCalls": game.calls_made()})
        if s["daysLeft"] is not None and s["daysLeft"] <= 0:
            report(); break
        if not no_llm and strategy_due(s):  # 신사업 부서: 뒤에서 돌고 루프는 기다리지 않음
            try:
                subprocess.Popen([sys.executable, os.path.join(game.HERE, "strategy.py")],
                                 stdout=open(os.path.join(game.HERE, "logs", "strategy.out"), "a"), stderr=subprocess.STDOUT,
                                 start_new_session=True)
                game.log({"type": "observation", "role": "auto", "note": "신사업 부서 시작", "day": day})
            except Exception as e:
                game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"신사업 부서 시작 실패: {str(e)[:200]}"})
        if s.get("phase") != "선점":  # 선점 단계에선 자리 잡기가 판매보다 급해서 총괄을 먼저
            step("daily", "daily.py", day, 180)
        # 선점 3게임일은 매일, 15게임일까지 2일마다, 그 뒤 7일마다(초반 속도 집중)
        every = 1 if s.get("phase") == "선점" else FIRST_PHASE_EVERY if day - s["startDay"] < 15 else CHECK_EVERY_DAYS
        if not no_llm and (s["signals"] or day - last_check >= every):
            step("agent", "agent.py", day, AGENT_TIMEOUT)
            last_check = day
        if s.get("phase") == "선점":
            step("daily", "daily.py", day, 180)
        # 하루 마감 직전까지 기다렸다가 남은 행동력 소진
        g = {}
        try:
            for _ in range(30):
                health.beat("wait-sweep", day)
                g = game.raw_call("get_status")["gameDate"]
                if g.get("secondsToNextDay", 0) <= SWEEP_BEFORE:
                    break
                time.sleep(max(1, min(20, g["secondsToNextDay"] - SWEEP_BEFORE)))
        except Exception as e:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"대기 중 오류: {str(e)[:200]}"})
        # 총괄 점검이 하루(약 2분)보다 길면 날이 바뀌어 있으므로, 며칠이든 그날 마감 전에 소진한다(맥 시험에서 발견)
        step("apsweep", "apsweep.py", g.get("dayIndex", day), 120)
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
    main()
