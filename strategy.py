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


# 업종 -> 인력 직군(우리 시설 crew.job 실측으로 덮어씀, 없으면 이 표)
JOB_OF = {"mine": "mining", "oilwell": "mining", "farm": "primary", "ranch": "primary", "orchard": "primary", "lumber": "primary",
          "factory": "production", "warehouse": "production", "shop": "retail", "retail": "retail", "mall": "retail",
          "studio": "dev", "ailab": "ai", "datacenter": "ai", "internet": "ai", "fab": "semi", "lab": "ai",
          "clinic": "doctor", "beauty_clinic": "doctor", "plastic_surgery": "doctor", "hospital": "specialist",
          "cancer_center": "specialist", "newspaper": "media", "radio": "media", "tv": "media", "port": "transport",
          "station": "transport"}
LABOR_QUEUE_MAX = 50  # gate.py 인력 문턱과 같은 값


def labor_view():
    """직군별 인력 상태(gate 1번과 같은 기준): blocked = 실업 2% 미만 & 미충원 50 초과, tight = 실업 2% 미만, open = 그 밖."""
    jobs = game.raw_call("get_labor_market").get("jobs") or {}
    job_of = dict(JOB_OF)
    for b in game.raw_call("get_economy").get("buildings") or []:
        j = (b.get("crew") or {}).get("job")
        if j and b.get("type"):
            job_of[b["type"]] = j
    st = {}
    for k, v in jobs.items():
        u, unf = v.get("unemployment", 0), v.get("unfilled", 0)
        st[k] = {"unemployment": u, "unfilled": unf,
                 "status": "blocked" if (u < 2 and unf > LABOR_QUEUE_MAX) else ("tight" if u < 2 else "open")}
    return job_of, st


def filter_scan(scan, job_of, st):
    """인력 관문에 막힐 업종을 미리 빼서 LLM 에 넘긴다(주인 @실행 12-18). 빠진 것은 blockedByLabor 로 이름만."""
    def lab(ft):
        j = job_of.get(ft)
        return j, (st.get(j) or {}).get("status", "unknown")
    blocked, empty, short = [], [], []
    for e in scan.get("emptyIndustries") or []:
        j, s = lab(e["type"])
        if s == "blocked":
            blocked.append(f'{e["type"]}({j})')
        else:
            empty.append({**e, "job": j, "labor": s})
    for it in scan.get("shortItems") or []:
        mk = []
        for m in it.get("makers") or []:
            j, s = lab(m.get("facility"))
            if s == "blocked":
                blocked.append(f'{m.get("facility")}({j}) for {it["item"]}')
            else:
                mk.append({**m, "job": j, "labor": s})
        if mk:
            short.append({**it, "makers": mk})
    return {"emptyIndustries": empty, "shortItems": short, "blockedByLabor": sorted(set(blocked))}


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
        job_of, lstat = labor_view()
        fscan = filter_scan(scan, job_of, lstat)
        game.log({"type": "observation", "role": "strategy", "laborPrefilter": fscan["blockedByLabor"],
                  "kept": [e["type"] for e in fscan["emptyIndustries"]] + [i["item"] for i in fscan["shortItems"]], "llmTokens": 0})
        brief = {k: s.get(k) for k in ("day", "daysLeft", "phase", "cash", "value", "rank", "monthlyFixed", "cash30dForecast",
                                       "facilities", "loans", "grade", "newRates", "signals", "experiments", "competitors")}
        user = ("회사 상태:\n" + json.dumps(brief, ensure_ascii=False) +
                "\n\n빈 시장 스캔(scan, 인력 관문에 막힐 업종은 미리 뺌):\n" + json.dumps(fscan, ensure_ascii=False) +
                "\n\n직군별 인력(labor, gate 1번 기준 blocked=실업 2% 미만이고 미충원 50 초과):\n" + json.dumps(lstat, ensure_ascii=False) +
                "\n\n이전 전략 메모:\n" + json.dumps(memo, ensure_ascii=False) +
                "\n\n필요한 것만 도구로 확인하고(최근 사건, 60일 시세, 인력, 규칙) 새 전략 메모를 JSON 으로 내라. "
                "남은 후보(emptyIndustries·shortItems) 중 2~3개는 꼭 도구로 숫자를 확인한다: get_rules 건물·라인 비용(소형 총비용), get_market 60일 시세나 수요 근거, "
                "get_labor_market 필요 직군. 확인한 결과는 checkedCandidates 에 후보마다 비용·수요 근거·판정(실험안|보류|불가)·이유를 적는다. 확인 없이 '현금 보유'로 끝내지 않는다. "
                "blockedByLabor 업종과 labor 가 blocked 인 직군이 필요한 사업은 실험안에 넣지 않는다(관문 1번에 막힘). tight 직군은 필요 인원이 (50-미충원) 이하일 때만. "
                "실험안은 소형만(1건 한도 = 현금 5%와 소형 최저 건물비 중 큰 값, 합계 현금 15%), 시세 0.85배 이상, 남은 일수가 90일 미만이면 실험안은 비운다.")
        r = llm.run("strategy", policy.ROLE_PROMPT["strategy"], user, policy.STRATEGY_SCHEMA, f"d{s.get('day')}-strategy", DRY)
        out = r.get("structured_output") or {}
        if not out:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "strategy", "note": f"메모 생성 실패: {str(r.get('result'))[:200]}"})
            return
        n_left = len(fscan["emptyIndustries"]) + len(fscan["shortItems"])
        if n_left and len(out.get("checkedCandidates") or []) < min(2, n_left):
            game.log({"type": "evaluation", "subtype": "lesson", "role": "strategy",
                      "note": f"신사업 부서가 남은 후보 {n_left}개 중 {len(out.get('checkedCandidates') or [])}개만 확인함(2개 이상 필요)"})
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
