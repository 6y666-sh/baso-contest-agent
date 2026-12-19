#!/usr/bin/env python3
"""LLM 호출: DeepSeek(강사님 게이트웨이) + LangChain create_agent + Langfuse(SDK v2) 트레이스.
강사님 예제(example_agent.py)와 같은 방식. 예전 claude -p 판과 run() 의 입력·돌려주는 값은 같아서 agent.py·repair.py 는 그대로 쓴다.

환경변수 (키는 파일에 쓰지 않는다)
    LLM_API_KEY            게이트웨이 API 키 (필수)
    CLOUDFLARE_ACCOUNT_ID  게이트웨이 계정 ID (LLM_BASE_URL 이 없을 때 필수)
    LLM_BASE_URL           (선택) 게이트웨이 주소를 통째로 바꿀 때
    LLM_MODEL              (선택) 모든 담당 기본 모델, 기본 deepseek-v4.1-flash-1214
    LLM_MODEL_CHIEF 등     (선택) 담당별 모델 (CHIEF·INVEST·DEAL·FINANCE·OPS·REPAIR)
    LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST   (선택) 없으면 트레이스만 건너뜀
    TEAM_ID                (선택) Langfuse user_id
"""
import json, os, sys, types
import game

# ── 호환 shim: 반드시 `langfuse` import 보다 먼저 (강사님 예제 그대로) ─────────────────
# Langfuse v2 SDK 는 `langchain.callbacks.base`, `langchain.schema.*` 를 import 하는데 LangChain 1.x 에는 없다.
import langchain_core.agents as _agents
import langchain_core.callbacks.base as _cb
import langchain_core.documents as _docs

for _n in ("langchain.callbacks", "langchain.schema"):
    sys.modules.setdefault(_n, types.ModuleType(_n))
sys.modules["langchain.callbacks.base"] = _cb
sys.modules["langchain.schema.agent"] = _agents
sys.modules["langchain.schema.document"] = _docs
# ──────────────────────────────────────────────────────────────────────────────

from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.tools import StructuredTool
from langchain_deepseek import ChatDeepSeek
from langgraph.errors import GraphRecursionError

ROLES = ("chief", "strategy", "invest", "deal", "finance", "ops", "repair")
_DEFAULT_MODEL = os.environ.get("LLM_MODEL", "deepseek-v4.1-flash-1214")
MODELS = {r: os.environ.get(f"LLM_MODEL_{r.upper()}", _DEFAULT_MODEL) for r in ROLES}
MAX_TURNS = {"chief": 25, "invest": 12, "strategy": 12, "deal": 10, "finance": 6, "ops": 10, "repair": 2}
# 출력 토큰 한도: 생각(reasoning)에도 토큰을 씀. 12-19 6000 에서 총괄 답이 잘림(finish_reason=length).
# 모델 최대 출력 384,000(게이트웨이 /models 기준). LLM_MAX_TOKENS 로 모든 담당을 한꺼번에 바꿀 수 있다.
MAX_TOKENS = {"chief": 128000, "invest": 64000, "deal": 64000, "finance": 64000, "ops": 64000, "repair": 16000}
if os.environ.get("LLM_MAX_TOKENS"):
    MAX_TOKENS = {r: int(os.environ["LLM_MAX_TOKENS"]) for r in MAX_TOKENS}
TIMEOUT = int(os.environ.get("LLM_TIMEOUT", "600"))  # 긴 출력 대비
TEAM_ID = os.environ.get("TEAM_ID", "baso-contest-agent")
os.environ.setdefault("LANGFUSE_HOST", "https://langfuse.bluestar.games")

_tot = {"in": 0, "out": 0, "cr": 0, "cw": 0, "calls": 0, "costUsd": 0.0}
_llm_cache = {}


def _base_url():
    return os.environ.get("LLM_BASE_URL") or (
        "https://gateway.ai.cloudflare.com/v1/"
        f"{os.environ['CLOUDFLARE_ACCOUNT_ID']}/my-tencent/custom-tencent")


def _llm(role):
    if role not in _llm_cache:
        _llm_cache[role] = ChatDeepSeek(model=MODELS[role], api_key=os.environ["LLM_API_KEY"], api_base=_base_url(),
                                        max_tokens=MAX_TOKENS[role], timeout=TIMEOUT, max_retries=2)
    return _llm_cache[role]


