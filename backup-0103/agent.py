#!/usr/bin/env python3
"""총괄 점검 1회(계획 11-1): 담당 4명이 제안(JSON)을 내고, 총괄(Opus)이 골라 실행한다. LLM 은 claude -p(헤드리스).
사용: python3 agent.py [--dry]   (--dry: 행동 도구를 실행하지 않고 무엇을 하려 했는지만 기록)"""
import sys, os, json, re, time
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


def main():
    s = state.load() or state.build(); state.save(s)
    cid = f"d{s['day']}-{time.strftime('%H%M%S')}"
    game.set_cycle(cid)
    t0 = llm.totals(); c0 = game.calls_made()
    brief = json.dumps(s, ensure_ascii=False)
    proposals = {}
    for role in ("finance", "ops", "invest", "deal"):
        r = llm.run(role, ROLE_PROMPT[role], "상태 요약:\n" + brief + "\n\n도구로 필요한 것만 확인하고 제안을 JSON 으로 내라.",
                    json_schema=policy.PROPOSAL_SCHEMA, cycle=cid, dry=DRY)
        proposals[role] = r.get("structured_output") or parse_json(r.get("result") or "")
        game.log({"type": "judgment", "role": role, "proposal": proposals[role]})

    user = ("상태 요약:\n" + brief + "\n\n담당 제안:\n" + json.dumps(proposals, ensure_ascii=False) +
            "\n\n제안 중 무엇을 할지 정하고 실행하라. 새 투자는 invest_with_gate 로만. 끝에 '결정 요약:' 한 단락과 '배운 것:' 한 줄.")
    r = llm.run("chief", SYSTEM, user, cycle=cid, dry=DRY)
    final = r.get("result") or ""
    game.log({"type": "decision", "role": "chief", "summary": final[-1500:]})

    t1 = llm.totals()
    used = {k: t1[k] - t0[k] for k in t1}
    game.log({"type": "token", "subtype": "cycle_total", "role": "all", **used,
              "valueAtStart": s.get("value"), "day": s["day"]})
    print(final[-1500:])


if __name__ == "__main__":
    main()
