#!/usr/bin/env python3
"""총괄 점검 1회(계획 11-1): 담당들이 제안(JSON)을 내고, 총괄(Opus)이 골라 실행한다. LLM 은 claude -p(헤드리스).
속도(주인 @실행 12-18, 초반 선점 집중):
- 선점 단계(시작 3게임일)는 담당 없이 총괄이 첫날 스캔 목록으로 바로 움직인다.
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

    if s.get("phase") == "선점" and s.get("day1"):
        roles = []  # 선점은 속도가 전부: 담당 없이 총괄이 바로
        user = ("상태 요약:\n" + brief + "\n\n지금은 선점 단계다. 속도가 가장 중요하다. 선점 대본이 이미 매장지를 처리했다(state.preempt: 지은 곳·시험 결과·hospitalOk·남은 예산). "
                "남은 일: 1) hospitalOk 면 암병원 중형(cancer_center) 조건(경쟁 병원 1곳 이하, 짓고도 30일 현금 예측 유지) 확인 뒤 invest_with_gate. "
                "2) state.day1 에서 대본이 안 잡은 자리 중 관문 넘을 것. 3) 큰 후보가 없으면 작은 후보(의원 임차 등)를 월 순이익순으로, 그것도 없으면 고금리 상환·현금 보유. "
                "한 자리가 막히면 사유만 읽고 다음으로. 설명은 최소로. 끝에 '결정 요약:' 한 단락과 '배운 것:' 한 줄.")
    else:
        roles = roles_needed(s)
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {role: ex.submit(llm.run, role, ROLE_PROMPT[role],
                                    "상태 요약:\n" + brief + "\n\n도구로 필요한 것만 확인하고 제안을 JSON 으로 내라.",
                                    policy.PROPOSAL_SCHEMA, cid, DRY) for role in roles}
            for role, f in futs.items():
                try:
                    r = f.result()
                except Exception as e:
                    r = {"result": f"담당 실패: {str(e)[:200]}"}
                proposals[role] = r.get("structured_output") or parse_json(r.get("result") or "")
                game.log({"type": "judgment", "role": role, "proposal": proposals[role]})
        user = ("상태 요약:\n" + brief + "\n\n담당 제안(이번에 부른 담당: " + ", ".join(roles) + "):\n" + json.dumps(proposals, ensure_ascii=False) +
                "\n\n제안 중 무엇을 할지 정하고 실행하라. 새 투자는 invest_with_gate 로만. 끝에 '결정 요약:' 한 단락과 '배운 것:' 한 줄.")

    r = llm.run("chief", SYSTEM, user, cycle=cid, dry=DRY)
    final = r.get("result") or ""
    game.log({"type": "decision", "role": "chief", "summary": final[-1500:], "rolesCalled": roles})

    t1 = llm.totals()
    used = {k: t1[k] - t0[k] for k in t1}
    game.log({"type": "token", "subtype": "cycle_total", "role": "all", **used,
              "valueAtStart": s.get("value"), "day": s["day"], "rolesCalled": roles})
    print(final[-1500:])


if __name__ == "__main__":
    main()
