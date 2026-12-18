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
        if req.get('experiment'):
            line *= EXP_LINE_BUFFER  # 실험은 라인비를 넉넉히(주인 @실행 12-18)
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


# 회수 관문(주인 @실행 12-18): 기업 가치 = 현금+땅+할인된 건물. 짓는 순간 깎이는 가치만큼은 대회 안에 벌어야 한다.
# 실측(회사 69 철광석 소형 2011, 775만 달러, 427일 뒤 장부 607만 / 회사 58 순위 반영 0.93배):
#   라인비도 건물 가치에 잡힘. 짓는 즉시 약 7% 할인 + 연 약 14% 감가.
INSTANT_LOSS = 0.07
DEP_PER_YEAR = 0.14
HAIRCUT = {'formula': 0.7, 'comparable': 0.8, 'actual': 0.85}  # 추정 근거별 보수 계수
PAYBACK_MARGIN = 0.5  # 기대 이득 >= 깎이는 가치 x 0.5
UPGRADE_OK = ('mine', 'oilwell', 'retail')  # 증설은 도구 설명대로 광산·유정·상점만(발전소 등 즉시 대형은 허점 의심 L-15)
# 블루오션 실험 등급(주인 @실행 12-18): 작게 먼저 들어가 보고 되는 것만 키운다
EXP_CASH_EACH = 0.05     # 실험 1건 현금의 5% 이내
EXP_CASH_ALL = 0.15      # 진행 중 실험 합계 15% 이내(주인 @실행 12-18: 10→15%) — 광고 한도용
# 실측 근거 없음은 거절 사유가 아니다(주인 @실행 12-18 "다른 데서 안 해봐서 못 하겠다는 없다"):
# 실험은 총액이 아니라 최악 손실(실패 매각 손실 + 시험 기간 운영비 전부)로 묶는다
EXP_LOSS_EACH = 0.15     # 실험 1건 최악 손실 <= 쓸 수 있는 현금 15%
EXP_LOSS_ALL = 0.25      # 진행 중 실험 최악 손실 합계 <= 현금 25%
EXP_PRICE_MIN = 0.85     # 실험은 시세 0.85배부터(일반 0.9)
EXP_MIN_DAYS_LEFT = 90   # 키워서 벌 시간이 있어야 함
EXP_LINE_BUFFER = 1.2
EXP_RECOVERY = 0.8       # 실패 때 매각 회수율(실측)
SMALL_MINE_DAILY_VALUE = 20000  # 소형 광산·유정 하루 산출 가치(자원 무관 약 2만 달러, 215일차 관찰)


def est_mine_monthly(rules, size='small', price_ratio=1.0, quality=55):
    """광산·유정 월 순이익 추정(공식). 하루 산출 가치 x 규모 x 시세 x 품질 웃돈(+20% 판매 상한) - 월 고정비x0.8.
    회사 69 철광석 q80 소형 실측 30일 31.8만 vs 공식 45만 -> 공식 근거는 0.7 보수 계수로 맞춤."""
    ms = rules['production']['mineSizes']
    out = ms[size]['output'] / ms['small']['output']
    qm = max(0.85, min(1.2, 1 + (quality - 55) / 100))
    rev = SMALL_MINE_DAILY_VALUE * out * (price_ratio or 1) * qm * 30
    return rev - ms[size]['monthly'] * 0.8


def days_left():
    try:
        d = json.load(open(os.path.join(game.HERE, 'state.json'))).get('daysLeft')
        if d is not None:
            return d
    except Exception:
        pass
    return call('get_status').get('season', {}).get('fullDaysLeft') or 0


