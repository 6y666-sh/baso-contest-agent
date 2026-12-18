#!/usr/bin/env python3
"""자동 루프(바닥 층, LLM 0토큰): 매 게임일 상태 요약 갱신 → 이상 신호나 정기 점검 시각이면 총괄 점검 실행.
사용: python3 loop.py [--no-llm]   (--no-llm 이면 상태 갱신과 신호 기록만)"""
import sys, os, time, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state

CHECK_EVERY_DAYS = int(os.environ.get("CHECK_EVERY_DAYS", "7"))      # 정기 총괄 점검(약 15분)
FIRST_PHASE_EVERY = int(os.environ.get("FIRST_PHASE_EVERY", "2"))     # 첫 30분은 더 자주
SWEEP_BEFORE = int(os.environ.get("SWEEP_BEFORE", "40"))             # 하루 마감 몇 초 전에 행동력 소진


def main():
    no_llm = "--no-llm" in sys.argv
    last_check = -999
    while True:
        prev = state.load()
        s = state.build(prev); state.save(s)
        game.set_cycle(f"d{s['day']}-auto")
        game.log({"type": "observation", "role": "auto", "day": s["day"], "cash": s["cash"], "value": s["value"],
                  "signals": s["signals"], "llmTokens": 0, "gameCalls": game.calls_made()})
        if s["daysLeft"] <= 0:
            break
        every = FIRST_PHASE_EVERY if s["day"] - s["startDay"] < 15 else CHECK_EVERY_DAYS
        if not no_llm and (s["signals"] or s["day"] - last_check >= every):
            subprocess.run([sys.executable, os.path.join(game.HERE, "agent.py")])
            last_check = s["day"]
        # 하루 마감 약 40초 전까지 기다렸다가 남은 행동력 소진(apsweep), 그다음 다음 날로
        try:
            for _ in range(30):
                g = game.raw_call("get_status")["gameDate"]
                if g.get("dayIndex") != s["day"] or g.get("secondsToNextDay", 0) <= SWEEP_BEFORE:
                    break
                time.sleep(max(1, min(20, g["secondsToNextDay"] - SWEEP_BEFORE)))
            if g.get("dayIndex") == s["day"]:
                subprocess.run([sys.executable, os.path.join(game.HERE, "apsweep.py")], timeout=120)
        except Exception as e:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "auto", "note": f"apsweep 실패: {str(e)[:200]}"})
        # 다음 날까지 대기 (wait_for_next_day 가 advanced:false 면 다시)
        for _ in range(10):
            r = game.raw_call("wait_for_next_day")
            if r.get("advanced"):
                break
            time.sleep(10)


if __name__ == "__main__":
    main()
