#!/usr/bin/env python3
"""수익 추정(주인 @실행 12-19, LLM 0토큰): 총괄이 적은 수익을 믿지 않고 코드가 하루 순이익을 계산한다.
순서: ① 이번 시즌 같은 업종·규모(·제조법) 시설 실측(intel) 중앙값 → ② 규칙표 계산식 → ③ 둘 다 없으면 총괄 값의 절반, 총액의 연 25%까지만.
계산식: 하루 배치 x 배치당 산출 x 규모 x 0.9 x 현물 파는 값 - 원료(현물 사는 값) - 월 운영비 - 인건비.
검산(12-19 17일차): 유정 소형·닭 목장 대형·코코아 농장 대형 실측과 비교해 보수적인 쪽."""
import os, sys, json, re, statistics
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

EFF = 0.9                 # 가동 초기(0.6에서 시작)를 감안한 평균 효율
FORMULA_HAIRCUT = 0.6     # 계산값을 실측에 맞춤(닭 목장 대형 9,277 vs 5,425, 코코아 농장 10,765 vs 7,230, 옥수수 7,494 vs 3,667)
UNKNOWN_HAIRCUT, UNKNOWN_CAP = 0.5, 0.25
MIN_DAYS = 3              # 실측으로 치는 최소 일수
JOB = {"mine": "mining", "oilwell": "mining", "farm": "primary", "ranch": "primary", "orchard": "primary", "factory": "production"}
CREW_LARGE = {"mine": 374, "oilwell": 374, "farm": 30, "ranch": 30, "orchard": 30}   # 실측 인원(유정 소형 28, 목장·농장 대형 30)에서 거꾸로 계산
MED = {"clinic": 2, "beauty_clinic": 2, "plastic_surgery": 2}                        # 의사 1명당 간호사 수
MED_FILL = 0.85           # 의료: 의사 처리 한도의 85%만 찬다고 봄


def _refs():
    try:
        return json.load(open(os.path.join(game.HERE, "refs.json")))
    except Exception:
        return {}


def parse(s):
    """'iron×26.6+coal×21.28' → {'iron': 26.6, 'coal': 21.28}"""
    return {k: float(v) for k, v in re.findall(r"([a-z0-9_]+)×([\d.]+)", s or "")}