def payback(req, total, rep, cash=None):
    """(통과, 설명, 점수). 점수 = 기대 이득 / 총액 (후보 줄 세우기용).
    소액 사업(실패 매각 손실이 현금 15% 이내)은 50% 여유 없이 '번 돈 > 깎이는 가치'(기대 이득 > 0)면 통과(주인 @실행 12-18:
    소액이라도 수익 나면 한다). 깎이는 가치(즉시 7% + 연 14% 감가)를 넘는 선은 그대로 — 그 밑이면 기업 가치가 준다."""
    tool, a = req.get('tool'), req.get('args', {})
    if req.get('monthlyProfit') is None and req.get('revenueMonthly') is not None and req.get('costMonthly') is not None:
        req['monthlyProfit'] = req['revenueMonthly'] - req['costMonthly']  # 계산식(매출 - 운영비)
    mp = req.get('monthlyProfit')
    if mp is None and req.get('annualProfit'):
        mp = req['annualProfit'] / 12
    if mp is None:
        return False, 'monthlyProfit(추정 월 순이익)과 profitBasis 없음 — 회수 계산 없이 투자 금지', 0
    if mp <= 0:
        return False, f'추정 월 순이익 {mp:,.0f} <= 0 — 손실 사업 금지', 0
    basis = req.get('profitBasis', 'formula')
    eff = mp * HAIRCUT.get(basis, 0.7)
    left = days_left()
    size = a.get('size', 'small')
    ramp = RAMP.get(size, 30)
    if tool in ('upgrade_mine', 'upgrade_building'):
        # 증설: 실적이 나온 시설만(가동 초기 지난 뒤), 늘어날 순이익 기준
        bid = a.get('buildingId')
        fac = next((f for f in rep['operations']['facilities'] if f.get('buildingId') == bid), None)
        if not fac:
            return False, f'증설 대상 {bid} 실적 없음', 0
        if fac.get('type') not in UPGRADE_OK:
            return False, f"{fac.get('type')} 증설 금지(광산·유정·상점만, 즉시 대형 증설은 허점 의심)", 0
        if (fac.get('periodProfit') or 0) <= 0:
            return False, f"기존 30일 순이익 {fac.get('periodProfit')} <= 0 — 증설 금지", 0
        try:
            er = json.load(open(os.path.join(game.HERE, 'exitrules.json'))).get(f"{fac['x']},{fac['y']}")
        except Exception:
            er = None
        today = call('get_status')['gameDate']['dayIndex']
        if er and today is not None and today < er.get('checkAfterDay', 0):
            return False, f"가동 초기(실적 확정 {er['checkAfterDay']}일차 전) — 증설 대기", 0
        ramp = 15  # 돌던 시설 증설: 늘어난 인원 채우는 기간
    loss = total * INSTANT_LOSS + total * DEP_PER_YEAR * max(left, 0) / 365
    earn_months = max(0, left - ramp) / 30
    gain = eff * earn_months - loss
    small = cash is not None and total * (1 - EXP_RECOVERY) <= EXP_LOSS_EACH * cash
    margin = 0.0 if (req.get('experiment') or small) else PAYBACK_MARGIN  # 실험·소액은 기대 이득 > 0, 큰 사업은 50% 여유
    ok = gain > 0 if margin == 0 else gain >= margin * loss
    pay_days = (loss / eff * 30 + ramp) if eff > 0 else 9999
    note = (f'월 순이익 추정 {mp:,.0f}({basis}, x{HAIRCUT.get(basis, 0.7)}={eff:,.0f}) x 버는 기간 {earn_months:.1f}달'
            f'(남은 {left}일 - 준비 {ramp}일) - 깎이는 가치 {loss:,.0f}(즉시 {INSTANT_LOSS:.0%}+감가) = 기대 이득 {gain:,.0f} '
            f'(기준 {margin * loss:,.0f}{", 소액이라 번 돈 > 깎이는 가치면 통과" if small and not req.get("experiment") else ""}), 가치 회수 약 {pay_days:.0f}일')
    return ok, note, round(gain / total, 4) if total else 0


LABOR_QUEUE_MAX = 50  # 실업 2% 미만 직군에서 도시 미충원 + 우리 필요 인원 상한(v3.8 인력 문턱)
# 우리 시설이 없을 때 쓰는 의료 필요 인원(우리 시설 실측: 종합병원 중형 전문의 최소 50·간호사 150, 의원 중형 의사 최소 3·간호사 의사당 2)
MED_DEFAULT = {('hospital', 'medium'): {'specialist': 50, 'nurse': 150}, ('hospital', 'large'): {'specialist': 200, 'nurse': 600},
               ('clinic', 'medium'): {'doctor': 3, 'nurse': 6}, ('clinic', 'small'): {'doctor': 1, 'nurse': 2}}
MED_JOB = {'hospital': 'specialist', 'clinic': 'doctor', 'beauty_clinic': 'doctor', 'plastic_surgery': 'doctor'}


