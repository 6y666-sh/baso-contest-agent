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


def running():
    """이미 도는 신사업 부서가 있나(죽고 남은 pid 파일은 무시)."""
    try:
        os.kill(int(open(PID).read()), 0)
        return True
    except Exception:
        return False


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


def labor_surplus(job_of, st, scan):
    """인력 남는 직군 → 그 직군 시설 목록(분석 스레드 절차, 주인 @실행 12-18). 실업률 높은 순, 플레이어 회사 수 같이."""
    players = scan.get("playerIndustries") or {}
    out = []
    for j, v in sorted(st.items(), key=lambda kv: -kv[1]["unemployment"]):
        if v["status"] != "open":
            continue
        fac = [{"type": t, "playerCompanies": (players.get(t) or {}).get("companies", 0)} for t, jj in job_of.items() if jj == j]
        if j == "transport":  # 트럭 운송은 시설이 아니라 트럭(buy_truck)+거점 창고
            fac.append({"type": "truck(buy_truck, 거점 물류창고 필요)", "playerCompanies": None})
        if fac:
            out.append({"job": j, "unemployment": v["unemployment"], "facilities": fac})
    return out


def cost_table(types, cash):
    """후보 시설의 소형 총비용·실험 최악 손실을 관문(gate.py)과 같은 코드로 계산(주인 @실행 12-18: LLM 이 어림하지 않게).
    땅값은 빼고(자리마다 다름, 보통 수만 달러), 라인 시설은 라인별 값의 최저~최고."""
    import gate
    rules = game.raw_call("get_rules")
    names = {k: (v or {}).get("name") for k, v in rules["buildings"].items()}
    lim = gate.EXP_LOSS_EACH * cash
    out = {}
    for t in sorted(set(types)):
        if t not in rules["buildings"]:
            continue
        base = {"tool": "build", "args": {"type": t, "size": "small"}, "land": 0, "experiment": {"testDays": 20}}
        vals = []
        tot, note, block = gate.total_cost(base, rules)
        if block and t in gate.LINE_TYPES:
            for ln in (rules["facilities"].get(t, {}).get("lines") or {}):
                tt, nn, bb = gate.total_cost(dict(base, line=ln), rules)
                if not bb:
                    vals.append((tt, ln))
        elif not block:
            vals.append((tot, None))
        if not vals:
            out[t] = {"name": names.get(t), "note": note}
            continue
        rows = []
        for tt, ln in vals:
            w, wn = gate.exp_worst_loss(base, tt, rules, base["experiment"])
            rows.append({"line": ln, "smallTotal": round(tt), "worstLoss": round(w), "fitsExperiment": w <= lim})
        rows.sort(key=lambda r: r["smallTotal"])
        out[t] = {"name": names.get(t), "experimentLossLimit": round(lim),
                  "options": rows if len(rows) <= 4 else rows[:2] + rows[-2:]}
    return out


def compact_costs(cash):
    """총괄·투자 담당용 모든 시설 소형 비용표(관문 코드 계산, 주인 @실행 12-18: 규칙표 기준가를 직접 읽어 10배로 오판한 사례).
    {type: {"small": 총비용 또는 [최저, 최고], "worstLoss": 실험 최악 손실(최저), "fits": 실험 한도 안}}"""
    rules = game.raw_call("get_rules")
    tab = cost_table(list(rules["buildings"].keys()), cash)
    out = {}
    for t, v in tab.items():
        o = v.get("options")
        if not o:
            continue
        lo, hi = o[0]["smallTotal"], o[-1]["smallTotal"]
        out[t] = {"small": lo if lo == hi else [lo, hi], "worstLoss": o[0]["worstLoss"], "fits": o[0]["fitsExperiment"]}
    return out


