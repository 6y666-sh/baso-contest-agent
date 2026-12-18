#!/usr/bin/env python3
"""투자 관문(룰북 v3.8, 운영 스레드 guard.py 를 에이전트 안으로 옮긴 것). 바깥 파일·스크립트에 기대지 않는다.
사용: import gate; gate.run(req, dry=False) -> {"passed", "gate", "lines", "result"}
req 필드는 guard.py 와 같음: tool, args, job, heads, item, cost, loan, rate, annualProfit, competitors, buyers, newsIds, fixedPrice.
수리 담당(repair.py)은 이 파일을 고치지 않는다."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

BAD_NEWS = ['과잉', '덤핑', '풍작', '새 공급처', '유행 종료', '투매', '가격 전쟁', '수요 감소', '붕괴']


def call(tool, args=None):
    r = game.raw_call(tool, args)
    if isinstance(r, dict) and "error" in r and len(r) == 1:
        raise RuntimeError(f'{tool} 실패: {str(r)[:200]}')
    return r


LINE_TYPES = ('factory', 'mine', 'oilwell', 'farm', 'ranch')  # 라인비가 붙는 시설(get_rules facilities.*.lines)
SMALL_LINE_FLOOR = 0.1
GMP_MUL = 1.17  # 주인 @실행 12-17  # 소형 라인 배율: 실측 7~8% 이지만 규칙표 값(0.1)으로 넉넉하게


def total_cost(req, rules):
    """build/upgrade 총액 = 땅 + 건물 기본비x규모 + 라인 목록가x규모 (v3.11 L-16, L-17). (총액, 설명, 막을 사유 또는 None)"""
    tool, a = req.get('tool'), req.get('args', {})
    prod, fac, bld = rules['production'], rules['facilities'], rules['buildings']
    fs, fst, ms = prod['facilitySizes'], prod['facilitySizesByType'], prod['mineSizes']
    if tool == 'build':
        typ, size, frm = a.get('type'), a.get('size', 'small'), None
    elif tool in ('upgrade_mine', 'upgrade_building'):
        typ, size, frm = req.get('type', 'mine'), a.get('size'), req.get('fromSize', 'small')
    else:
        return req.get('cost', 0), f'{tool}: 총액 계산 대상 아님(요청 cost 사용)', None
    # 건물 기본비
    if typ in ('mine', 'oilwell'):
        base = ms[size]['cost'] - (ms[frm]['cost'] if frm else 0)
    elif typ in fst and 'cost' in fst[typ].get(size, {}):
        b = bld.get(typ, {}).get('cost', 0)
        base = b * (fst[typ][size]['cost'] - (fst[typ][frm]['cost'] if frm else 0))
    elif typ in bld and bld[typ].get('cost') is not None and typ in fac and 'lines' in fac[typ]:
        base = bld[typ]['cost'] * (fs[size]['cost'] - (fs[frm]['cost'] if frm else 0))
    elif typ in bld and bld[typ].get('cost') is not None:
        base = bld[typ]['cost'] * (fs[size]['cost'] - (fs[frm]['cost'] if frm else 0))
    else:
        base = None
    if base is not None and a.get('gmp'):
        base *= GMP_MUL  # GMP 웃돈: 평가 회사 실측(소형 건물 600만 -> 약 700만)
    # 라인비: 증설도 새 규모만큼 다시 붙음(L-16)
    line, lname = 0, '-'
    if typ in LINE_TYPES:
        lines = fac[typ]['lines']
        key = req.get('line')
        if not key:
            want = req.get('recipe') or req.get('item')
            for k, v in lines.items():
                if want and (want == k or want in v.get('resources', []) or want in v.get('recipes', [])):
                    key = k
                    break
            if not key and typ in fac and fac[typ].get('defaultLine'):
                key = fac[typ]['defaultLine']
        if not key or key not in lines:
            return 0, f'{typ} 라인을 정할 수 없음(line/recipe/item 필요)', f'{typ} 라인 미지정 — 라인비 모르면 차단(L-17)'
        ratio = max(fs[size]['cost'], SMALL_LINE_FLOOR)
        line, lname = lines[key]['cost'] * ratio, key
    if base is None:
        if not req.get('cost'):
            return 0, f'{typ} 설치비 규칙 없음', f'{typ} 설치비를 계산할 수 없고 cost 도 없음 — 차단'
        base = req['cost']
    land = req.get('land')
    if land is None and tool == 'build' and not req.get('landOwned'):
        q = call('quote_land', {'x': a.get('x'), 'y': a.get('y')})
        land = q.get('price') or q.get('cost') or 0
    land = land or 0
    total = land + base + line
    total = max(total, req.get('cost', 0) or 0)  # 요청 cost 가 더 크면 그걸 씀
    return total, f'땅 {land:,.0f} + 건물 {base:,.0f} + 라인 {lname} {line:,.0f} = {total:,.0f}', None


def run(req, dry=False):
    req = dict(req)
    res = {}

    # 1. 인력
    job = req.get('job')
    if job:
        j = call('get_labor_market')['jobs'].get(job)
        if j is None:
            res['labor'] = (False, f'직군 {job} 없음')
        else:
            u, unf = j['unemployment'], j['unfilled']
            ok = not (u < 2 and unf > 50)
            note = f'{job} 실업 {u}%, 미충원 {unf}'
            if ok and u < 3:
                note += ' (실업 3% 미만: 규모 축소 검토)'
            res['labor'] = (ok, note)
    else:
        res['labor'] = (False, 'job(직군) 미지정 — 인력 확인 없이 진행 불가')

    # 6. 총액(라인비 포함) 대 현금+이번 대출 (주인 @실행 12-17, 라인비 사고 3번째)
    rules = call('get_rules')
    rep = call('get_company_report')
    st = call('get_status')
    cash = st['company']['cash']
    lim = rep.get('finance', {}).get('loanLimits', {})
    room = sum(max(0, v.get('limit', 0) - v.get('used', 0)) for v in lim.values())
    total, tnote, tblock = total_cost(req, rules)
    loan_now = min(req.get('loan', 0), room)
    ok6 = tblock is None and total <= cash + loan_now
    res['total'] = (ok6, (tblock + '; ' if tblock else '') + f'{tnote} vs 현금 {cash:,.0f} + 이번 대출 {loan_now:,.0f} (남은 한도 {room:,.0f})')
    if req.get('loan', 0) > room:
        res['total'] = (False, res['total'][1] + '; 대출 요청이 남은 한도 초과')
    if total > (req.get('cost') or 0):
        req['cost'] = total  # 2번 관문 예측도 계산된 총액으로

    # 2. 대출·현금 영향 (30일 예측)
    daily = sum(f.get('yesterdayProfit', 0) for f in rep['operations']['facilities'])
    try:
        fixed = req.get('monthlyFixed') or json.load(open(os.path.join(game.HERE, 'state.json'))).get('monthlyFixed', 0)
    except Exception:
        fixed = 0
    cost, loan = req.get('cost', 0), req.get('loan', 0)
    forecast = cash + daily * 30 - fixed - cost + loan
    ok2 = forecast >= 0.5 * fixed
    note2 = f'현금 {cash:,.0f}, 하루 영업이익 {daily:,.0f}, 월 고정비 {fixed:,.0f}, 투자 {cost:,.0f}, 대출 {loan:,.0f} → 30일 예측 {forecast:,.0f} (기준 {0.5*fixed:,.0f})'
    if loan:
        rate, ap = req.get('rate'), req.get('annualProfit', 0)
        if not rate or not cost:
            ok2 = False
            note2 += '; 대출인데 rate/cost 없음'
        else:
            roi = ap / cost
            if roi < 2 * rate:
                ok2 = False
            note2 += f'; 기대 연수익률 {roi:.0%} vs 금리x2 {2*rate:.0%}'
    if loan:
        cr = call('get_credit')
        m = cr['metrics']
        dv0 = m['debtToValue']
        dv1 = (m['debt'] + loan) / m['value'] if m['value'] else 9
        grade = cr['grade']
        # 근사: 등급이 CCC 보다 위인데 부채/가치가 0.2 넘게 오르면 등급 하락 위험으로 봄
        if grade not in ('CCC', 'D') and dv1 - dv0 > 0.2:
            ok2 = False
        note2 += f"; 등급 {grade}(점수 {cr['score']}), 부채/가치 {dv0:.2f}→{dv1:.2f}, 새 담보 금리 {cr['rates']['secured']:.2%}"
    res['loan'] = (ok2, note2)

    # 7. 수익률 대 담보 금리 (주인 @실행 12-18): 연 수익률이 담보 금리보다 확실히(2배 이상) 높아야 현금 대신 짓는 근거가 됨
    ap7 = req.get('annualProfit') or 0
    try:
        sec = call('get_credit')['rates']['secured']
    except Exception:
        sec = None
    if sec is None or not req.get('cost'):
        res['yield'] = (False, '담보 금리 또는 총액을 못 읽음')
    else:
        roi7 = ap7 / req['cost']
        hurdle = 2 * sec
        res['yield'] = (roi7 >= hurdle, f'기대 연수익률 {roi7:.1%} vs 담보 금리 {sec:.2%}x2 = {hurdle:.2%}' + (' (현금 보유보다 짓기 유리)' if roi7 >= hurdle else ' (현금 보유가 나음)'))

    # 3. 시세 흐름 (60일)
    item = req.get('item')
    if item:
        its = call('get_market', {'item': item, 'days': 60}).get('items') or []
    if item and not its:
        if req.get('args', {}).get('type') == 'studio':  # 소프트웨어는 현물 시세가 없음 -> SW 시장 출시작 수로 기록(12-18)
            g = call('get_software_market').get('games', [])
            res['price'] = (True, f'SW 현물 시세 없음, 출시작 {len(g)}개(판매 중 {sum(1 for x in g if x.get("live"))}), 평균가 {sum(x.get("price",0) for x in g)/max(1,len(g)):.1f}')
        else:
            res['price'] = (False, f'{item} 시세 없음(품목 키 확인)')
    elif item:
        it = its[0]
        h = it['history']
        ratio = it['ratio']
        p_now = h[-1][1]
        p30 = h[-31][1] if len(h) > 30 else h[0][1]
        slope = (p_now - p30) / p30
        ok3 = ratio >= 0.9 and slope >= 0
        res['price'] = (ok3, f'{item} 기준가 대비 {ratio:.3f}배, 30일 {slope:+.1%}, 60일 최고 {max(x[1] for x in h):.1f} 최저 {min(x[1] for x in h):.1f}')
    elif req.get('fixedPrice'):
        res['price'] = (True, '정부 고정 수가(시세 무관)')
    else:
        res['price'] = (False, 'item 미지정')

    # 4. 재고·판로·경쟁
    comp, buyers = req.get('competitors'), (req.get('buyers') or '').strip()
    ok4 = comp is not None and comp <= 6 and bool(buyers)
    res['channel'] = (ok4, f'경쟁 {comp}곳, 판로: {buyers or "없음"}')

    # 5. 최근 소식
    ev = call('get_ranking', {'top': 1, 'events': 50}).get('events', [])
    keys = [k for k in [item, req.get('itemName')] if k]
    hits = [e['text'] for e in ev if any(k in e['text'] for k in keys)] if keys else []
    bad = [t for t in hits if any(b in t for b in BAD_NEWS)]
    res['news'] = (not bad, f'관련 {len(hits)}건, 반대 사건 {bad or "없음"}, 확인 로그 {req.get("newsIds", [])}')

    passed = all(v[0] for v in res.values())
    lines = [f'[{"통과" if ok else "불통과"}] {k}: {note}' for k, (ok, note) in res.items()]
    gate = {k: {'pass': v[0], 'note': v[1]} for k, v in res.items()}
    game.log({'type': 'authority', 'role': 'chief', 'rule': 'I-0 관문(gate.py, v3.8 + 7 수익률>담보금리x2)',
              'subject': f"{req.get('tool')} {json.dumps(req.get('args', {}), ensure_ascii=False)}",
              'gate': gate, 'result': '통과' if passed else '차단', 'dry': dry})
    out = {'passed': passed, 'gate': gate, 'lines': lines}
    if not passed:
        out['result'] = '차단: 불통과 항목이 있어 실행하지 않음'
    elif dry:
        out['result'] = '시험 모드: 통과했지만 실행하지 않음'
    else:
        out['result'] = game.raw_call(req['tool'], req.get('args', {}))
    return out


if __name__ == '__main__':
    print(json.dumps(run(json.loads(sys.argv[1]), dry='--dry' in sys.argv), ensure_ascii=False, indent=1))