EVIDENCE_ITEMS = {'price', 'tech'}
EXP_TYPES = ('mine', 'oilwell', 'farm', 'ranch', 'orchard', 'lumber', 'factory', 'shop', 'retail', 'studio', 'warehouse', 'power')  # 돈 버는 시설만  # 근거 부족이면 실험 등급으로 재시험 가능한 항목


def smallest_small_build(rules):
    """소형 규모 건물 기본비 중 가장 싼 값(라인비·땅 제외) — 실험 1건 한도의 바닥."""
    fs, bld = rules['production']['facilitySizes'], rules['buildings']
    fst = rules['production'].get('facilitySizesByType', {})
    vals = []
    for typ, b in bld.items():
        c = b.get('cost')
        if not c or typ not in EXP_TYPES:
            continue
        mul = (fst.get(typ, {}).get('small') or {}).get('cost', fs.get('small', {}).get('cost'))
        if mul:
            vals.append(c * mul)
    return min(vals) if vals else 0


def medical_need(req):
    """병원·의원이면 {'what','need':{직군:인원},'basis'} — 같은 종류·규모 우리 시설의 최소 인원과 간호사 비율, 없으면 MED_DEFAULT."""
    a = req.get('args', {})
    if req.get('tool') == 'lease_clinic':
        typ, size = a.get('type', 'clinic'), a.get('size', 'medium')
    elif req.get('tool') in ('build', 'upgrade_building') and a.get('type') == 'hospital':
        typ, size = 'hospital', a.get('size', 'medium')
    else:
        return None
    job = MED_JOB.get(typ, 'doctor')
    for b in call('get_economy').get('buildings') or []:
        c = b.get('crew') or {}
        if b.get('type') == typ and b.get('size') == size and c.get('job') == job and c.get('min'):
            n = c.get('nurses') or {}
            per = (n.get('need') or 0) / max(1, c.get('target') or c['min'])
            return {'what': f'{typ} {size}', 'need': {job: c['min'], 'nurse': round(per * c['min'])},
                    'basis': f"우리 시설 {b['id']} 실측"}
    d = MED_DEFAULT.get(('clinic' if typ != 'hospital' else 'hospital', size))
    if not d:
        return {'what': f'{typ} {size}', 'need': {job: LABOR_QUEUE_MAX + 1}, 'basis': '필요 인원 모름 — 보수적으로 차단'}
    return {'what': f'{typ} {size}', 'need': dict(d), 'basis': '기본표(중형은 우리 시설 실측, 그 외 추정)'}