def _tools(role):
    """policy.tools_for(담당) 를 LangChain 도구로. 호출은 policy.execute → 권한·관문·4단계 확인·로그가 예전과 같다."""
    import policy
    out = []
    for t in policy.tools_for(role):
        name = t["name"]

        def fn(_name=name, **kw):
            try:
                res = policy.execute(role, _name, kw)
            except Exception as e:
                res = {"error": str(e)[:300]}
            return json.dumps(res, ensure_ascii=False)[:8000]

        schema = t.get("input_schema") or {"type": "object", "properties": {}}
        out.append(StructuredTool.from_function(func=fn, name=name, description=t.get("description") or name,
                                                args_schema=schema))
    return out


def _langfuse_handler(role, cycle, dry):
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return None
    try:
        from langfuse.callback import CallbackHandler
        return CallbackHandler(user_id=TEAM_ID, session_id=cycle or None, trace_name=f"contest-{role}",
                               tags=["contest", role] + (["dry"] if dry else []), timeout=5, max_retries=3)
    except Exception as e:  # 트레이스 실패가 게임을 멈추면 안 된다
        game.log({"type": "evaluation", "subtype": "lesson", "role": "langfuse", "note": f"Langfuse 준비 실패: {e}"[:300]})
        return None


def _text(m):
    c = m.content
    if isinstance(c, str):
        return c
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in c or [])


def run(role, system, prompt, json_schema=None, cycle=None, dry=False):
    """담당 한 명의 작업 한 번. 돌려주는 값은 예전 claude -p JSON 과 같은 키(result, structured_output, usage, is_error ...)."""
    import policy
    policy.DRY = bool(dry) or os.environ.get("AGENT_DRY") == "1"  # 예전엔 mcp_proxy 하위 프로세스가 환경변수로 받던 값
    handler = _langfuse_handler(role, cycle, dry)
    game._lf["llmRole"] = role  # 이 담당 안의 게임 호출 표시
    kw = {"response_format": ToolStrategy(json_schema)} if json_schema else {}
    msgs, err, structured = [], None, None
    try:
        agent = create_agent(_llm(role), _tools(role), system_prompt=system, **kw)
        out = agent.invoke({"messages": [{"role": "user", "content": prompt}]},
                           config={"callbacks": [handler] if handler else [],
                                   "recursion_limit": MAX_TURNS[role] * 2 + 3,
                                   "run_name": f"contest-{role}"})
        msgs = out.get("messages", [])
        structured = out.get("structured_response")
    except GraphRecursionError:
        err = f"최대 턴({MAX_TURNS[role]}) 초과"
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:500]
    finally:
        game._lf["llmRole"] = None
        if handler:
            try:
                handler.flush()
            except Exception:
                pass

    ais = [m for m in msgs if getattr(m, "type", "") == "ai"]
    u_in = sum((getattr(m, "usage_metadata", None) or {}).get("input_tokens", 0) for m in ais)
    u_out = sum((getattr(m, "usage_metadata", None) or {}).get("output_tokens", 0) for m in ais)
    u_cr = sum(((getattr(m, "usage_metadata", None) or {}).get("input_token_details") or {}).get("cache_read", 0) for m in ais)
    result = _text(ais[-1]) if ais else ""
    if structured is not None and not result:
        result = json.dumps(structured, ensure_ascii=False)
    r = {"result": result if not err else (result or err), "structured_output": structured,
         "usage": {"input_tokens": u_in, "output_tokens": u_out, "cache_read_input_tokens": u_cr,
                   "cache_creation_input_tokens": 0},
         "num_turns": len(ais), "total_cost_usd": 0.0, "modelUsage": {MODELS[role]: {"in": u_in, "out": u_out}},
         "is_error": bool(err), "stop_reason": "error" if err else "end_turn"}

    game.log({"type": "token", "role": role, "model": MODELS[role], "in": u_in, "out": u_out, "cacheRead": u_cr,
              "cacheWrite": 0, "turns": r["num_turns"], "costUsd": 0.0, "modelUsage": r["modelUsage"],
              "isError": r["is_error"], "stop": r["stop_reason"]})
    _tot["in"] += u_in; _tot["out"] += u_out; _tot["cr"] += u_cr; _tot["calls"] += 1
    if err:
        game.log({"type": "evaluation", "subtype": "lesson", "role": role, "note": f"LLM 오류: {err[:300]}"})
    return r


def totals():
    return dict(_tot)
