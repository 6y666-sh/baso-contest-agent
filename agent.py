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
    """할 일이 있는 담당만(토큰 절약). 운영은 스크립트로 내림(주인 @실행 12-18), 메일 응답은 대외 단독 실행(--deal-only)."""
    sig = " ".join(s.get("signals") or [])
    need = []
    if s.get("phase") != "현금화" or "손절" in sig:
        need.append("invest")
    if s.get("loans") or "현금" in sig or "월 정산" in sig or s.get("phase") == "현금화":
        need.append("finance")
    if s.get("cycleNo", 0) % 4 == 0:  # 협업 제안은 4번에 한 번은 먼저 찾아본다
        need.append("deal")
    return need


PENDING = os.path.join(game.HERE, "pending_deal.json")


def deal_only():
    """메일 신호 때: 대외 담당만 부르고 제안을 pending_deal.json 에 남긴다. 실행할 제안이 있으면 state 가 '대외 제안 대기' 신호로 총괄을 깨운다."""
    s = state.load() or state.build()
    cid = f"d{s['day']}-deal-{time.strftime('%H%M%S')}"
    game.set_cycle(cid)
    r = llm.run("deal", ROLE_PROMPT["deal"], "상태 요약:\n" + json.dumps(s, ensure_ascii=False) + "\n\n받은 메일·계약 제안을 읽고 제안을 JSON 으로 내라.",
                policy.PROPOSAL_SCHEMA, cid, DRY)
    p = r.get("structured_output") or parse_json(r.get("result") or "")
    game.log({"type": "judgment", "role": "deal", "proposal": p, "mode": "deal-only"})
    if not DRY and (p.get("proposals") if isinstance(p, dict) else None):
        json.dump({"day": s["day"], "proposals": p["proposals"]}, open(PENDING, "w"), ensure_ascii=False, indent=1)
    print(json.dumps(p, ensure_ascii=False)[:1500])


def main():
    if "--deal-only" in sys.argv:
        return deal_only()
    s = state.load() or state.build()
    s["cycleNo"] = s.get("cycleNo", 0) + 1
    state.save(s)
    cid = f"d{s['day']}-{time.strftime('%H%M%S')}"
    game.set_cycle(cid)
    t0 = llm.totals()
    try:  # 시설 소형 비용표(관문과 같은 코드 계산): 규칙표 기준가(대형 기준)를 직접 읽지 않게(주인 @실행 12-18)
        import strategy as _sg
        s["costTable"] = {"note": "small=소형 총비용(땅 별도, 라인 시설은 [최저,최고]), worstLoss=실험 최악 손실, fits=실험 1건 한도(현금 15%) 안. "
                                  "get_rules buildings.cost 는 대형 기준가라 그대로 쓰지 말 것",
                          "types": _sg.compact_costs(s.get("spendableCash") or s.get("cash") or 0)}
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "chief", "note": f"비용표 실패: {str(e)[:200]}"})
    brief = json.dumps(s, ensure_ascii=False)
    proposals = {}

    fast = s.get("phase") == "선점"
    if fast:
        roles = ["invest", "finance"]  # 첫 단계: 기회(투자)와 돈(재무)만, 동시에
        ask = ("첫 단계다. 속도가 중요하다. state.day1(시장 스캔: 빈 매장지·의료 공백·인력)과 state.strategy(신사업 메모)를 보고, 관문(회수 포함)을 넘을 후보를 "
               "monthlyProfit·profitBasis 와 함께 score 높은 순으로 최대 5개만 짧게 JSON 으로 내라.")
    else:
        roles = roles_needed(s)
        ask = "도구로 필요한 것만 확인하고 JSON 으로 내라."
    schema = {r: (policy.FINANCE_SCHEMA if r == "finance" else policy.PROPOSAL_SCHEMA) for r in roles}
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {role: ex.submit(llm.run, role, ROLE_PROMPT[role], "상태 요약:\n" + brief + "\n\n" + ask, schema[role], cid, DRY)
                for role in roles}
        for role, f in futs.items():
            try:
                r = f.result()
            except Exception as e:
                r = {"result": f"담당 실패: {str(e)[:200]}"}
            proposals[role] = r.get("structured_output") or parse_json(r.get("result") or "")
            game.log({"type": "judgment", "role": role, "proposal": proposals[role]})
    try:  # 메일 때 대외 담당이 남긴 제안
        pend = json.load(open(PENDING))
        proposals["deal(메일 응답)"] = pend
        if not DRY:
            os.remove(PENDING)
    except Exception:
        pass
    user = ("상태 요약:\n" + brief + "\n\n담당 제안(이번에 부른 담당: " + ", ".join(roles) + "):\n" + json.dumps(proposals, ensure_ascii=False) +
            "\n\n너는 결정만 한다. 필요한 것만 조회하고, 새 투자는 gate_check 로 관문을 시험해 본 뒤 통과한 것만 decisions 에 tool=invest_with_gate 로 넣어라. 광고는 ad_check 로 시험해 통과한 것만 tool=ad_with_gate 로. "
            "원칙(관문·회수·score 순·희소성)으로 고르고, 큰 후보가 없으면 작은 후보, 그것도 없으면 고금리 상환(repay_loan)·현금 보유. "
            "실행기가 decisions 를 순서대로 실행한다." + (" 첫 단계라 속도가 중요하다: 확인은 최소로." if fast else ""))
    r = llm.run("chief", SYSTEM, user, policy.CHIEF_SCHEMA, cycle=cid, dry=DRY)
    dec = r.get("structured_output") or parse_json(r.get("result") or "")
    import executor
    done = executor.run(dec.get("decisions") or [], cid)
    game.log({"type": "decision", "role": "chief", "day": s["day"], "summary": str(dec.get("summary"))[:1500], "decisions": dec.get("decisions"), "followUps": dec.get("followUps"),
              "executed": done, "rolesCalled": roles})
    try:  # 미뤄 둔 일(주인 @실행 12-18): 그날이 오면 신호로 다시 올라옴
        import memory
        memory.add_followups(dec.get("followUps"), s["day"], dry=DRY)
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "chief", "note": f"미뤄 둔 일 기록 실패: {str(e)[:150]}"})
    if dec.get("lesson") and not DRY:
        try:
            import strategy
            strategy.add_lesson(dec["lesson"])  # 신사업 메모 교훈 칸에 쌓아 다음 점검에 다시 읽힘
        except Exception:
            pass
    s2 = state.load() or s
    s2["lastExecution"] = [{k: x[k] for k in ("tool", "ok", "result")} for x in done][-8:]
    state.save(s2)

    t1 = llm.totals()
    used = {k: t1[k] - t0[k] for k in t1}
    game.log({"type": "token", "subtype": "cycle_total", "role": "all", **used,
              "valueAtStart": s.get("value"), "day": s["day"], "rolesCalled": roles})
    print(json.dumps({"summary": dec.get("summary"), "executed": done}, ensure_ascii=False)[:2000])


def _locked_main():
    """총괄 점검은 한 번에 하나(루프가 재시작돼도 겹치지 않게)."""
    pid = os.path.join(game.HERE, "agent-deal.pid" if "--deal-only" in sys.argv else "agent.pid")
    if os.path.exists(pid):
        try:
            os.kill(int(open(pid).read()), 0)
            print("이미 도는 점검이 있음"); return
        except Exception:
            pass
    open(pid, "w").write(str(os.getpid()))
    try:
        main()
    finally:
        try:
            os.remove(pid)
        except Exception:
            pass


if __name__ == "__main__":
    _locked_main()