def run(req, dry=False):
    req = dict(req)
    res = {}

    # 1. 인력
    job = req.get('job')
    med = medical_need(req)
    if med:
        # 병원·의원(주인 @실행 12-18): 필요한 직군 모두, 필요 인원 > 채울 수 있는 인원이면 차단.
        # 채울 수 있는 인원 = 실업 2% 이상이면 여유 있음, 2% 미만이면 (50 - 도시 미충원) 까지(기존 문턱과 같은 기준)
        jobs = call('get_labor_market')['jobs']
        bad, notes = [], []
        for jb, need in med['need'].items():
            j = jobs.get(jb)
            if j is None:
                bad.append(f'{jb} 직군 없음'); continue
            u, unf = j['unemployment'], j['unfilled']
            room = None if u >= 2 else max(0, LABOR_QUEUE_MAX - unf)
            notes.append(f"{jb} 필요 {need}명(실업 {u}%, 미충원 {unf}, 채울 수 있음 {'여유' if room is None else str(room) + '명'})")
            if room is not None and need > room:
                bad.append(f'{jb} 필요 {need} > 채울 수 있음 {room}')
        res['labor'] = (not bad, f"{med['what']} 기준({med['basis']}): " + '; '.join(notes) + (' — 차단: ' + '; '.join(bad) if bad else ''))
    elif job:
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
    rsv = game.reserved_cash(req.get('args', {}).get('type') if req.get('tool') == 'build' else None)
    cash = st['company']['cash'] - rsv  # 예약 현금은 다른 투자에 안 씀(예약 대상 건설 자체는 예외, 주인 @실행 12-18)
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
    # 월 고정비는 법인세(연 1회)를 뺀 값, 법인세는 30일 안에 낼 때만 따로 뺀다(주인 @실행 12-18)
    import state as _state
    mr = rep.get('pnl', {}).get('monthlyReports', [])
    fixed = req.get('monthlyFixed') or (_state.monthly_fixed(mr[0]) if mr else 0)
    tx = st.get('tax') or {}
    tax30 = (tx.get('estimatedDue') or 0) if (tx.get('nextDueDay') or 10**9) - st['gameDate']['dayIndex'] <= 30 else 0
    cost, loan = req.get('cost', 0), req.get('loan', 0)
    forecast = cash + daily * 30 - fixed - tax30 - cost + loan
    ok2 = forecast >= 0.5 * fixed
    note2 = f'현금 {cash:,.0f}, 하루 영업이익 {daily:,.0f}, 월 고정비(법인세 뺌) {fixed:,.0f}, 30일 안 법인세 {tax30:,.0f}, 투자 {cost:,.0f}, 대출 {loan:,.0f} → 30일 예측 {forecast:,.0f} (기준 {0.5*fixed:,.0f})'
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
    ap7 = req.get('annualProfit') or (req.get('monthlyProfit') or 0) * 12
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

    # 10. 회수 관문(신규·증설 공통, 주인 @실행 12-18). 임차는 건물 가치가 없으니 총액 전부를 깎이는 가치로 봄
    if req.get('tool') in ('build', 'upgrade_mine', 'upgrade_building', 'lease_clinic'):
        tot = req.get('cost') or total
        if req.get('tool') == 'lease_clinic':
            mp = req.get('monthlyProfit') or ((req.get('annualProfit') or 0) / 12)
            okp = mp > 0
            res['payback'] = (okp, f'임차: 추정 월 순이익 {mp:,.0f}' + ('' if okp else ' <= 0 — 손실 사업 금지'))
            score = mp * 12 / tot if tot else 1
        else:
            okp, notep, score = payback(req, tot, rep, cash)
            res['payback'] = (okp, notep)
        req['_score'] = score

    # 3. 시세 흐름 (60일)
    item = req.get('item')
    if item:
        its = call('get_market', {'item': item, 'days': 60}).get('items') or []
    if item and not its:
        if req.get('args', {}).get('type') == 'studio':  # 소프트웨어는 현물 시세가 없음 -> SW 시장 출시작 수로 기록(12-18)
            g = call('get_software_market').get('games', [])
            res['price'] = (True, f'SW 현물 시세 없음, 출시작 {len(g)}개(판매 중 {sum(1 for x in g if x.get("live"))}), 평균가 {sum(x.get("price",0) for x in g)/max(1,len(g)):.1f}')
        else:
            ev = (req.get('experiment') or {}).get('demandEvidence')
            if req.get('experiment'):  # 시세가 없어도 실험은 진행(손실 상한으로 묶음)
                res['price'] = (True, f'{item} 현물 시세 없음 — 실험: ' + (f'수요 근거 {ev}' if ev else '근거 없음, 선점 실험'))
            else:
                res['price'] = (False, f'{item} 시세 없음 — 근거 없이는 실험 등급(experiment)으로만')
    elif item:
        it = its[0]
        h = it['history']
        ratio = it['ratio']
        p_now = h[-1][1]
        p30 = h[-31][1] if len(h) > 30 else h[0][1]
        slope = (p_now - p30) / p30
        floor = EXP_PRICE_MIN if req.get('experiment') else 0.9  # 0.85~0.9배는 실험 등급으로만(주인 @실행 12-18)
        ok3 = ratio >= floor and slope >= 0
        res['price'] = (ok3, f'{item} 기준가 대비 {ratio:.3f}배(기준 {floor}), 30일 {slope:+.1%}, 60일 최고 {max(x[1] for x in h):.1f} 최저 {min(x[1] for x in h):.1f}'
                        + (' — 0.85~0.9배는 실험 등급(experiment)이면 통과' if not ok3 and not req.get('experiment') and ratio >= EXP_PRICE_MIN and slope >= 0 else ''))
    elif req.get('fixedPrice'):
        res['price'] = (True, '정부 고정 수가(시세 무관)')
    elif req.get('experiment'):
        res['price'] = (True, '파는 품목 없음(운송·서비스 등) — 실험: 시세 대신 성공 기준으로 판정')
    else:
        res['price'] = (False, 'item 미지정 — 품목 없는 사업(운송·서비스)은 실험 등급(experiment)으로')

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

    # 8. 퇴출 조건(주인 12-18 @실행): 큰 결정은 퇴출 조건부터 적는다. 없으면 차단. 손절 신호(state.py)가 이 기준으로 감시
    ex = req.get('exitRule') or {}
    ok8 = isinstance(ex, dict) and isinstance(ex.get('minMonthlyProfit'), (int, float))
    res['exit'] = (ok8, f"퇴출 조건: 30일 순이익 < {ex.get('minMonthlyProfit')}" + (f", 시세 < {ex.get('minPriceRatio')}배+하락" if ex.get('minPriceRatio') else '') if ok8 else 'exitRule.minMonthlyProfit 없음 — 퇴출 조건 없이 투자 금지')

    # 13. 임차 자리(I-10, 주인 @실행 12-18): 의원 임차는 그 상가에 빈 자리·임차 가능 자리·업종·규모가 맞아야
    if req.get('tool') == 'lease_clinic':
        a0 = req.get('args', {})
        try:
            h = call('get_retail_building', {'hostId': a0.get('hostId')})
            okh = (h.get('free') or 0) > 0 and (h.get('leasable') or 0) > 0 \
                and a0.get('type', 'clinic') in (h.get('types') or []) and a0.get('size', 'medium') in (h.get('sizes') or [])
            res['host'] = (okh, f"상가 {a0.get('hostId')} 집주인 {h.get('ownerId')}, 자리 {h.get('units')} 중 빈 자리 {h.get('free')}, 임차 가능 {h.get('leasable')}, 업종 {h.get('types')}, 규모 {h.get('sizes')}")
        except Exception as e:
            res['host'] = (False, f"상가 {a0.get('hostId')} 확인 실패: {str(e)[:150]} — 차단")

    # 9. 매장지 품질(I-0 #9, 주인 12-18 @실행): 광산·유정은 그 자리 매장지 품질 50 미만이면 차단
    a = req.get('args', {})
    if req.get('tool') == 'build' and a.get('type') in ('mine', 'oilwell'):
        deps = call('get_map_overview').get('deposits') or []
        want_oil = a.get('type') == 'oilwell'
        near = [d for d in deps if (d[0] == 'oil') == want_oil and max(abs(d[2] - a.get('x', -99)), abs(d[3] - a.get('y', -99))) <= 3]
        if not near:
            res['quality'] = (False, f"({a.get('x')},{a.get('y')}) 근처 매장지를 못 찾아 품질 확인 불가 — 차단")
        else:
            d = min(near, key=lambda d: max(abs(d[2] - a['x']), abs(d[3] - a['y'])))
            res['quality'] = (d[5] >= 50, f"매장지 {d[0]} ({d[2]},{d[3]}) 품질 {d[5]}, 매장량 {d[6]} (기준 50 이상)")

    # 12. 새 제조법 실측 근거(L-20, 주인 @실행 12-18): 공장·스튜디오는 기술 점수 문턱과 경쟁사 실제 산출을 먼저 본다.
    #     실측 근거(문턱 확인 + 같은 제조법을 돌리는 시설의 실제 산출)가 없으면 실험 등급 한도 안에서만.
    if req.get('tool') == 'build' and a.get('type') in TECH_TYPES:
        rec = req.get('recipe')
        te = req.get('techEvidence') or {}
        if a.get('type') == 'studio' and rec in SW_KINDS:
            res['tech'] = (True, f'SW 프로젝트({rec}) 스튜디오: 제조법 기술 문턱 대상 아님(품질은 개발자·다듬기)')
        elif not rec:
            res['tech'] = (False, f"{a.get('type')} 은 recipe(만들 제조법, 스튜디오 SW 면 game|app|enterprise) 필요 — 기술 문턱·실측 확인 없이 차단(L-20)")
        else:
            t = call('get_tech')
            score = next((x.get('score') for x in (t.get('scores') or []) if x.get('recipe') == rec), None)
            score = score if score is not None else t.get('npcBaseline')
            own = [b for b in (call('get_economy').get('buildings') or [])
                   if b.get('recipe') == rec and ((b.get('crew') or {}).get('actual') or 0) > 0]
            thr, out = te.get('threshold'), te.get('competitorDailyOutput')
            why = []
            if thr is not None and score is not None and score < thr:
                why.append(f'기술 점수 {score} < 문턱 {thr}')
            evidence = bool(own) or (thr is not None and out)
            note = (f"제조법 {rec}: 우리 기술 {score}, 문턱 {thr if thr is not None else '모름'}, "
                    f"경쟁 실측 {te.get('competitorFacility') or '-'} 하루 {out if out else '없음'}"
                    + (f', 우리 가동 시설 {len(own)}곳' if own else ''))
            if why:
                res['tech'] = (False, note + ' — ' + '; '.join(why))
            elif not evidence and not req.get('experiment'):
                res['tech'] = (False, note + ' — 실측 근거 없음: 실험 등급(experiment)으로만 진행(L-20)')
            else:
                res['tech'] = (True, note + ('' if evidence else ' — 실측 근거 없어 실험 등급 한도로 진행'))

    # 11. 블루오션 실험 등급
    exp = req.get('experiment')
    if exp:
        why, need = [], ['hypothesis', 'testDays', 'successMetric']  # 수요 근거는 있으면 적고, 없어도 막지 않음(선점 실험)
        miss = [k for k in need if not exp.get(k)]
        if miss:
            why.append(f'실험 기록 빠짐: {miss}')
        if a.get('size', 'small') != 'small':
            why.append('실험은 소형만')
        if req.get('loan'):
            why.append('실험은 대출 금지')
        dl = days_left()
        if dl < EXP_MIN_DAYS_LEFT:
            why.append(f'남은 {dl}일 < {EXP_MIN_DAYS_LEFT}일')
        tot = req.get('cost') or total
        worst, wnote = exp_worst_loss(req, tot, rules, exp)
        req['_worstLoss'] = worst
        each = EXP_LOSS_EACH * cash
        if worst > each:
            why.append(f'최악 손실 {worst:,.0f}({wnote}) > 1건 한도 {each:,.0f}(현금 {EXP_LOSS_EACH:.0%})')
        act = exp_exposure()
        if act + worst > EXP_LOSS_ALL * cash:
            why.append(f'진행 중 실험 최악 손실 {act:,.0f} + 이번 {worst:,.0f} > 현금 {EXP_LOSS_ALL:.0%} {EXP_LOSS_ALL * cash:,.0f}')
        if tot > cash:
            why.append(f'총액 {tot:,.0f} > 쓸 수 있는 현금 {cash:,.0f}(실험은 대출 없이)')
        res['experiment'] = (not why, '; '.join(why) if why else
                             f"실험 통과: 가설 '{str(exp.get('hypothesis'))[:80]}', 시험 {exp.get('testDays')}일, 성공 기준 {exp.get('successMetric')}, 최악 손실 약 {worst:,.0f}({wnote})"
                             + ('' if exp.get('demandEvidence') else ', 수요 근거 없음 — 선점 실험'))

    passed = all(v[0] for v in res.values())
    lines = [f'[{"통과" if ok else "불통과"}] {k}: {note}' for k, (ok, note) in res.items()]
    gate = {k: {'pass': v[0], 'note': v[1]} for k, v in res.items()}
    game.log({'type': 'authority', 'role': 'chief', 'rule': 'I-0 관문(gate.py, v3.8 + 7 수익률>담보금리x2)',
              'subject': f"{req.get('tool')} {json.dumps(req.get('args', {}), ensure_ascii=False)}",
              'gate': gate, 'result': '통과' if passed else '차단', 'dry': dry})
    out = {'passed': passed, 'gate': gate, 'lines': lines, 'score': req.get('_score')}
    failed = {k for k, v in res.items() if not v[0]}
    if failed and not req.get('experiment') and failed <= EVIDENCE_ITEMS:
        # 위험이 아니라 근거 부족(시세 없음·0.85~0.9배·기술 실측 없음)으로만 막힘 → 실험 등급으로 다시 시험하라는 힌트(주인 @실행 12-18)
        out['hint'] = '근거 부족으로만 불통과: 같은 후보를 experiment{hypothesis,testDays,successMetric,demandEvidence} 를 넣어 실험 등급(소형·대출 0)으로 다시 gate_check 할 수 있음'
        lines.append('[힌트] ' + out['hint'])
    if not passed:
        out['result'] = '차단: 불통과 항목이 있어 실행하지 않음'
    elif dry:
        out['result'] = '시험 모드: 통과했지만 실행하지 않음'
    else:
        out['result'] = game.raw_call(req['tool'], req.get('args', {}))
        r0 = out['result']
        if not (isinstance(r0, dict) and ('error' in r0 or (isinstance(r0.get('result'), dict) and 'error' in r0['result']))):
            save_exit_rule(req)
            if req.get('experiment'):
                record_experiment(req, out['result'])
    return out


