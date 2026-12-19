#!/usr/bin/env python3
"""담당 상시 제안(주인 @실행 12-19): 담당 4명이 총괄을 기다리지 않고 각자 계속 돌며 제안을 큐(pq.py)에 쌓는다.
투자 실행은 하지 않는다(총괄+관문만). 루프(loop.py)가 띄우고, 루프가 사라지면 스스로 끝난다.
쉬는 간격은 게임일 기준: PROPOSE_INVEST(1) PROPOSE_OPS(3) PROPOSE_DEAL(3) PROPOSE_FINANCE(5)"""
import sys, os, json, time, threading, signal
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, llm, policy, pq
from policy import ROLE_PROMPT

EVERY = {"invest": 1, "ops": 3, "deal": 3, "finance": 5}
EVERY = {r: int(os.environ.get(f"PROPOSE_{r.upper()}", d)) for r, d in EVERY.items()}
SLIM = ("history", "strategy", "scores", "experiments", "ads", "staff")  # 재무·운영·대외에는 안 쓰는 긴 칸을 빼서 빠르고 싸게
FINANCE = os.path.join(game.HERE, "finance.json")


def view(role, s):
    """담당에게 보여 줄 상태 요약. 투자 담당은 전부 + 비용표(관문과 같은 계산)."""
    if role != "invest":
        return {k: v for k, v in s.items() if k not in SLIM or (role == "ops" and k == "staff")}
    s = dict(s)
    try:
        import strategy
        s["costTable"] = strategy.compact_costs(s.get("spendableCash") or s.get("cash") or 0)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "invest", "note": f"비용표 오류: {str(e)[:200]}"})
    return s


def finance_out(s, p):
    """재무 담당의 숫자 칸을 저장하고(총괄이 읽음), 상환 후보를 큐 제안으로 바꾼다."""
    tmp = FINANCE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"day": s["day"], **p}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FINANCE)
    return [{"action": "repay_loan", "args": {"loanId": r["loanId"], "amount": r["amount"]}, "cost": r["amount"], "urgency": "soon",
             "why": f"금리 {r['rate']} 대출 상환. {p.get('notes', '')}"[:300]} for r in p.get("repay") or []]


FOCUS = ("광산·유정", "의원·미용·성형 등 의료와 임차", "공장·농장·목장", "상점·스튜디오·그 밖의 업종")  # 한 업종에 몰리지 않게 돌아가며 본다
PARENT = os.getppid()
POLL = 10


def once(role, n):
    """담당 한 번. 성공하면 True."""
    s = state.load()
    if not s:
        return False
    cid = f"d{s['day']}-{role}-{time.strftime('%H%M%S')}"
    extra = ""
    if role == "invest":
        import estimate
        try:
            cand = estimate.candidates(s.get("spendableCash") or s.get("cash") or 0)
        except Exception as e:
            cand = [f"계산 실패 {type(e).__name__}"]
        extra = ("\n\n코드가 계산한 후보(지금 현금으로 가능, 땅값 제외, 실측·규칙표 기준 — 관문도 같은 계산을 쓴다):\n" + json.dumps(cand, ensure_ascii=False) +
                 f"\n\n이번에는 '{FOCUS[n % len(FOCUS)]}' 쪽 후보를 먼저 보고, 더 나은 다른 업종이 있으면 같이 내라. "
                 "땅과 건설은 한 사업으로 묶어 action=build 하나로 내고 args 에 x,y,type,size 와 item(또는 recipe), cost 에 땅+건물+라인 총액을 넣어라. "
                 "땅값은 quote_land 로 확인한 값만 쓴다.")
    prompt = ("상태 요약:\n" + json.dumps(view(role, s), ensure_ascii=False) +
              "\n\n네가 전에 낸 제안의 처리 결과:\n" + json.dumps(pq.history(role), ensure_ascii=False) +
              "\n\n최근 투자 실행·관문 결과:\n" + json.dumps(game.recent_results(), ensure_ascii=False) + extra +
              "\n\n막히거나 거절된 제안을 그대로 다시 내지 마라. 지금 할 만한 것만 최대 3개, 빠르게. "
              "도구로 필요한 것만 확인하고 제안을 JSON 으로 내라.")
    r = llm.run(role, ROLE_PROMPT[role], prompt, json_schema=policy.FINANCE_SCHEMA if role == "finance" else policy.PROPOSAL_SCHEMA, cycle=cid)
    p = r.get("structured_output")
    if not isinstance(p, dict):
        return False
    k = pq.add(role, s["day"], finance_out(s, p) if role == "finance" else p.get("proposals"))
    game.log({"type": "judgment", "role": role, "day": s["day"], "proposal": p, "queued": k})
    return True


def worker(role):
    n, fails = 0, 0
    while True:
        s = state.load() or {}
        start_day = s.get("day", 0)
        try:
            good = once(role, n)
        except Exception as e:
            good = False
            game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"제안 실패: {str(e)[:250]}"})
        n += 1
        fails = 0 if good else fails + 1
        if not good:
            time.sleep(min(600, 30 * 2 ** min(fails, 5)))  # 게이트웨이 장애 때 몰아치지 않게
            continue
        while True:
            s = state.load() or {}
            gone = s.get("day", 0) - start_day
            if gone >= EVERY[role] or (role == "deal" and gone >= 1 and any("안 읽은 메일" in x for x in s.get("signals") or [])):
                break  # 메일이 오면 대외 담당은 쉬지 않고 바로 본다
            time.sleep(POLL)


def main():
    game.set_cycle("proposer")
    signal.signal(signal.SIGTERM, lambda *_: (llm.kill_all(), os._exit(143)))
    for role in EVERY:
        if EVERY[role] > 0:
            threading.Thread(target=worker, args=(role,), daemon=True).start()
    while os.getppid() == PARENT:  # 루프가 죽으면 혼자 남지 않는다
        time.sleep(5)
    llm.kill_all()


if __name__ == "__main__":
    main()
