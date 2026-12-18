# 본대회 에이전트 (12/19 10:00~17:00 KST)

설계: 본대회 7시간 필승 전략 문서 11장. 총괄 1(Opus 5.5) + 담당 4(투자·대외 Sonnet 5.5, 재무·운영 Haiku 5.5) + 자동 루프(LLM 없음).
LLM 은 Claude Code 헤드리스(`claude -p`)로 부른다. API 키 불필요, 로그인된 Claude Code 가 있는 컴퓨터에서 실행.

## 파일
| 파일 | 역할 |
|---|---|
| prompts/system.md | 압축 시스템 프롬프트(약 3천 자, 룰북 v3.8 관문 포함) |
| game.py | 게임 MCP 래퍼: 도구 화이트리스트(기본 30 + 필요 시 11), 투자 도구는 관문 강제, 행동 4단계 확인, 5종+토큰 로그 |
| state.py | 단기 기억 state.json(현금·30일 예측·시설 손익·대출·이상 신호) |
| loop.py | 매 게임일 상태 갱신, 이상 신호나 정기 시각에 agent.py 실행 |
| agent.py | 총괄 점검 1회: 담당 제안(JSON, --json-schema) → 총괄 결정·실행 |
| llm.py | (api: Messages API 수동 도구 루프·캐시 1시간·안전 거절 대체 모델·429/5xx 재시도 4번 뒤 모델 낮춤·401 은 구독으로) |
| llm.py (cli) | `claude -p` 호출(모델·effort·우리 프롬프트로 교체, 내장 도구 끔) + usage·modelUsage 토큰 로그 |
| mcp_proxy.py | 헤드리스 Claude 가 보는 유일한 도구 서버(stdio MCP). 담당별 도구만 노출, 호출은 policy.execute |
| policy.py | 담당 프롬프트·도구 권한·실행 규칙·제안 JSON 스키마 |
| day1.py | 첫날 스캔: 빈 매장지 품질×시세 순위(품질<50·인력 막힘·시세<0.9배는 depositsBlocked 로 뺌), 공급 0 진료과, 인력난 직군 |
| market_scan.py | 빈 시장 스캔(LLM 0): 플레이어 0~1곳 업종, 기준가보다 비싸고 오르는 부족 품목과 만드는 시설·소형 총비용(라인비 x1.2) → scan.json |
| strategy.py | 신사업 부서(Sonnet, 제안만): 스캔·사건·시세로 전략 메모 strategy.json(방향·가설·실험안·지켜볼 것·교훈). 루프가 시작 직후·15게임일마다·실험 판정 때 뒤에서 띄움 |
| executor.py | 실행기: 총괄의 결정 JSON(decisions)을 순서대로 실행. 투자는 관문 다시 거침, 행동은 game.call(하드 규칙) |
| contest_start.sh / contest_stop.sh | 대회 시작(끝 시각 설정·day1·잠자기 방지·수리 담당) / 종료(끄기·최종 보고) |
| report.py | 토큰 보고: 점검당·담당별·캐시 비율·토큰 100만 개당 기업 가치 증가(원) |
| gate.py | 투자 관문(룰북 v3.8 + 수익률>담보금리x2). 에이전트 안에서 돌고 바깥 파일에 기대지 않음 |
| daily.py | 매일 운영(LLM 0): 산출물 판매(시장가 x1.00~1.20 지정가), 병원 장비 설치·부족분 매수(현금 5% 안쪽) |
| apsweep.py | 하루 마감 전 행동력 소진(LLM 0): 인사(H·R·S) → 경쟁사 시설·블록 조사 |
| intel.py | 경쟁사 장부(intel/competitors.jsonl, competitors_latest.json). 요약은 상태 요약의 competitors |
| health.py | 자동 작업 연속 실패 수(3번이면 3일 멈춤+총괄 신호), 체결률, 심장 박동, 상태 파일 백업·복구 |
| repair.py | 수리 담당: 루프를 띄우고 지킴. 죽음·멈춤·파일 깨짐을 감지해 복구·재시작, 잦으면 Haiku 진단(메뉴에서만 고름). 코드·관문 수정과 게임 행동은 금지 |