SW_KINDS = ('game', 'app', 'enterprise')
TECH_TYPES = ('factory', 'studio')  # 제조법·기술 점수가 산출·품질을 정하는 시설(L-20)
RAMP = {'small': 30, 'medium': 60, 'large': 90}


def save_exit_rule(req):
    """통과·실행된 투자의 퇴출 조건을 exitrules.json 에 남김(키 'x,y'). 가동 초기 동안은 감시하지 않음."""
    a = req.get('args', {})
    if a.get('x') is None:
        return
    p = os.path.join(game.HERE, 'exitrules.json')
    try:
        rules = json.load(open(p))
    except Exception:
        rules = {}
    day = game.raw_call('get_status')['gameDate']['dayIndex']
    rules[f"{a['x']},{a['y']}"] = dict(req.get('exitRule') or {}, item=req.get('item'), tool=req.get('tool'),
                                        setDay=day, checkAfterDay=day + RAMP.get(a.get('size', 'small'), 30))
    tmp = p + '.tmp'; json.dump(rules, open(tmp, 'w'), ensure_ascii=False, indent=1); os.replace(tmp, p)



EXP_FILE = os.path.join(game.HERE, 'experiments.json')


def exp_worst_loss(req, tot, rules, exp):
    """실험 최악 손실 = 실패 매각 손실(총액 x (1-회수율)) + 가동 준비·시험 기간 운영비 전부(매출 0 가정)."""
    a = req.get('args', {})
    mf = req.get('monthlyFixed')
    if mf is None:
        b = rules['buildings'].get(a.get('type'), {})
        fs = rules['production']['facilitySizes']
        mul = ((rules['production'].get('facilitySizesByType', {}).get(a.get('type'), {}) or {}).get('small') or {}).get('cost', fs['small']['cost'])
        mf = (b.get('monthly') or 0) * mul
    days = RAMP.get('small', 30) + int(exp.get('testDays') or 20)
    sale = tot * (1 - EXP_RECOVERY)
    run = mf * days / 30
    return sale + run, f'매각 손실 {sale:,.0f} + {days}일 운영비 {run:,.0f}'