class Book:
    """한 번 읽은 규칙표·시세를 여러 계산에 같이 쓴다."""
    def __init__(self, rules=None, prices=None):
        self.refs = _refs()
        self.rules = rules or self.refs.get("rules") or game.raw_call("get_rules")
        if prices is None:
            prices = game.raw_call("get_market", {}).get("items") or []
        self.px = {i["key"]: i for i in (self.refs.get("catalog") or {}).get("items", [])}
        for i in prices:
            self.px[i["key"]] = {**self.px.get(i["key"], {}), **{k: v for k, v in i.items() if v is not None}}
        self.recipes = {r["key"]: r for r in (self.refs.get("catalog") or {}).get("recipes", [])}
        self.no_harvest = {c["item"] for c in (self.refs.get("catalog") or {}).get("crops", []) if c.get("index") is None}
        self.wage = {k: v.get("wage", 0) for k, v in ((self.refs.get("labor") or {}).get("jobs") or {}).items()}

    def sell(self, k):
        return (self.px.get(k) or {}).get("spotSell")

    def buy(self, k):
        p = self.px.get(k) or {}
        return p.get("spotBuy") or p.get("marketPrice") or p.get("price")

    def size(self, typ, size):
        p = self.rules["production"]
        base = dict(p["facilitySizes"].get(size) or {})
        base.update((p.get("facilitySizesByType", {}).get(typ) or {}).get(size) or {})
        return base

    def formula(self, typ, size, item=None, recipe=None):
        """(하루 순이익, 설명) 또는 (None, 이유)."""
        p, sz = self.rules["production"], self.size(typ, size)
        out = sz.get("output")
        if out is None:
            return None, f"{typ} {size} 규모 정보 없음"
        if typ in MED:
            m = self.refs.get("medical") or {}
            e = (m.get("elective") or {}).get(typ)
            docs = {"small": 1, "medium": 3, "large": 10}.get(size, 1)
            rev = (e["refPrice"] * e["perDoctorDaily"] * (1 - e["materialShare"]) if e
                   else (m.get("fee") or {}).get("outpatient", 0) * m.get("perDoctorDaily", 0) * (1 - m.get("materialShare", 0)))
            if not rev:
                return None, "의료 수가 정보 없음"
            cost = (self.wage.get("specialist" if typ == "plastic_surgery" else "doctor", 22000) + MED[typ] * self.wage.get("nurse", 4000)) / 30
            return docs * (rev * MED_FILL - cost), f"의사 {docs}명 x (진료 {rev * MED_FILL:,.0f} - 인건비 {cost:,.0f})"
        batches = p["batchesPerDay"].get(typ)
        if not batches or typ not in JOB:
            return None, f"{typ} 은 계산식 없음"
        if typ in ("mine", "oilwell"):
            res = item or ("oil" if typ == "oilwell" else None)
            q = p["mineBatchesByResource"].get(res)
            if not q or not self.sell(res):
                return None, f"자원 {res} 정보 없음"
            outs, ins = {res: q}, {}
            monthly = p["mineSizes"][size]["monthly"]
        else:
            r = self.recipes.get(recipe or item) or next((r for r in self.recipes.values()
                                                          if r.get("facility") == typ and (item in parse(r["out"]))), None)
            if not r or r.get("facility") != typ:
                return None, f"{typ} 제조법 {recipe or item} 없음"
            outs, ins = parse(r["out"]), parse(r["in"])
            if set(outs) & self.no_harvest:
                return None, f"{'·'.join(outs)} 는 아직 수확 철이 아님"
            monthly = self.rules["buildings"][typ].get("monthly", 0) * (p["facilitySizes"][size].get("monthly") or out)
        n = batches * out * EFF
        miss = [k for k in outs if not self.sell(k)] + [k for k in ins if k != "electricity" and not self.buy(k)]
        if miss:
            return None, f"시세 없음: {miss}"
        rev = n * sum(v * self.sell(k) for k, v in outs.items())
        mat = n * sum(v * (self.buy(k) or 0) for k, v in ins.items())
        if typ == "factory":
            lines = self.rules["facilities"]["factory"]["lines"]
            full = next((l.get("crew", 800) for l in lines.values() if r["key"] in l.get("recipes", [])), 800)
        else:
            full = CREW_LARGE[typ]
        crew = max(1, round(full * out ** 0.9))
        pay = crew * self.wage.get(JOB[typ], 4600)
        day = rev - mat - (monthly + pay) / 30
        return day, f"매출 {rev:,.0f} - 원료 {mat:,.0f} - 운영비 {monthly / 30:,.0f} - 인건비 {pay / 30:,.0f}({crew}명)"


def measured(typ, size, item=None, recipe=None):
    """이번 시즌 실측 중앙값: (하루 순이익, 개수) 또는 (None, 0). 제조법이 있는 업종은 제조법까지 같아야 한다."""
    try:
        lat = json.load(open(os.path.join(game.HERE, "intel", "competitors_latest.json"))).values()
    except Exception:
        return None, 0
    v = []
    for r in lat:
        if r.get("type") != typ or r.get("size") != size or (r.get("daysWithData") or 0) < MIN_DAYS:
            continue
        if typ in ("farm", "ranch", "orchard", "factory", "lab", "shop", "mine"):
            made = set(r.get("outputPerDay") or {}) | set(r.get("soldPerDay") or {}) | {r.get("recipe")}
            if not ({item, recipe} - {None}) & made:
                continue
        if typ == "oilwell" and item and r.get("outputPerDay") and item not in r["outputPerDay"]:
            continue
        v.append((r.get("profit") or 0) / r["daysWithData"])
    return (statistics.median(v), len(v)) if v else (None, 0)


