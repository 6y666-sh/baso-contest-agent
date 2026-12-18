#!/bin/bash
# 대회 시작 명령 하나(주인 @실행 12-18). 사용: export BASO_MCP_URL='…token=…'; bash contest_start.sh [끝시각 HH:MM, 기본 17:00]
# 하는 일: 연습 상태 치우기 → 끝 시각(KST) 설정 → 첫날 스캔 → 잠자기 막고 수리 담당(루프 포함) 띄우기
set -e
cd "$(dirname "$0")"
[ -n "$BASO_MCP_URL" ] || { echo "BASO_MCP_URL 이 없습니다"; exit 1; }
if [ "$LLM_BACKEND" = "api" ]; then
  # API 방식: ant auth login 프로필(키 불필요) 또는 ANTHROPIC_API_KEY. 값은 출력하지 않는다
  python3 -c "import anthropic" || { echo "pip install -U anthropic 필요"; exit 1; }
  (ant auth status >/dev/null 2>&1 || [ -n "$ANTHROPIC_API_KEY" ]) || { echo "API 인증 없음: ant auth login 또는 export ANTHROPIC_API_KEY"; exit 1; }
  claude --version >/dev/null 2>&1 || echo "참고: claude 없음 → API 인증 오류 때 넘어갈 구독 방식 없음"
else
  claude --version >/dev/null || { echo "claude 로그인 확인 필요"; exit 1; }
fi
END_HM="${1:-17:00}"
export CONTEST_END=$(python3 -c "
import datetime as d; k=d.timezone(d.timedelta(hours=9)); n=d.datetime.now(k); h,m=map(int,'$END_HM'.split(':'))
print(int(n.replace(hour=h,minute=m,second=0,microsecond=0).timestamp()))")
unset CONTEST_DAYS
# 연습 기록은 지우지 않고 옮겨 둔다
A="archive/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$A"
for f in state.json health.json heartbeat.json sellstate.json apsweep_state.json exitrules.json intel backup loop.out repair.out; do
  [ -e "$f" ] && mv "$f" "$A/" || true
done
[ -f repair.pid ] && kill "$(cat repair.pid)" 2>/dev/null && sleep 3 || true
python3 day1.py | head -c 1500; echo
# caffeinate: 화면·시스템·디스크 잠자기 막기(전원 연결 필수). 수리 담당이 loop.py 를 띄우고 첫 점검을 바로 돈다
nohup caffeinate -dimsu python3 repair.py > repair.out 2>&1 &
sleep 2
echo "시작: repair PID $(cat repair.pid 2>/dev/null), 끝 $END_HM KST (CONTEST_END=$CONTEST_END)"
