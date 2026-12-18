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


# 총괄을 깨우는 신호는 돈이 걸린 것만(주인 @실행 12-18). 메일은 대외 담당만 단독으로.
CHIEF_WORDS = ("현금", "적자", "월 정산", "손절", "실험 판정", "멈춤", "대외 제안", "출시", "미뤄 둔 일")
BG = {}  # 이름 -> (Popen, 시작 시각)


def bg_running(name):
    p = BG.get(name)
    if not p:
        return False
    if p[0].poll() is None:
        if time.time() - p[1] > AGENT_TIMEOUT:
            p[0].kill()
            game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"{name} 시간 초과로 종료"})
            return False
        return True
    try:  # 뒤에서 돈 점검도 성공하면 연속 실패를 0으로(주인 @실행 12-18)
        import health
        if p[0].returncode != 0:
            health.fail(name, f"exit {p[0].returncode}", None)
        else:
            health.ok(name)
    except Exception:
        pass
    BG.pop(name, None)
    return False


def bg_start(name, args):
    """총괄 점검·대외 단독을 뒤에서 띄운다(루프는 판매·행동력 소진을 제때 계속)."""
    BG[name] = (subprocess.Popen([sys.executable, os.path.join(game.HERE, "agent.py")] + args,
                                 stdout=open(os.path.join(game.HERE, "logs", f"{name}.out"), "a"), stderr=subprocess.STDOUT), time.time())
    game.log({"type": "observation", "role": "auto", "note": f"{name} 시작(뒤에서)"})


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
    if "인력 열림" in sig:  # 막혔던 직군이 열리면 바로 재검토(주인 @실행 12-18)
        return s["day"] - last >= 1
    return ("실험 판정" in sig or "사건" in sig) and s["day"] - last >= 3


def main():
    no_llm = "--no-llm" in sys.argv
    last_check = -999
    last_money = []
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
        safe = game.tun("SAFE_MODE") == 1  # 복구 담당이 켠 안전 모드: 판매·마감만, 총괄·신사업·대외는 쉼
        if not no_llm and not safe and strategy_due(s):  # 신사업 부서: 뒤에서 돌고 루프는 기다리지 않음
            try:
                subprocess.Popen([sys.executable, os.path.join(game.HERE, "strategy.py")],
                                 stdout=open(os.path.join(game.HERE, "logs", "strategy.out"), "a"), stderr=subprocess.STDOUT,
                                 start_new_session=True)
                game.log({"type": "observation", "role": "auto", "note": "신사업 부서 시작", "day": day})
            except Exception as e:
                game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"신사업 부서 시작 실패: {str(e)[:200]}"})
        step("daily", "daily.py", day, game.tun("DAILY_TIMEOUT"))
        try:  # 사람이 읽는 로그 요약(logs/view/날짜.md, scores.md) — 주인 @실행 12-18
            import logview
            logview.update()
        except Exception as e:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"로그 요약 실패: {str(e)[:150]}"})
        # 첫 3게임일은 매일, 15게임일까지 2일마다, 그 뒤 7일마다. 돈이 걸린 신호면 바로(총괄 점검은 뒤에서, 겹치지 않게)
        every = 1 if s.get("phase") == "선점" else FIRST_PHASE_EVERY if day - s["startDay"] < 15 else CHECK_EVERY_DAYS
        sig = " ".join(s["signals"] or [])
        money = sorted(x for x in (s["signals"] or []) if any(w in x for w in CHIEF_WORDS))
        new_money = [x for x in money if x not in last_money]  # 같은 신호가 며칠 이어져도 한 번만 깨움
        every += game.tun("CHIEF_EXTRA_GAP")  # 비용 초과 때 복구 담당이 늘림
        if not no_llm and not safe and not bg_running("agent") and (new_money or day - last_check >= every):
            bg_start("agent", [])
            last_check = day
            last_money = money
        if not no_llm and not safe and "메일" in sig and not bg_running("deal") and not bg_running("agent") \
                and not os.path.exists(os.path.join(game.HERE, "pending_deal.json")):
            bg_start("deal", ["--deal-only"])
        # 하루 마감 직전까지 기다렸다가 남은 행동력 소진
        g = {}
        try:
            for _ in range(30):
                health.beat("wait-sweep", day)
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
    main()
