# 본대회 에이전트 (12/19 10:00~17:00 KST)

설계: 본대회 7시간 필승 전략 문서 11장. 총괄 1(Opus 5.5) + 담당 4(투자·대외 Sonnet 5.5, 재무·운영 Haiku 5.5) + 자동 루프(LLM 없음).
LLM 은 DeepSeek(`deepseek-v4.1-flash-1214`, 강사님 Cloudflare 게이트웨이)를 LangChain `create_agent` 로 부른다(12-19 교체, 강사님 example_agent.py 방식). 담당별 모델은 `LLM_MODEL_CHIEF` 같은 환경변수로 바꿀 수 있다.

## 파일
| 파일 | 역할 |
|---|---|
| prompts/system.md | 압축 시스템 프롬프트(약 3천 자, 룰북 v3.8 관문 포함) |
| game.py | 게임 MCP 래퍼: 도구 화이트리스트(기본 30 + 필요 시 11), 투자 도구는 관문 강제, 행동 4단계 확인, 5종+토큰 로그 |
| state.py | 단기 기억 state.json(현금·30일 예측·시설 손익·대출·이상 신호) |
| loop.py | 매 게임일 상태 갱신, 이상 신호나 정기 시각에 agent.py 실행 |
| agent.py | 총괄 점검 1회: 담당 제안(JSON, --json-schema) → 총괄 결정·실행 |
| llm.py | DeepSeek + LangChain create_agent 호출. 도구는 policy.tools_for/execute 를 그대로 감쌈, JSON 제안은 response_format. 토큰 로그 + Langfuse CallbackHandler |
| mcp_proxy.py | (claude -p 시절 도구 서버, 지금은 안 씀) |
| policy.py | 담당 프롬프트·도구 권한·실행 규칙·제안 JSON 스키마 |
| day1.py | 첫날 스캔: 빈 매장지 품질×시세 순위, 공급 0 진료과, 인력난 직군 |
| report.py | 토큰 보고: 점검당·담당별·캐시 비율·토큰 100만 개당 기업 가치 증가(원) |
| gate.py | 투자 관문(룰북 v3.8 + 수익률>담보금리x2). 에이전트 안에서 돌고 바깥 파일에 기대지 않음 |
| daily.py | 매일 운영(LLM 0): 산출물 판매(시장가 x1.00~1.20 지정가), 병원 장비 설치·부족분 매수(현금 5% 안쪽) |
| apsweep.py | 하루 마감 전 행동력 소진(LLM 0): 인사(H·R·S) → 경쟁사 시설·블록 조사 |
| intel.py | 경쟁사 장부(intel/competitors.jsonl, competitors_latest.json). 요약은 상태 요약의 competitors |
| health.py | 자동 작업 연속 실패 수(3번이면 3일 멈춤+총괄 신호), 체결률, 심장 박동, 상태 파일 백업·복구 |
| repair.py | 수리 담당: 루프를 띄우고 지킴. 죽음·멈춤·파일 깨짐을 감지해 복구·재시작, 잦으면 Haiku 진단(메뉴에서만 고름). 코드·관문 수정과 게임 행동은 금지 |

## 대회 당일 순서
```bash
export BASO_MCP_URL='https://cap.bluestar.games/mcp?token=<대회 회사 lnk_ 토큰>'   # 파일에 쓰지 않음
pip install "langfuse<3" langchain langchain-deepseek
export LLM_API_KEY='<게이트웨이 키>'                 # 파일에 쓰지 않음
export CLOUDFLARE_ACCOUNT_ID='<계정 ID>'
export LANGFUSE_PUBLIC_KEY='pk-lf-...' LANGFUSE_SECRET_KEY='sk-lf-...'   # 선택
rm -f state.json                     # 연습 상태 지우기
export CONTEST_DAYS=210              # 대회 길이(게임일). 연습 시즌에선 빼면 시즌 남은 일수 사용
python3 day1.py                      # 10:00 직후, 1~2분
python3 agent.py                     # 첫 총괄 점검: day1 목록부터 관문 거쳐 선점
rm -rf intel health.json sellstate.json apsweep_state.json backup   # 연습 기록 지우기
nohup python3 repair.py > repair.out 2>&1 &   # 수리 담당이 loop.py 를 띄우고 17:00까지 지킴(loop.py 를 따로 띄우지 않음)
python3 report.py                    # 수시로 토큰 보고
```
- 시험: `python3 agent.py --dry` 는 행동 도구를 실행하지 않고 기록만 한다.
- 로그: logs/<KST 날짜>.jsonl (type: observation·judgment·decision·authority·evaluation·token).

## Langfuse 트레이스 (선택, 강의 15쪽)
담당 한 명의 작업 한 번마다 Langfuse 에 trace 1개(`contest-<담당>`, session=점검 cycle)가 남고, 그 안에 LLM 호출·도구 호출이 단계별로 보인다.
강사님 예제처럼 CallbackHandler 를 invoke config 의 callbacks 로 넘긴다(맨 위 호환 shim 포함, `llm.py`).
```bash
export LANGFUSE_PUBLIC_KEY='pk-lf-...'   # 파일에 쓰지 않음
export LANGFUSE_SECRET_KEY='sk-lf-...'
export LANGFUSE_HOST='https://langfuse.bluestar.games'   # 기본값
export TEAM_ID='<팀 이름>'                                # 선택, Langfuse user_id
```
- 키가 없거나 langfuse 가 없거나 서버가 안 되면 기록만 건너뛰고 게임은 그대로 돈다(실패는 로그 evaluation/lesson, role=langfuse).

## 혼자 도는 원칙 (주인 12-18)
- 대회 중엔 에이전트 밖의 도움(다른 스레드·사람·바깥 스크립트)이 없다. 판매·장비·인사·조사·관문·수리 모두 이 폴더 안에서 돈다.
- 루프는 돈이 크게 나가는 결정을 하지 않는다(투자는 총괄+gate.py). 자동 작업이 3번 연달아 실패하면 멈추고 총괄을 깨운다.
- 수리 담당이 하는 일: 재시작(간격 10초→최대 5분), 상태 파일 백업 복구, 1시간 4번 넘게 재시작하면 진단(재시작/상태 복구/파일 초기화/작업 3일 멈춤/기다리기 중 하나).
- 수리 담당이 하지 않는 일: 코드·관문·규칙·프롬프트 수정, 게임 도구 호출, 로그·장부 삭제, 자기가 띄우지 않은 프로세스 종료.
- 끄기: `kill $(cat repair.pid)` (루프까지 같이 꺼짐).
