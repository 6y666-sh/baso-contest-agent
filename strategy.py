#!/usr/bin/env python3
"""신사업 부서 1회(주인 @실행 12-18): 빈 시장 스캔(LLM 0) → 신사업 담당(Sonnet, 제안만)이 전략 메모 strategy.json 을 고쳐 쓴다.
loop.py 가 시작 직후 1번, 이후 15게임일(실제 약 30분)마다 또는 신호(실험 판정·큰 사건) 때 뒤에서 띄운다(루프를 막지 않음).
총괄·투자 담당은 매 점검 state.strategy 로 메모를 읽고, 총괄의 '배운 것'은 메모 lessons 에 쌓인다(agent.py).
사용: python3 strategy.py [--dry]"""
import sys, os, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, llm, policy, market_scan

DRY = "--dry" in sys.argv
MEMO = os.path.join(game.HERE, "strategy.json")
PID = os.path.join(game.HERE, "strategy.pid")


def load_memo():
    try:
        return json.load(open(MEMO))
    except Exception:
        return {}


def main():
    if os.path.exists(PID):
        try:
            os.kill(int(open(PID).read()), 0)
            print("신사업 부서가 이미 돌고 있음"); return
        except Exception:
            pass
    open(PID, "w").write(str(os.getpid()))
    try:
        t0 = time.time()
        scan = market_scan.main()
        s = state.load() or {}
        memo = load_memo()
        game.set_cycle(f"d{s.get('day')}-strategy")
        brief = {k: s.get(k) for k in ("day", "daysLeft", "phase", "cash", "value", "rank", "monthlyFixed", "cash30dForecast",
                                       "facilities", "loans", "grade", "newRates", "signals", "experiments", "competitors")}
        user = ("회사 상태:\n" + json.dumps(brief, ensure_ascii=False) +
                "\n\n빈 시장 스캔(scan):\n" + json.dumps({k: scan[k] for k in ("emptyIndustries", "shortItems")}, ensure_ascii=False) +
                "\n\n이전 전략 메모:\n" + json.dumps(memo, ensure_ascii=False) +
                "\n\n필요한 것만 도구로 확인하고(최근 사건, 60일 시세, 인력, 규칙) 새 전략 메모를 JSON 으로 내라. "
                "실험안은 소형만(1건 한도 = 현금 5%와 소형 최저 건물비 중 큰 값, 합계 현금 15%), 시세 0.85배 이상, 남은 일수가 90일 미만이면 실험안은 비운다.")
        r = llm.run("strategy", policy.ROLE_PROMPT["strategy"], user, policy.STRATEGY_SCHEMA, f"d{s.get('day')}-strategy", DRY)
        out = r.get("structured_output") or {}
        if not out:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "strategy", "note": f"메모 생성 실패: {str(r.get('result'))[:200]}"})
            return
        # 총괄이 그 사이 쌓은 교훈이 지워지지 않게 합친다
        old = load_memo().get("lessons") or []
        out["lessons"] = list(dict.fromkeys((out.get("lessons") or []) + [x for x in old if x not in (out.get("lessons") or [])]))[-10:]
        out["updatedDay"] = s.get("day")
        out["seconds"] = round(time.time() - t0)
        if not DRY:
            tmp = MEMO + ".tmp"; json.dump(out, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, MEMO)
        game.log({"type": "judgment", "role": "strategy", "memo": out, "dry": DRY})
        print(json.dumps(out, ensure_ascii=False, indent=1)[:3000])
    finally:
        try:
            os.remove(PID)
        except Exception:
            pass


def add_lesson(text):
    """총괄의 '배운 것:' 한 줄을 메모 교훈 칸에 쌓는다(최근 10개)."""
    if not text:
        return
    m = load_memo()
    les = [x for x in (m.get("lessons") or []) if x != text] + [text[:200]]
    m["lessons"] = les[-10:]
    tmp = MEMO + ".tmp"; json.dump(m, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, MEMO)


if __name__ == "__main__":
    main()
