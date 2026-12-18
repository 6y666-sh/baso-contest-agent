#!/bin/bash
# 대회 끝·중단: 수리 담당(루프 포함) 끄고 최종 보고 저장
cd "$(dirname "$0")"
[ -f repair.pid ] && kill "$(cat repair.pid)" && echo "수리 담당 종료 요청"
sleep 5
# 뒤에서 돌던 총괄 점검·대외·신사업 부서도 끈다(이 폴더의 것만)
pkill -f "$(pwd)/agent.py" 2>/dev/null; pkill -f "$(pwd)/strategy.py" 2>/dev/null
python3 report.py | tee "logs/report-final-$(date +%Y%m%d-%H%M).txt"
