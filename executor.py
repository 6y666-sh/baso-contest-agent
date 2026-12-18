#!/usr/bin/env python3
"""실행기(주인 @실행 12-18, 총괄 부담 줄이기): 총괄은 결정(JSON)만 내고, 실행은 여기서 순서대로 한다.
- 투자(invest_with_gate)는 관문(gate.py)을 거쳐서만, 다른 행동은 game.call(하드 규칙·4단계 확인)로.
- 화이트리스트 밖·조회 도구·모르는 도구는 실행하지 않고 기록만.
- --dry(AGENT_DRY=1)면 아무것도 실행하지 않고 무엇을 하려 했는지만 기록."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, policy

DRY = os.environ.get("AGENT_DRY") == "1"
EXTRA_ACT = {"apply_subsidy", "post_export", "set_delivery", "survey_facility", "survey_block"}  # ON_DEMAND 중 행동


def run(decisions, cycle=None):
    out = []
    for i, d in enumerate(decisions or []):
        tool, args, why = d.get("tool"), d.get("args") or {}, d.get("why", "")
        try:
            if tool == "invest_with_gate":
                r = game.invest_with_gate(args, dry=DRY)
            elif tool == "judge_experiment":
                r = policy.judge_experiment(args)
            elif tool in game.GATED:
                r = {"error": f"{tool} 는 invest_with_gate 로만"}
            elif tool in game.ALL_ACT or tool in EXTRA_ACT:
                if DRY:
                    r = {"dry": True}
                else:
                    r = game.call(tool, args, role="executor")
            else:
                r = {"error": f"{tool} 는 실행기가 다루지 않음(조회는 총괄이 직접)"}
        except Exception as e:
            r = {"error": f"실행 오류: {str(e)[:200]}"}
        ok = not (isinstance(r, dict) and ("error" in r or r.get("passed") is False))
        rec = {"i": i, "tool": tool, "ok": ok, "why": why[:200], "result": str(r)[:300]}
        out.append(rec)
        game.log({"type": "decision", "role": "executor", "tool": tool, "args": args, "ok": ok, "why": why[:300],
                  "result": str(r)[:400], "dry": DRY, "llmTokens": 0})
    return out


if __name__ == "__main__":
    print(json.dumps(run(json.loads(sys.argv[1])), ensure_ascii=False, indent=1))