def annual(typ, size, total, claim=0, item=None, recipe=None, book=None):
    """관문이 쓸 연 순이익: (값, 근거 종류, 설명)."""
    size = size or "small"
    d, n = measured(typ, size, item, recipe)
    if d is not None:
        return d * 365, "실측", f"이번 시즌 같은 시설 {n}곳 실측 하루 {d:,.0f}"
    try:
        d, why = (book or Book()).formula(typ, size, item, recipe)
    except Exception as e:
        d, why = None, f"계산 실패 {type(e).__name__}"
    if d is not None:
        d = d * FORMULA_HAIRCUT if d > 0 else d
        return d * 365, "계산", f"규칙표 계산 하루 {d:,.0f} (보수 계수 {FORMULA_HAIRCUT} 적용, {why})"
    v = min((claim or 0) * UNKNOWN_HAIRCUT, UNKNOWN_CAP * (total or 0))
    return v, "추정", f"실측·계산식 없음({why}) → 총괄 값 {claim or 0:,.0f}의 절반, 총액의 {UNKNOWN_CAP:.0%}까지만"


def candidates(cash, limit=8):
    """지금 현금으로 지을 수 있는 생산 시설을 예상 수익률 순으로(땅값 제외). 광산·유정은 주인 없는 매장지만."""
    import gate
    b = Book()
    rows = []

    def add(typ, size, item, recipe=None, **kw):
        total, _, block = gate.total_cost({"tool": "build", "args": {"type": typ, "size": size}, "item": item, "recipe": recipe, "landOwned": True}, b.rules)
        if block or total <= 0 or total > cash:
            return
        v, basis, why = annual(typ, size, total, 0, item, recipe, b)
        if basis != "추정" and v > 0:
            rows.append({"type": typ, "size": size, "item": item, **({"recipe": recipe} if recipe else {}), "costWithoutLand": round(total),
                         "dailyProfit": round(v / 365), "annualYield": round(v / total, 3),
                         "recovers": gate.recovers(total, v, basis, size, cash), "basis": why, **kw})

    for size in ("small", "medium", "large"):
        for r in b.recipes.values():
            if r.get("facility") in ("farm", "ranch", "orchard", "factory"):
                outs = parse(r["out"])
                if outs:
                    add(r["facility"], size, max(outs, key=lambda k: outs[k] * (b.sell(k) or 0)), r["key"])
    try:
        mo = game.raw_call("get_map_overview")
        deps = [dict(zip(mo["depositCols"], d)) for d in mo["deposits"]]
    except Exception:
        deps = []
    blocks = {}
    for d in sorted(deps, key=lambda d: -(d.get("quality") or 0)):
        typ = "oilwell" if d["resource"] in ("oil", "natural_gas") else "mine"
        if sum(1 for r in rows if r["item"] == d["resource"]) >= 2 * 3:
            continue
        before = len(rows)
        for size in ("small", "medium"):
            add(typ, size, d["resource"], x=d["x"], y=d["y"], quality=d.get("quality"))
        if len(rows) > before:  # 지을 만할 때만 주인이 있는지 확인(조회 절약)
            name = f"{chr(65 + d['y'] // 10)}{d['x'] // 10 + 1}"
            try:
                if name not in blocks:
                    blocks[name] = game.raw_call("get_block", {"block": name})
                cell = next((c for c in blocks[name].get("cells", []) if c[0] == d["x"] and c[1] == d["y"]), None)
                if cell and len(cell) > 6 and "owner:" in str(cell[6]):
                    del rows[before:]
            except Exception:
                pass
    rows.sort(key=lambda r: (not r["recovers"], -r["annualYield"]))  # 남은 기간에 깎이는 가치를 되버는 것 먼저
    out, seen = [], {}
    for r in rows:  # 한 업종이 목록을 다 차지하지 않게
        if seen.get(r["type"], 0) < 3:
            seen[r["type"]] = seen.get(r["type"], 0) + 1; out.append(r)
    return out[:limit]
