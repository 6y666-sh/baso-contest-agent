#!/usr/bin/env python3
"""토큰 보고(계획 11-4): 점검 1회당·시간당·담당별 토큰, 토큰 100만 개당 기업 가치 증가(원).
사용: python3 report.py [로그파일...]  (기본: logs/*.jsonl)"""
import sys, os, json, glob, collections
HERE = os.path.dirname(os.path.abspath(__file__))
files = sys.argv[1:] or sorted(glob.glob(os.path.join(HERE, "logs", "*.jsonl")))
rows = [json.loads(l) for f in files for l in open(f) if l.strip()]
tok = [r for r in rows if r.get("type") == "token" and r.get("subtype") != "cycle_total"]
cyc = [r for r in rows if r.get("subtype") == "cycle_total"]
obs = [r for r in rows if r.get("type") == "observation" and r.get("role") == "auto" and r.get("value") is not None]
by = collections.defaultdict(lambda: [0, 0, 0, 0, 0])
for r in tok:
    b = by[r["role"]]; b[0] += r["in"]; b[1] += r["out"]; b[2] += r["cacheRead"]; b[3] += r["cacheWrite"]; b[4] += 1
total = sum(b[0] + b[1] + b[2] + b[3] for b in by.values())
print(f"LLM 호출 {len(tok)}회, 총 토큰 {total:,} (입력+출력+캐시 읽기·쓰기)")
for role, b in sorted(by.items()):
    t = sum(b[:4]); print(f"- {role}: {t:,} ({t / max(total, 1):.0%}), 호출 {b[4]}회, 캐시 읽기 비율 {b[2] / max(b[0] + b[2] + b[3], 1):.0%}")
if cyc:
    per = [c["in"] + c["out"] + c["cr"] + c["cw"] for c in cyc]
    print(f"점검 {len(cyc)}회, 1회 평균 {sum(per) // len(per):,} 토큰, 최대 {max(per):,}")
auto = [r for r in rows if r.get("role") == "auto"]
print(f"자동 루프 기록 {len(auto)}회(LLM 0토큰)")
if len(obs) >= 2 and total:
    dv = (obs[-1]["value"] - obs[0]["value"]) * 1400
    print(f"기업 가치 변화 {dv:,.0f}원 → 토큰 100만 개당 {dv / total * 1e6:,.0f}원")
if rows:
    t0, t1 = rows[0]["t"], rows[-1]["t"]
    print(f"기간 {t0} ~ {t1}")
