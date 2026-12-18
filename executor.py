#!/usr/bin/env python3
"""실행기(주인 @실행 12-18, 총괄 부담 줄이기): 총괄은 결정(JSON)만 내고, 실행은 여기서 순서대로 한다.
- 투자(invest_with_gate)는 관문(gate.py)을 거쳐서만, 다른 행동은 game.call(하드 규칙·4단계 확인)로.
- 화이트리스트 밖·조회 도구·모르는 도구는 실행하지 않고 기록만.
- --dry(AGENT_DRY=1)면 아무것도 실행하지 않고 무엇을 하려 했는지만 기록."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, policy, ads

DRY = os.environ.get("AGENT_DRY") == "1"
EXTRA_ACT = {"apply_subsidy", "post_export", "set_delivery", "survey_facility", "survey_block"}  # ON_DEMAND 중 행동


def has_error(r):
    """서버 응답 속 오류까지 실패로 본다(주인 @실행 12-18): r.error, r.passed False, r.result.error, r.result.result.error."""
    if not isinstance(r, dict):
        return False
    if "error" in r or r.get("passed") is False:
        return True
    res = r.get("result")
    if isinstance(res, dict):
        return has_error(res) if ("error" in res or "result" in res) else False
    return False


def missing_args(tool, args):
    """서버 도구 정의의 required 중 빠진 값(보내기 전에 막음, 예: post_sale minPrice)."""
    try:
        t = next((x for x in game._server_tools() if x.get("name") == tool), None)
    except Exception:
        return []
    req = ((t or {}).get("inputSchema") or {}).get("required") or []
    return [k for k in req if args.get(k) is None]


def fill_building_id(tool, args):
    """좌표(x,y)만 온 시설 행동에 우리 시설 번호를 채운다(주인 @실행 12-18: 851일 창고 매각이 buildingId 없이 막힘).
    같은 자리에 여러 시설이면 args.type 으로 고르고, 그래도 여럿이면 채우지 않고 후보를 알려 준다."""
    if args.get("buildingId") is not None or args.get("x") is None or args.get("y") is None:
        return args, None
    try:
        t = next((x for x in game._server_tools() if x.get("name") == tool), None)
    except Exception:
        t = None
    props = ((t or {}).get("inputSchema") or {}).get("properties") or {}
    if "buildingId" not in props or "x" in props:
        return args, None
    here = [b for b in game.raw_call("get_economy").get("buildings") or [] if (b.get("x"), b.get("y")) == (args["x"], args["y"])]
    if args.get("type"):
        here = [b for b in here if b.get("type") == args["type"]] or here
    if len(here) == 1:
        a = {k: v for k, v in args.items() if k not in ("x", "y", "type")}
        a["buildingId"] = here[0]["id"]
        return a, f"좌표 ({args['x']},{args['y']}) → 우리 시설 {here[0]['id']}({here[0].get('type')}) 로 채움"
    if not here:
        return args, f"좌표 ({args['x']},{args['y']}) 에 우리 시설 없음"
    return args, f"좌표 ({args['x']},{args['y']}) 에 우리 시설 여럿 {[(b['id'], b.get('type')) for b in here]} — buildingId 로 지정 필요"


def run(decisions, cycle=None):
    out, seen = [], set()
    for i, d in enumerate(decisions or []):
        tool, args, why = d.get("tool"), d.get("args") or {}, d.get("why", "")
        key = (tool, json.dumps(args, sort_keys=True, ensure_ascii=False))
        inner = args.get("tool") if tool == "invest_with_gate" else ("start_ad_campaign" if tool == "ad_with_gate" else tool)
        fill_note = None
        if tool not in ("invest_with_gate", "ad_with_gate", "judge_experiment", "set_staff_plan"):
            try:
                args, fill_note = fill_building_id(tool, args)
                key = (tool, json.dumps(args, sort_keys=True, ensure_ascii=False))
            except Exception as e:
                fill_note = f"시설 번호 찾기 실패: {str(e)[:100]}"
        inner_args = (args.get("args") or {}) if tool == "invest_with_gate" else ((args.get("campaign") or {}) if tool == "ad_with_gate" else args)
        miss = missing_args(inner, inner_args) if inner else []
        try:
            if key in seen:  # 같은 점검에서 같은 요청 두 번 보내지 않음
                r = {"error": "같은 요청 중복 — 보내지 않음"}
            elif miss:
                r = {"error": f"{inner} 필수 값 빠짐: {miss} — 보내지 않음(도구 정의 확인)"}
            elif tool == "invest_with_gate":
                r = game.invest_with_gate(args, dry=DRY)
            elif tool == "ad_with_gate":
                r = ads.ad_with_gate(args, dry=DRY)
            elif tool in game.AD_GATED:
                r = {"error": f"{tool} 는 ad_with_gate 로만"}
            elif tool == "set_staff_plan":  # 본사 직원 부서 목표(주인 @실행 12-18), 이동은 apsweep 가 하루 2명까지
                import staffing
                r = staffing.set_plan(args, dry=DRY)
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
        seen.add(key)
        ok = not has_error(r)
        res_txt = str(r.get("result") if isinstance(r, dict) and "result" in r else r)  # 관문 문구보다 실행 결과를 먼저 남김
        if fill_note:
            res_txt = f"[{fill_note}] " + res_txt
        rec = {"i": i, "tool": tool, "ok": ok, "why": why[:200], "result": res_txt[:300]}
        out.append(rec)
        game.log({"type": "decision", "role": "executor", "tool": tool, "args": args, "ok": ok, "why": why[:300],
                  "result": res_txt[:600], "gate": (r.get("lines") if isinstance(r, dict) else None), "dry": DRY, "llmTokens": 0})
    return out


if __name__ == "__main__":
    print(json.dumps(run(json.loads(sys.argv[1])), ensure_ascii=False, indent=1))
