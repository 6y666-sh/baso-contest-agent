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
| llm.py | `claude -p` 호출(모델·effort·우리 프롬프트로 교체, 내장 도구 끔) + usage·modelUsage 토큰 로그 |
| mcp_proxy.py | 헤드리스 Claude 가 보는 유일한 도구 서버(stdio MCP). 담당별 도구만 노출, 호출은 policy.execute |
| policy.py | 담당 프롬프트·도구 권한·실행 규칙·제안 JSON 스키마 |
| day1.py | 첫날 스캔: 빈 매장지 품질×시세 순위, 공급 0 진료과, 인력난 직군 |
| report.py | 토큰 보고: 점검당·담당별·캐시 비율·토큰 100만 개당 기업 가치 증가(원) |
| gatelog.py | 관문(baso-tools/guard.py, 운영 스레드 제작) 로그를 대회 로그로 |

## 대회 당일 순서
```bash
export BASO_MCP_URL='https://cap.bluestar.games/mcp?token=<대회 회사 lnk_ 토큰>'   # 파일에 쓰지 않음
claude --version   # Claude Code 로그인 확인(claude 실행 후 /login)
rm -f state.json                     # 연습 상태 지우기
export CONTEST_DAYS=210              # 대회 길이(게임일). 연습 시즌에선 빼면 시즌 남은 일수 사용
python3 day1.py                      # 10:00 직후, 1~2분
python3 agent.py                     # 첫 총괄 점검: day1 목록부터 관문 거쳐 선점
python3 loop.py                      # 이후 17:00까지 (첫 15게임일은 2일마다, 그 뒤 7일마다 + 이상 신호)
python3 report.py                    # 수시로 토큰 보고
```
- 시험: `python3 agent.py --dry` 는 행동 도구를 실행하지 않고 기록만 한다.
- 로그: logs/<KST 날짜>.jsonl (type: observation·judgment·decision·authority·evaluation·token).
