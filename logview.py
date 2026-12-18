#!/usr/bin/env python3
"""로그 보기(주인 @실행 12-18, LLM 0토큰, DB 없음): 원본 logs/*.jsonl 은 그대로 두고 사람이 읽는 한국어 요약을 만든다.
- python3 logview.py day [YYYY-MM-DD]  → logs/view/<날짜>.md (현금·가치·순위·토큰 비용, 결정·차단·오류·복구·자동 작업)
- python3 logview.py scores           → logs/view/scores.md (예측 대비 실제: 투자, 현금 예측)
- python3 logview.py tail [N]          → 최근 N줄 한국어 한 줄씩(화면 출력)
- python3 logview.py find 단어 [N]      → 시설 id·품목·도구 이름 등으로 찾기(최근 N줄)
루프가 게임일마다 day·scores 를 새로 쓴다(update())."""
import os, sys, json, glob, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")
VIEW = os.path.join(LOG_DIR, "view")
WON = 1400
ROLE = {"chief": "총괄", "executor": "실행", "daily": "매일", "apsweep": "마감", "doctor": "복구", "auto": "자동", "staffing": "부서",
        "idle": "감원", "scorer": "채점", "strategy": "신사업", "finance": "재무", "deal": "대외"}


def won(v):
    try:
        v = float(v) * WON
    except Exception:
        return str(v)
    return f"{v / 1e8:,.1f}억 원" if abs(v) >= 1e8 else f"{v / 1e4:,.0f}만 원"


def kst_today():
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)).strftime("%Y-%m-%d")


def read(date=None):
    files = [os.path.join(LOG_DIR, f"{date}.jsonl")] if date else sorted(glob.glob(os.path.join(LOG_DIR, "20*.jsonl")))[-2:]
    out = []
    for p in files:
        try:
            for line in open(p, errors="replace"):
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
        except FileNotFoundError:
            pass
    return out


def kind(r):
    t, st = r.get("type"), r.get("subtype")
    if r.get("result") in ("차단", "불통과") or (t == "authority" and r.get("rule") and r.get("result") not in ("통과", "pass", None)):
        return "차단"
    if t == "authority":
        return "결정" if r.get("result") in ("통과", "pass") else None
    if t == "decision" and r.get("ok") is False:
        return "오류"
    if st in ("doctor", "alert"):
        return "복구"
    if st == "lesson" and ("실패" in str(r.get("note")) or "오류" in str(r.get("note"))):
        return "오류"
    if st in ("score", "lesson"):
        return "채점·교훈"
    if t == "decision" and r.get("role") in ("chief", "executor", "staffing", "idle"):
        return "결정"
    if t == "decision":
        return "자동 작업"
    if t == "token":
        return "비용"
    return None


def line(r):
    day = r.get("day") or r.get("gameDay") or (str(r.get("cycle") or "")[1:].split("-")[0]) or ""
    hm = str(r.get("t", ""))[11:16]
    who = ROLE.get(r.get("role"), r.get("role") or "")
    tool = r.get("tool") or ""
    what = r.get("why") or r.get("note") or r.get("summary") or r.get("action") or r.get("subject") or r.get("rule") or r.get("event") or ""
    if r.get("type") == "authority" and r.get("subject"):
        what = f"{r['subject']}"
    if r.get("used") is not None:
        what = ", ".join(map(str, r["used"])) or "할 일 없음"
    res = r.get("result")
    tail = ""
    if r.get("ok") is True:
        tail = " → 성공"
    elif res in ("차단", "불통과") and isinstance(r.get("gate"), dict):
        bad = [f"{k}: {v.get('note')}" for k, v in r["gate"].items() if isinstance(v, dict) and not v.get("pass")]
        tail = " → 차단: " + " / ".join(bad)[:240]
    elif r.get("ok") is False or res in ("차단", "불통과"):
        tail = f" → 실패/차단: {str(res if res not in ('차단', '불통과') else r.get('rule'))[:160]}"
    if r.get("subtype") == "score":
        sc = r.get("score") or {}
        what = f"{r.get('kind')} {r.get('key')}: 예측 {sc.get('monthlyProfit', sc.get('forecast'))} / 실제 {sc.get('actual')} → {sc.get('verdict')}"
    return f"{day}일차 {hm} [{who}] {tool + ' ' if tool else ''}{str(what)[:220]}{tail}".replace("\n", " ")