def exp_exposure():
    """진행 중 실험의 최악 손실 합계(옛 기록은 총액 x 20%)."""
    return sum(e.get('worstLoss') or (e.get('total') or 0) * (1 - EXP_RECOVERY)
               for e in load_experiments() if e.get('status') == 'active')


def load_experiments():
    try:
        return json.load(open(EXP_FILE))
    except Exception:
        return []


def record_experiment(req, result):
    """실험 기록: 판정일 = 오늘 + 가동 준비(소형 30일) + 시험 기간. 판정 신호는 state.py 가 낸다."""
    a, e = req.get('args', {}), req.get('experiment', {})
    day = game.raw_call('get_status')['gameDate']['dayIndex']
    ex = load_experiments()
    ex.append({'x': a.get('x'), 'y': a.get('y'), 'type': a.get('type'), 'item': req.get('item'), 'total': req.get('cost'),
               'worstLoss': req.get('_worstLoss'),
               'hypothesis': e.get('hypothesis'), 'successMetric': e.get('successMetric'), 'demandEvidence': e.get('demandEvidence'),
               'testDays': e.get('testDays'), 'startDay': day, 'judgeDay': day + RAMP['small'] + int(e.get('testDays') or 10),
               'status': 'active', 'result': str(result)[:200]})
    tmp = EXP_FILE + '.tmp'; json.dump(ex, open(tmp, 'w'), ensure_ascii=False, indent=1); os.replace(tmp, EXP_FILE)


if __name__ == '__main__':
    print(json.dumps(run(json.loads(sys.argv[1]), dry='--dry' in sys.argv), ensure_ascii=False, indent=1))
