#!/usr/bin/env python3
"""총괄 점검 1회(계획 11-1): 담당들이 큐에 쌓은 제안을 총괄이 골라 바로 실행한다.
사용: python3 agent.py [--dry]   (--dry: 행동 도구를 실행하지 않고 무엇을 하려 했는지만 기록)"""
import sys, os, json, re, time, signal, fcntl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, llm, pq

DRY = "--dry" in sys.argv
if DRY:
    os.environ["AGENT_DRY"] = "1"
SYSTEM = open(os.path.join(game.HERE, "prompts", "system.md")).read()

def verdicts(text):
    """총괄 답의 '처리:' 뒤 JSON({"q3":"done","q4":"rejected: 이유"})을 읽는다. 없으면 빈 값."""
    m = re.search(r"처리\W*?(\{.*?\})", text or "", re.S)
    try:
        return json.loads(m.group(1)) if m else {}
    except Exception:
        return {}


DEPLOY_TARGET = float(os.environ.get("DEPLOY_TARGET", "0.3"))  # 선점 목표(주인 @실행 12-19 B): 15일차까지 가치의 30%를 시설·땅에
DEPLOY_BY = int(os.environ.get("DEPLOY_BY", "15"))


def deploy_status(s):
    """(투입률, 미달이면 True). 투입률 = 1 - 현금/회사 가치. 100일 넘게 남았을 때만 목표를 건다."""
    v = s.get("value") or 0
    rate = max(0.0, 1 - (s.get("cash") or 0) / v) if v else 0.0
    return rate, rate < DEPLOY_TARGET and (s.get("daysLeft") or 0) > 100


def main():
    """담당을 기다리지 않는다: 담당은 proposer.py 로 계속 돌며 큐에 쌓고, 총괄은 지금 있는 제안으로 바로 결정·실행한다."""
    s = state.load()
    if not s:
        s = state.build(); state.save(s)
    cid = f"d{s['day']}-{time.strftime('%H%M%S')}"
    game.set_cycle(cid)
    t0 = llm.totals()
    items = pq.open_items(s["day"])
    s = dict(s)
    try:  # 시설 소형 비용표(관문과 같은 코드 계산): 규칙표 대형 기준가를 소형 값으로 읽지 않게(주인 @실행 12-18)
        import strategy
        s["costTable"] = {"note": "small=소형 총비용(땅 별도, 라인 시설은 [최저,최고]), worstLoss=실험 최악 손실, fits=실험 1건 한도 안",
                          "types": strategy.compact_costs(s.get("spendableCash") or s.get("cash") or 0)}
    except Exception as e:
        game.log({"type": "evaluation", "subtype": "lesson", "role": "chief", "note": f"비용표 실패: {str(e)[:200]}"})
    try:  # 재무 담당의 최근 숫자(30일 예측·생존선·대출 여력)
        s["finance"] = json.load(open(os.path.join(game.HERE, "finance.json")))
    except Exception:
        pass
    ids = [i["id"] for i in items]
    show = [{k: i.get(k) for k in ("id", "role", "day", "action", "args", "why", "cost", "expectedDailyProfit", "urgency")} for i in items]
    none_yet = not s.get("facilities")
    rate, short = deploy_status(s)
    late = short and s["day"] - (s.get("startDay") or 0) >= DEPLOY_BY
    goal = ""
    if short:
        try:
            import estimate
            cand = estimate.candidates(s.get("spendableCash") or s.get("cash") or 0)
        except Exception as e:
            cand = [f"계산 실패 {type(e).__name__}: {e}"[:200]]
        goal = (f"\n\n선점 목표: {DEPLOY_BY}일차까지 회사 가치의 {DEPLOY_TARGET:.0%}를 시설에 투입. 지금 {s['day']}일차, 투입률 {rate:.1%}"
                + (" — 기한이 지났다. 이번 점검에서 반드시 진전시켜라." if late else ".") +
                "\n코드가 계산한 후보(지금 현금으로 가능, 땅값 제외, 실측·규칙표 기준 — 관문도 같은 계산을 쓴다):\n" + json.dumps(cand, ensure_ascii=False) +
                "\n후보와 매장지를 다시 심사해 관문을 넘는 것을 여러 건 이어서 집행하라. 땅은 싼 교외 칸부터 quote_land 로 확인하고, 매장지가 필요한 업종만 그 좌표에 짓는다. "
                "지은 뒤 농장·목장·과수원·공장은 configure_building 으로 recipe 를 정해야 돈다. 관문을 못 넘는 것을 억지로 짓지는 마라. "
                f"끝나고도 {DEPLOY_TARGET:.0%}에 못 미치면 '미달 사유:' 한 줄을 꼭 적어라.")
    user = ("상태 요약:\n" + json.dumps(s, ensure_ascii=False) +
            "\n\n제안 큐(담당들이 계속 쌓는 중, 급한 것부터):\n" + (json.dumps(show, ensure_ascii=False) if show else "아직 없음") +
            "\n\n최근 투자 실행·관문 결과(상태 요약보다 새로움, 이미 실행된 것은 다시 하지 마라):\n" + json.dumps(game.recent_results(), ensure_ascii=False) +
            ("\n\n아직 시설이 없다. 속도가 가장 중요하다. 큐에 쓸 만한 것이 없으면 기다리지 말고 state.day1 목록과 최소한의 조회로 첫 시설을 직접 골라라."
             if none_yet else "") +
            goal +
            "\n\n큐에서 가장 나은 것부터 바로 실행하라. 한 업종에 몰지 말고 전체 사업을 보고 고른다. 새 투자는 invest_with_gate 로만. "
            "땅과 건설이 함께인 사업은 땅을 산 직후 이어서 짓는다. 결정하면 오래 끌지 말고 끝내라(새 제안이 오면 다시 부른다). "
            "끝에 '결정 요약:' 한 단락, '배운 것:' 한 줄, 그리고 마지막 줄에 "
            '처리: {"q번호":"done 또는 rejected: 이유 또는 blocked: 이유"} (미룬 것은 적지 않는다).')
    final = ""
    try:
        r = llm.run("chief", SYSTEM, user, cycle=cid, dry=DRY)
        final = r.get("result") or ""
        game.log({"type": "decision", "role": "chief", "summary": final[-1500:], "mode": "첫 시설" if none_yet else "큐", "queue": ids})
        if short:
            m = re.search(r"미달 사유\W*(.+)", final)
            game.log({"type": "evaluation", "subtype": "deploy", "role": "chief", "day": s["day"], "rate": round(rate, 3), "target": DEPLOY_TARGET,
                      "late": late, "note": "미달 사유: " + (m.group(1)[:400] if m else "총괄이 적지 않음")})
        m = re.search(r"배운 것\W*(.+)", final)
        if m and not DRY:
            import strategy
            strategy.add_lesson(m.group(1).strip(" *"))  # 신사업 메모 교훈 칸에 쌓아 다음 점검에 다시 읽힘
    finally:
        if not DRY:
            pq.finish(ids, verdicts(final))

    t1 = llm.totals()
    used = {k: t1[k] - t0[k] for k in t1}
    game.log({"type": "token", "subtype": "cycle_total", "role": "chief", **used,
              "valueAtStart": s.get("value"), "day": s["day"], "queued": len(ids)})
    print(final[-1500:])


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: (llm.kill_all(), os._exit(143)))
    lock = open(os.path.join(game.HERE, "agent.lock"), "w")
    try:  # 총괄 점검은 한 번에 하나(루프가 재시작돼도 겹치지 않게)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("이미 도는 점검이 있음"); sys.exit(0)
    main()