def fix_costs(out, table):
    """메모 checkedCandidates 의 costEst 를 표 값으로 맞춘다(어긋나면 교훈 로그)."""
    for c in out.get("checkedCandidates") or []:
        txt = str(c.get("candidate", ""))
        hit = next((t for t, v in table.items() if t in txt or (v.get("name") and v["name"] in txt)), None)
        if not hit or not table[hit].get("options"):
            continue
        o = table[hit]["options"][0]
        est = c.get("costEst") or 0
        if est and abs(est - o["smallTotal"]) > 0.2 * o["smallTotal"]:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "strategy",
                      "note": f"신사업 부서 비용 어림 {est:,.0f} != 관문 계산 {o['smallTotal']:,.0f}({hit} 소형) — 표 값으로 고침"})
        c["costEst"] = o["smallTotal"]
        c["why"] = (str(c.get("why") or "") + f" [관문 계산: 소형 총비용 {o['smallTotal']:,.0f}(땅 별도), 최악 손실 {o['worstLoss']:,.0f}, 실험 한도 {table[hit]['experimentLossLimit']:,.0f}]")[:600]
    return out


def enforce(out, table, job_of, lstat, cash):
    """근거 없음은 거절 사유가 아니다(주인 @실행 12-18): 월 이익 추정 > 0, 최악 손실이 1건 한도 안, 인력 관문 통과,
    허점·기술 문턱 사유가 아니면 hold/no 라도 실험안으로 바꾼다. 진행 중 실험 최악 손실 합계 25% 안에서만."""
    import gate
    room = gate.EXP_LOSS_ALL * cash - gate.exp_exposure()
    ideas = out.setdefault("experimentIdeas", [])
    for c in out.get("checkedCandidates") or []:
        if c.get("verdict") == "experiment":
            continue
        t = c.get("facilityType")
        row = ((table.get(t) or {}).get("options") or [None])[0]
        # 계산식: 월 이익 = 매출 - 운영비. 적자로 거절하려면 계산식과 출처(우리·경쟁 실측·규칙표)가 있어야 함(주인 @실행 12-18)
        rev, cst = c.get("revenueMonthlyEst"), c.get("costMonthlyEst")
        if rev is not None and cst is not None:
            c["monthlyProfitEst"] = rev - cst
        if c.get("rejectRule") == "loss" and (c.get("profitSource") in (None, "none") or rev is None or cst is None):
            c["why"] = (str(c.get("why") or "") + " [적자 추정에 계산식·출처 없음 → 근거 없음으로 봄]")[:700]
            c["rejectRule"] = "none"
            if (c.get("monthlyProfitEst") or 0) <= 0:
                c["monthlyProfitEst"] = 1  # 모름: 실험으로 확인(최악 손실 한도로 묶음)
        lab = (lstat.get(job_of.get(t)) or {}).get("status", "unknown")
        mp = c.get("monthlyProfitEst") or 0
        keep = c.get("rejectRule") in ("loophole", "tech", "own_failure") or mp <= 0 or not row or not row["fitsExperiment"] \
            or lab == "blocked" or row["worstLoss"] > room
        if keep:
            continue
        old = c.get("verdict")
        c["verdict"] = "experiment"
        c["why"] = (str(c.get("why") or "") + f" [코드 전환: {old}→experiment, 월 이익 추정 {mp:,.0f} > 0, 최악 손실 {row['worstLoss']:,.0f} 한도 안, 근거 없음은 거절 사유 아님]")[:700]
        ideas.append({"what": f"{c.get('candidate')} 선점 실험", "facility": t, "item": "", "hypothesis": f"선점 실험: {c.get('candidate')}",
                      "testDays": 20, "successMetric": "가동 30일 뒤 20일간 순이익 > 0", "demandEvidence": c.get("demandEvidence") or "근거 없음 — 선점 실험",
                      "monthlyProfit": mp, "costEst": row["smallTotal"], "why": f"코드 전환(원래 {old}): {str(c.get('why'))[:200]}"})
        room -= row["worstLoss"]
        game.log({"type": "decision", "role": "strategy", "note": f"신사업 후보 {t} {old}→experiment(월 이익 추정 {mp:,.0f}, 최악 손실 {row['worstLoss']:,.0f})", "llmTokens": 0})
    out["experimentIdeas"] = ideas[:5]
    return out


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
        surplus = labor_surplus(job_of, lstat, scan)
        cand_types = [e["type"] for e in fscan["emptyIndustries"]] + [f["type"] for g in surplus for f in g["facilities"]] + \
                     [m.get("facility") for i in fscan["shortItems"] for m in i["makers"]]
        ctab = cost_table([t for t in cand_types if t], (s.get("spendableCash") or s.get("cash") or 0))
        game.log({"type": "observation", "role": "strategy", "laborPrefilter": fscan["blockedByLabor"],
                  "kept": [e["type"] for e in fscan["emptyIndustries"]] + [i["item"] for i in fscan["shortItems"]], "llmTokens": 0})
        brief = {k: s.get(k) for k in ("day", "daysLeft", "phase", "cash", "value", "rank", "monthlyFixed", "cash30dForecast",
                                       "facilities", "loans", "grade", "newRates", "signals", "experiments", "competitors")}
        user = ("회사 상태:\n" + json.dumps(brief, ensure_ascii=False) +
                "\n\n빈 시장 스캔(scan, 인력 관문에 막힐 업종은 미리 뺌):\n" + json.dumps(fscan, ensure_ascii=False) +
                "\n\n직군별 인력(labor, gate 1번 기준 blocked=실업 2% 미만이고 미충원 50 초과):\n" + json.dumps(lstat, ensure_ascii=False) +
                "\n\n후보 소형 비용표(costTable, 관문과 같은 코드로 계산: smallTotal=땅 뺀 소형 총비용, worstLoss=실험 최악 손실, fitsExperiment=1건 한도 안):\n" + json.dumps(ctab, ensure_ascii=False) +
                "\n\n인력 남는 직군에서 출발한 후보(laborSurplus: 실업률 높은 순, 그 직군이 일하는 시설 — 빈 업종이 아니어도 본다):\n" + json.dumps(surplus, ensure_ascii=False) +
                "\n\n이전 전략 메모:\n" + json.dumps(memo, ensure_ascii=False) +
                "\n\n필요한 것만 도구로 확인하고(최근 사건, 60일 시세, 인력, 규칙) 새 전략 메모를 JSON 으로 내라. "
                "비용과 최악 손실은 직접 어림하지 말고 costTable 값을 그대로 쓴다(costEst = smallTotal). "
                "후보마다 facilityType(costTable 키), revenueMonthlyEst(월 매출)·costMonthlyEst(월 운영비)·profitSource(ours|competitor|rules|none) 를 꼭 적는다(월 이익 = 매출 - 운영비, 코드가 계산). "
                "적자(loss)로 거절하려면 계산식과 출처가 있어야 하고, 출처 none 이면 코드가 근거 없음으로 보고 실험안으로 돌린다. 소액이라도 월 이익이 깎이는 가치(즉시 7% + 연 14% 감가)를 넘으면 한다. 거절(no·hold)은 rejectRule 이 loss(추정 적자)·labor·loophole·tech·over_limit·own_failure(우리 실측 실패) 일 때만 — "
                "월 이익 추정이 0보다 크고 최악 손실이 한도 안이면 코드가 실험안으로 바꾼다. "
                "남은 후보(emptyIndustries·shortItems·laborSurplus) 중 2~3개는 꼭 도구로 숫자를 확인한다: get_market 60일 시세나 수요 근거, "
                "get_labor_market 필요 직군. 확인한 결과는 checkedCandidates 에 후보마다 비용·수요 근거·판정(실험안|보류|불가)·이유를 적는다. 확인 없이 '현금 보유'로 끝내지 않는다. "
                "blockedByLabor 업종과 labor 가 blocked 인 직군이 필요한 사업은 실험안에 넣지 않는다(관문 1번에 막힘). tight 직군은 필요 인원이 (50-미충원) 이하일 때만. "
                "실측 근거·경쟁사 사례가 없다는 이유로 hold 판정하지 않는다(주인 원칙): 최악 손실이 한도 안이면 experiment 로 낸다. "
                "실험안은 소형·대출 0·최악 손실(매각 손실 총액 20% + 준비 30일·시험 기간 운영비) 현금 15% 이내, 시세가 있으면 0.85배 이상, 남은 일수가 90일 미만이면 실험안은 비운다.")
        r = llm.run("strategy", policy.ROLE_PROMPT["strategy"], user, policy.STRATEGY_SCHEMA, f"d{s.get('day')}-strategy", DRY)
        out = r.get("structured_output") or {}
        if not out:
            game.log({"type": "evaluation", "subtype": "lesson", "role": "strategy", "note": f"메모 생성 실패: {str(r.get('result'))[:200]}"})
            return
        out = fix_costs(out, ctab)
        out = enforce(out, ctab, job_of, lstat, (s.get("spendableCash") or s.get("cash") or 0))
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
