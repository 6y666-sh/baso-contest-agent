#!/usr/bin/env python3
"""총괄 점검 1회(계획 11-1): 담당 4명이 제안(JSON)을 내고, 총괄(Opus)이 골라 실행한다. LLM 은 claude -p(헤드리스).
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


def _roles(roles, brief, cid):
    """담당 제안을 동시에(병렬) 받는다. 예전엔 재무→운영→투자→대외를 하나씩 2~3분씩 기다렸다."""
    out = {}
    with ThreadPoolExecutor(max_workers=len(roles)) as ex:
        futs = {role: ex.submit(llm.run, role, ROLE_PROMPT[role], "상태 요약:\n" + brief + "\n\n도구로 필요한 것만 확인하고 제안을 JSON 으로 내라.",
                                policy.PROPOSAL_SCHEMA, cid, DRY) for role in roles}
        for role, f in futs.items():
            try:
                r = f.result()
                out[role] = r.get("structured_output") or parse_json(r.get("result") or "")
            except Exception as e:
                out[role] = {"error": f"담당 실패: {str(e)[:200]}"}
            game.log({"type": "judgment", "role": role, "proposal": out[role]})
    return out


def main():
    s = state.load() or state.build(); state.save(s)
    cid = f"d{s['day']}-{time.strftime('%H%M%S')}"
    game.set_cycle(cid)
    t0 = llm.totals(); c0 = game.calls_made()
    brief = json.dumps(s, ensure_ascii=False)
    roles = ("finance", "ops", "invest", "deal")
    fast = s.get("phase") == "선점"
    if fast:
        # 선점 단계(주인 @실행 12-19): 총괄이 담당 제안을 기다리지 않고 먼저 첫 시설을 정해 실행한다.
        # 담당 제안은 총괄과 동시에 뒤에서 받아 state 의 lastProposals 로 남기고, 다음 점검에서 쓴다.
        pool = ThreadPoolExecutor(max_workers=1)
        bg = pool.submit(_roles, roles, brief, cid)
        prev = s.get("lastProposals") or {}
        user = ("상태 요약:\n" + brief +
                ("\n\n지난 점검 담당 제안:\n" + json.dumps(prev, ensure_ascii=False) if prev else "") +
                "\n\n선점 단계다. 속도가 가장 중요하다. 담당 제안을 기다리지 말고 너 혼자 정한다. "
                "state.day1(첫날 스캔: 빈 매장지·의료 공백·인력)이 있으면 그 목록부터, 없으면 필요한 조회만 최소로 해서 "
                "관문을 넘을 첫 시설(경쟁이 몰리기 전에 잡을 자리)을 골라 invest_with_gate 로 바로 실행하라. 확인 조회는 최소로. "
                "끝에 '결정 요약:' 한 단락과 '배운 것:' 한 줄.")
        r = llm.run("chief", SYSTEM, user, cycle=cid, dry=DRY)
        final = r.get("result") or ""
        game.log({"type": "decision", "role": "chief", "summary": final[-1500:], "mode": "선점-총괄 먼저"})
        try:
            proposals = bg.result(timeout=600)
            s2 = state.load() or s
            s2["lastProposals"] = proposals
            state.save(s2)
        except Exception as e:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "chief", "note": f"뒤에서 받은 담당 제안 실패: {str(e)[:200]}"})
        pool.shutdown(wait=False)
    else:
        proposals = _roles(roles, brief, cid)
        user = ("상태 요약:\n" + brief + "\n\n담당 제안:\n" + json.dumps(proposals, ensure_ascii=False) +
                "\n\n제안 중 무엇을 할지 정하고 실행하라. 새 투자는 invest_with_gate 로만. 끝에 '결정 요약:' 한 단락과 '배운 것:' 한 줄.")
        r = llm.run("chief", SYSTEM, user, cycle=cid, dry=DRY)
        final = r.get("result") or ""
        game.log({"type": "decision", "role": "chief", "summary": final[-1500:]})

    t1 = llm.totals()
    used = {k: t1[k] - t0[k] for k in t1}
    game.log({"type": "token", "subtype": "cycle_total", "role": "all", **used,
              "valueAtStart": s.get("value"), "day": s["day"], "mode": "선점" if fast else "일반"})
    print(final[-1500:])


if __name__ == "__main__":
    main()