## 대회 당일 순서
```bash
# LLM 방식: API(권장) — pip install -U anthropic, 그리고 ant auth login(키 불필요) 또는 export ANTHROPIC_API_KEY=... (파일·채팅에 쓰지 않음)
export LLM_BACKEND=api   # 빼면 구독 방식(claude -p). API 인증·크레딧 오류면 자동으로 구독 방식으로 넘어감
export BASO_MCP_URL='https://cap.bluestar.games/mcp?token=<대회 회사 토큰>'   # 파일에 쓰지 않음
claude --version            # Claude Code 로그인 확인(claude 실행 후 /login)
bash contest_start.sh 17:00 # 10:00 직후. 연습 기록 archive/ 로 옮김 → CONTEST_END 설정 → day1 스캔 → caffeinate 로 잠자기 막고 repair.py 시작
bash contest_stop.sh        # 17:00 뒤(또는 중단). 수리 담당·루프 끄고 logs/report-final-*.txt 저장
```
- 전원 어댑터 연결 필수(caffeinate 는 덮개를 닫으면 못 막음). 덮개 열어 두기.
- CONTEST_END(epoch)가 있으면 남은 일수를 시계로 계산하고, 그 시각이 지나면 루프가 스스로 끝난다.
- 회수 관문(gate 10번): 기대 이득 = 월 순이익x보수계수x(남은 일수-준비 기간)/30 - 짓는 순간 깎이는 가치(총액 7%+연 14% 감가, 회사 69 장부 실측). 깎이는 가치의 50% 이상이어야 통과. 증설은 광산·유정·상점만, 실적 나온 뒤.
- 총괄은 결정만(조회+gate_check), 실행은 executor.py. 총괄 점검·대외 단독(메일)은 루프가 뒤에서 띄움(겹침 방지 pid). 총괄은 돈이 걸린 새 신호나 정기 주기에만, 운영 담당은 스크립트로 내림, 재무는 숫자 칸만.
- 블루오션 실험 등급(gate 11번): experiment{가설·시험 기간·성공 기준·수요 근거}, 소형·대출 0·현금 5%·합계 10%·남은 90일+, 기록 experiments.json, 판정 신호 → 총괄 judge_experiment.
- 대본·모방 금지(주인 12-18): 첫 점검부터 총괄이 스캔 결과와 원칙(관문·회수·기대 이득/투자비·희소성)으로 스스로 고른다. 첫 점검은 투자·재무 담당만 동시에 짧게 부르고, 그 뒤엔 필요한 담당만 병렬로 부른다.
- 사용 한도: Opus 가 한도에 걸리면 Sonnet, Sonnet 이 걸리면 Haiku 로 낮춰 다시 부른다(토큰 로그에 실제 모델 기록).
- 30분마다 logs/report-YYYYMMDD-HHMM.txt 에 토큰·가치 보고를 남긴다.
- 시험: `python3 agent.py --dry` 는 행동 도구를 실행하지 않고 기록만 한다.
- 로그: logs/<KST 날짜>.jsonl (type: observation·judgment·decision·authority·evaluation·token).

## 혼자 도는 원칙 (주인 12-18)
- 대회 중엔 에이전트 밖의 도움(다른 스레드·사람·바깥 스크립트)이 없다. 판매·장비·인사·조사·관문·수리 모두 이 폴더 안에서 돈다.
- 루프는 돈이 크게 나가는 결정을 하지 않는다(투자는 총괄+gate.py). 자동 작업이 3번 연달아 실패하면 멈추고 총괄을 깨운다.
- 수리 담당이 하는 일: 재시작(간격 10초→최대 5분), 상태 파일 백업 복구, 1시간 4번 넘게 재시작하면 진단(재시작/상태 복구/파일 초기화/작업 3일 멈춤/기다리기 중 하나).
- 수리 담당이 하지 않는 일: 코드·관문·규칙·프롬프트 수정, 게임 도구 호출, 로그·장부 삭제, 자기가 띄우지 않은 프로세스 종료.
- 끄기: `kill $(cat repair.pid)` (루프까지 같이 꺼짐).
