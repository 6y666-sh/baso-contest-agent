#!/usr/bin/env python3
"""총괄 점검 1회(계획 11-1): 담당들이 제안(JSON)을 내고, 총괄(Opus)이 골라 실행한다. LLM 은 claude -p(헤드리스).
속도(주인 @실행 12-18): 대본·모방 없이 원칙으로 스스로 판단하되 빠르게.
- 첫 단계(시작 3게임일)는 투자·재무 담당만 동시에 짧은 프롬프트로 부르고, 총괄이 스캔 결과와 원칙으로 고른다.
- 그 밖엔 필요한 담당만 동시에 부른다(할 일 없는 담당은 쉼 → 토큰 절약).
사용: python3 agent.py [--dry]   (--dry: 행동 도구를 실행하지 않고 무엇을 하려 했는지만 기록)"""
import sys, os, json, re, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, llm, policy
from policy import ROLE_PROMPT

DRY = "--dry" in sys.argv
if DRY:
    os.environ["AGENT_DRY"] = "1"
SYSTEM = open(os.path.join(game.HERE, "prompts", "system.md")).read()


def parse_json(t):
    m = re.search(r"\{.*\}", t, re.S)
    try:
        return json.loads(m.group(0)) if m else {"raw": t[:500]}
    except Exception:
        return {"raw": t[:500]}


def roles_needed(s):
    """할 일이 있는 담당만(토큰 절약). 투자는 건설 가능한 단계면 늘, 나머지는 신호가 있을 때."""
    sig = " ".join(s.get("signals") or [])
    need = []
    if s.get("phase") != "현금화" or "손절" in sig:
        need.append("invest")
    if s.get("loans") or "현금" in sig or "월 정산" in sig or s.get("phase") == "현금화":
        need.append("finance")
    if any(k in sig for k in ("자동 작업", "체결률", "적자", "손절")) or s.get("cycleNo", 0) % 3 == 0:
        need.append("ops")
    if "메일" in sig or s.get("cycleNo", 0) % 4 == 0:  # 협업 제안은 4번에 한 번은 먼저 찾아본다
        need.append("deal")
    return need


def main():
    s = state.load() or state.build()
    s["cycleNo"] = s.get("cycleNo", 0) + 1
    state.save(s)
    cid = f"d{s['day']}-{time.strftime('%H%M%S')}"
    game.set_cycle(cid)
    t0 = llm.totals()
    brief = json.dumps(s, ensure_ascii=False)
    proposals = {}

    fast = s.get("phase") == "선점"
    if fast:
        roles = ["invest", "finance"]  # 첫 단계: 기회(투자)와 돈(재무)만, 동시에
        ask = ("첫 단계다. 속도가 중요하다. state.day1(시장 스캔: 빈 매장지·의료 공백·인력)을 보고, 관문(회수 포함)을 넘을 후보를 "
               "monthlyProfit·profitBasis 와 함께 score 높은 순으로 최대 5개만 짧게 JSON 으로 내라.")
    else:
        roles = roles_needed(s)
        ask = "도구로 필요한 것만 확인하고 제안을 JSON 으로 내라."
    if True:  # 부를 담당이 없어도 총괄은 상태만 보고 판단
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {role: ex.submit(llm.run, role, ROLE_PROMPT[role],
                                    "상태 요약:\n" + brief + "\n\n" + ask,
                                    policy.PROPOSAL_SCHEMA, cid, DRY) for role in roles}
            for role, f in futs.items():
                try:
                    r = f.result()
                except Exception as e:
                    r = {"result": f"담당 실패: {str(e)[:200]}"}
                proposals[role] = r.get("structured_output") or parse_json(r.get("result") or "")
                game.log({"type": "judgment", "role": role, "proposal": proposals[role]})
        user = ("상태 요약:\n" + brief + "\n\n담당 제안(이번에 부른 담당: " + ", ".join(roles) + "):\n" + json.dumps(proposals, ensure_ascii=False) +
                "\n\n제안 중 무엇을 할지 원칙(관문·회수·score 순·희소성)으로 정하고 바로 실행하라." + (" 첫 단계라 속도가 중요하다: 확인은 최소로." if fast else "") + " 새 투자는 invest_with_gate 로만. 큰 후보가 없으면 작은 후보, 그것도 없으면 고금리 상환·현금 보유. 끝에 '결정 요약:' 한 단락과 '배운 것:' 한 줄.")

    r = llm.run("chief", SYSTEM, user, cycle=cid, dry=DRY)
    final = r.get("result") or ""
    game.log({"type": "decision", "role": "chief", "summary": final[-1500:], "rolesCalled": roles})
    m = re.search(r"배운 것\s*[:：]\s*(.+)", final)
    if m and not DRY:
        try:
            import strategy
            strategy.add_lesson(m.group(1).strip().splitlines()[0])  # 신사업 메모 교훈 칸에 쌓아 다음 점검에 다시 읽힘
        except Exception:
            pass

    t1 = llm.totals()
    used = {k: t1[k] - t0[k] for k in t1}
    game.log({"type": "token", "subtype": "cycle_total", "role": "all", **used,
              "valueAtStart": s.get("value"), "day": s["day"], "rolesCalled": roles})
    print(final[-1500:])


if __name__ == "__main__":
    main()
