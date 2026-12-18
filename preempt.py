#!/usr/bin/env python3
"""선점 대본(주인 @실행 12-18, LLM 0토큰): day1.py 바로 뒤에 돈다.
매장지는 잡으면 우리 것이라 먼저, 병원은 모두 몰릴 업종이라 조건부(총괄이 첫 점검에서 판단).
순서: day1 후보(관문에서 막힐 자리는 이미 빠짐) → 각 자리 관문 시험(회수 관문 포함) → 점수(기대 이득/총액) 순 →
      현금에서 생존선·병원 몫을 뺀 예산 안에서 소형으로 buy_land → build → configure_building.
없으면 아무것도 안 짓고 총괄에게 넘긴다(작은 후보 → 고금리 상환·현금 보유 순서는 총괄 프롬프트).
사용: python3 preempt.py [--dry]"""
import sys, os, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, state, gate

DRY = '--dry' in sys.argv
MAX_SITES = 6               # 한 번에 시험할 후보 수(관문 한 번 약 10호출)
HOSPITAL_BUDGET = 23_300_000  # 암병원 중형 + 장비 6대(약 1,800만 + 6 x 88만), 조건 맞을 때만 남겨 둠
SPECIALIST_UNFILLED_MAX = 50


def main():
    t0 = time.time()
    s = state.load() or state.build()
    d1 = s.get('day1') or {}
    deps = d1.get('deposits') or []
    rules = game.raw_call('get_rules')
    cash = game.raw_call('get_status')['company']['cash']
    lab = game.raw_call('get_labor_market').get('jobs', {})
    spec = lab.get('specialist', {})
    hospital_ok = spec.get('unfilled', 999) <= SPECIALIST_UNFILLED_MAX
    reserve = 0.5 * (s.get('monthlyFixed') or 0) + (HOSPITAL_BUDGET if hospital_ok else 0)
    budget = cash - reserve
    owned = d1.get('ownedByResource') or {}

    cands = []
    for c in deps[:MAX_SITES]:
        typ = 'oilwell' if c['resource'] in ('oil', 'natural_gas') or c.get('kind') == '유정' else 'mine'
        mp = gate.est_mine_monthly(rules, 'small', c.get('priceRatio') or 1, c['quality'])
        req = {'tool': 'build', 'args': {'type': typ, 'size': 'small', 'x': c['x'], 'y': c['y']},
               'job': 'mining', 'item': c['resource'], 'quality': c['quality'],
               'competitors': owned.get(c['resource'], 0), 'buyers': 'NPC 현물(시장가 +20% 안쪽 지정가), 수출',
               'monthlyProfit': round(mp), 'profitBasis': 'formula',
               'exitRule': {'minMonthlyProfit': round(mp * 0.35), 'minPriceRatio': 0.85}}
        try:
            g = gate.run(req, dry=True)
        except Exception as e:
            game.log({'type': 'authority', 'role': 'preempt', 'subject': f"{c['resource']} ({c['x']},{c['y']})", 'result': f'관문 오류 {str(e)[:200]}'})
            continue
        tot = None
        try:
            tot = float(g['gate']['total']['note'].split('= ')[1].split(' vs')[0].replace(',', ''))
        except Exception:
            pass
        cands.append({'c': c, 'req': req, 'passed': g['passed'], 'score': g.get('score') or 0, 'total': tot,
                      'fail': [k for k, v in g['gate'].items() if not v['pass']]})

    cands.sort(key=lambda x: -x['score'])
    done = []
    for x in cands:
        if not x['passed'] or not x['total'] or x['total'] > budget:
            continue
        c, req = x['c'], x['req']
        if DRY:
            done.append({'site': f"{c['resource']} ({c['x']},{c['y']})", 'total': x['total'], 'dry': True})
            budget -= x['total']
            continue
        r1 = game.raw_call('buy_land', {'x': c['x'], 'y': c['y'], 'maxPrice': int(x['total'] * 0.2) + 1})
        if 'error' in r1:
            game.log({'type': 'decision', 'role': 'preempt', 'tool': 'buy_land', 'args': req['args'], 'ok': False, 'result': str(r1)[:300]})
            continue
        r2 = game.raw_call('build', req['args'])
        ok = 'error' not in r2
        bid = (r2.get('buildingId') or r2.get('id') or (r2.get('building') or {}).get('id')) if ok else None
        if ok:
            gate.save_exit_rule(req)
            conf = {'buildingId': bid, 'autoSell': False}
            if req['args']['type'] == 'oilwell':
                conf['recipe'] = c['resource'] if c['resource'] in ('oil', 'natural_gas') else 'oil'
            if bid:
                game.raw_call('configure_building', conf)
            budget -= x['total']
        game.log({'type': 'decision', 'role': 'preempt', 'tool': 'build', 'args': req['args'], 'ok': ok,
                  'result': str(r2)[:300], 'score': x['score'], 'total': x['total'], 'llmTokens': 0})
        done.append({'site': f"{c['resource']} ({c['x']},{c['y']})", 'buildingId': bid, 'ok': ok, 'total': x['total']})

    out = {'built': done, 'tested': [{'site': f"{x['c']['resource']} ({x['c']['x']},{x['c']['y']})", 'passed': x['passed'],
                                      'score': x['score'], 'fail': x['fail']} for x in cands],
           'hospitalOk': hospital_ok, 'specialistUnfilled': spec.get('unfilled'), 'budgetLeft': round(budget),
           'reserve': round(reserve), 'seconds': round(time.time() - t0, 1), 'dry': DRY}
    s = state.load() or s
    s['preempt'] = out
    state.save(s)
    game.log({'type': 'observation', 'role': 'preempt', **out})
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