def day_view(date=None):
    date = date or kst_today()
    rs = read(date)
    groups = {k: [] for k in ("결정", "차단", "오류", "복구", "채점·교훈", "자동 작업")}
    cost = 0.0; last = None
    for r in rs:
        k = kind(r)
        if r.get("type") == "observation" and r.get("cash") is not None:
            last = r
        if k == "비용":
            cost += r.get("costUsd") or 0
        elif k:
            groups[k].append(line(r))
    head = [f"# 로그 요약 {date} (KST)", ""]
    if last:
        head.append(f"- 현금 {won(last.get('cash'))}, 가치 {won(last.get('value')) if last.get('value') else '-'}, 순위 {last.get('rank', '-')}, {last.get('day', '')}일차 기준")
    head.append(f"- 오늘 LLM 비용 {cost:,.2f}달러(약 {cost * WON:,.0f}원), 기록 {len(rs)}줄")
    head.append(f"- 결정 {len(groups['결정'])} · 차단 {len(groups['차단'])} · 오류 {len(groups['오류'])} · 복구 {len(groups['복구'])}")
    body = []
    for k, xs in groups.items():
        body += ["", f"## {k} ({len(xs)})"] + [f"- {x}" for x in xs[-200:]]
    os.makedirs(VIEW, exist_ok=True)
    p = os.path.join(VIEW, f"{date}.md")
    open(p + ".tmp", "w").write("\n".join(head + body) + "\n"); os.replace(p + ".tmp", p)
    return p


def scores_view():
    try:
        sc = json.load(open(os.path.join(HERE, "scores.json")))
    except Exception:
        sc = {"invest": {}, "cash": {}}
    out = ["# 예측 대비 실제", "", "## 투자(30게임일 뒤 시설 30일 순이익)", "",
           "| 결정일 | 시설 | 예상 월 순이익 | 실제 | 오차 | 판정 |", "|---|---|---|---|---|---|"]
    for k, r in sorted(sc.get("invest", {}).items(), key=lambda kv: kv[1].get("day", 0)):
        out.append(f"| {r.get('day')} | {r.get('type')} ({r.get('x')},{r.get('y')}) | {won(r.get('monthlyProfit'))} | "
                   f"{won(r['actual']) if r.get('actual') is not None else '-'} | {r.get('error', '-')} | {r.get('verdict')} |")
    out += ["", "## 현금 예측(30일 전 예측 vs 실제, 그사이 투자액은 되더함)", "",
            "| 예측일 | 예측 | 실제 | 더한 투자 | 오차 | 판정 |", "|---|---|---|---|---|---|"]
    for k, r in sorted(sc.get("cash", {}).items(), key=lambda kv: int(kv[0])):
        out.append(f"| {k} | {won(r['forecast'])} | {won(r['actual'])} | {won(r.get('investAdded', 0))} | {r.get('error')} | {r.get('verdict')} |")
    os.makedirs(VIEW, exist_ok=True)
    p = os.path.join(VIEW, "scores.md")
    open(p + ".tmp", "w").write("\n".join(out) + "\n"); os.replace(p + ".tmp", p)
    return p


def tail(n=30, word=None):
    rs = [r for r in read() if kind(r) and kind(r) != "비용"]
    if word:
        rs = [r for r in rs if word in json.dumps(r, ensure_ascii=False)]
    return [line(r) for r in rs[-n:]]


def update():
    return day_view(), scores_view()


if __name__ == "__main__":
    a = sys.argv[1:] or ["tail"]
    if a[0] == "day":
        print(day_view(a[1] if len(a) > 1 else None))
    elif a[0] == "scores":
        print(scores_view())
    elif a[0] == "find" and len(a) > 1:
        print("\n".join(tail(int(a[2]) if len(a) > 2 else 50, a[1])))
    else:
        print("\n".join(tail(int(a[1]) if len(a) > 1 else 30)))
