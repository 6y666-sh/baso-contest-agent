#!/usr/bin/env python3
"""수리 담당: 루프(loop.py)를 띄우고 지키며, 고장 나면 에이전트 안에서 스스로 되살린다. 사람·다른 프로그램 도움 없음.

감지                             | 하는 일
---------------------------------|-------------------------------------------------------------
루프 프로세스가 죽음              | 상태 파일 점검·복구 → 다시 띄움(재시작 간격 점점 늘림: 10초→20→40→…최대 5분)
루프가 멈춤(심장 박동 끊김)       | 총괄 점검 중엔 45분, 그 밖엔 10분 넘게 박동이 없으면 루프를 끄고 다시 띄움
상태 파일이 깨짐(JSON 못 읽음)    | 백업에서 복구, 백업도 없으면 치워 두고 새로 만들게 함
같은 원인으로 1시간 안에 또 죽음   | 최소 30분 쉬고 다시 띄움(주인 @실행 12-18)
5분마다                          | 복구 담당(doctor.py): 판매 빠짐·오류 반복·재고 적체·현금 급감·작업 멈춤·비용 초과를 찾아 정해진 메뉴로 고침
1시간에 재시작 4번 이상           | 진단 담당(Haiku, 도구 없음)에게 오류 기록을 보여 주고 정해진 메뉴에서 하나 고르게 함
                                 |   메뉴: restart / restore_state / reset_file(상태 파일 이름) / disable_task(daily|apsweep|agent, 3일) / wait(분) / none
                                 |   LLM 이 메뉴 밖 답을 내면 무시하고 기본(10분 쉬고 재시작)

하지 않는 일(금지):
- 코드 수정, 관문(gate.py)·규칙·프롬프트 수정
- 게임 도구 호출(돈이 나가는 행동 포함). 수리 담당은 게임 연결 자체를 쓰지 않는다
- 로그·경쟁사 장부(competitors.jsonl) 삭제, 자기가 띄우지 않은 프로세스 종료

사용: nohup python3 repair.py > repair.out 2>&1 &     (loop.py 를 직접 띄우지 말고 이것만 띄운다)
환경변수: REPAIR_LLM=0 이면 진단 담당 없이 기본 규칙만, LOOP_ARGS 로 loop.py 인자 전달(예: --no-llm)."""
import sys, os, time, json, signal, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game, health

HERE = game.HERE
PIDFILE = os.path.join(HERE, "repair.pid")
LOOP_OUT = os.path.join(HERE, "loop.out")
HANG = {"agent": 2700}          # 총괄 점검은 길다
HANG_DEFAULT = int(os.environ.get("REPAIR_HANG", "600"))
CHECK_SEC = int(os.environ.get("REPAIR_CHECK", "30"))
MENU = ("restart", "restore_state", "reset_file", "disable_task", "wait", "none")
TASKS = ("daily", "apsweep", "agent")
SAME_CAUSE_WAIT = 1800
DOCTOR_EVERY = int(os.environ.get("DOCTOR_EVERY", "300"))


def rlog(event, **kw):
    game.set_cycle("repair")
    game.log({"type": "evaluation", "subtype": "repair", "role": "repair", "event": event, **kw})
    print(time.strftime("%H:%M:%S"), event, kw, flush=True)


def start_loop():
    args = [sys.executable, os.path.join(HERE, "loop.py")] + os.environ.get("LOOP_ARGS", "").split()
    out = open(LOOP_OUT, "a")
    p = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT, cwd=HERE, start_new_session=True)
    health.beat("started")
    rlog("루프 시작", pid=p.pid)
    return p


def stop_loop(p):
    """자기가 띄운 루프(와 그 하위 단계)만 끈다."""
    if p.poll() is not None:
        return
    try:
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(timeout=20)
    except Exception:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            pass


def tail(path, n=40):
    try:
        return "".join(open(path, errors="replace").readlines()[-n:])[-4000:]
    except Exception:
        return ""


def diagnose(reason):
    """진단 담당(Haiku): 메뉴에서 하나만 고른다. 실패하면 기본값."""
    default = {"action": "wait", "minutes": 10, "why": "기본 규칙(진단 없음)"}
    if os.environ.get("REPAIR_LLM", "1") == "0":
        return default
    try:
        import llm
        hp = tail(health.PATH, 80)
        prompt = (f"루프 고장: {reason}\n\n최근 루프 출력:\n{tail(LOOP_OUT)}\n\n건강 기록(health.json):\n{hp}\n\n"
                  "원인을 한 줄로 짐작하고 아래 메뉴에서 하나만 골라 JSON 으로 답하라.\n"
                  "restart(바로 재시작) / restore_state(state.json 을 백업으로) / reset_file(file: state.json|health.json|apsweep_state.json|sellstate.json) / "
                  "disable_task(task: daily|apsweep|agent, 3게임일) / wait(minutes: 1~30, 게임 서버·네트워크 문제일 때) / none")
        schema = {"type": "object", "additionalProperties": False, "required": ["action", "why"],
                  "properties": {"action": {"type": "string", "enum": list(MENU)}, "why": {"type": "string"},
                                 "file": {"type": "string"}, "task": {"type": "string"}, "minutes": {"type": "integer"}}}
        system = ("너는 경영 에이전트의 수리 담당이다. 코드·규칙·관문을 고치거나 게임 행동을 할 수 없다. "
                  "정해진 메뉴에서 가장 안전한 것 하나만 고른다. 확실하지 않으면 wait.")
        r = llm.run("repair", system, prompt, json_schema=schema, cycle="repair")
        d = r.get("structured_output") or {}
        if d.get("action") in MENU:
            return d
    except Exception as e:
        rlog("진단 실패", err=str(e)[:200])
    return default


def apply(d, p):
    """진단 결과 적용. 메뉴 밖은 무시. 돌려주는 값: 다시 띄우기 전 쉴 초."""
    a = d.get("action")
    day = (health.heartbeat() or {}).get("day")
    if a == "restore_state":
        b = os.path.join(health.BAK, "state.json")
        if os.path.exists(b):
            import shutil; shutil.copy2(b, os.path.join(HERE, "state.json"))
    elif a == "reset_file" and d.get("file") in ("state.json", "health.json", "apsweep_state.json", "sellstate.json"):
        f = os.path.join(HERE, d["file"])
        if os.path.exists(f):
            os.replace(f, f + f".reset-{int(time.time())}")
    elif a == "disable_task" and d.get("task") in TASKS:
        health.disable(d["task"], day, 3, "수리 담당 진단: " + d.get("why", "")[:200])
    elif a == "wait":
        return 60 * max(1, min(30, int(d.get("minutes") or 10)))
    return 0


def main():
    if os.path.exists(PIDFILE):
        try:
            old = int(open(PIDFILE).read())
            os.kill(old, 0)
            print(f"수리 담당이 이미 돌고 있습니다(PID {old})"); return
        except Exception:
            pass
    open(PIDFILE, "w").write(str(os.getpid()))
    stopping = {"v": False}
    def _term(*_):
        stopping["v"] = True
    signal.signal(signal.SIGTERM, _term); signal.signal(signal.SIGINT, _term)

    fixed = health.check_files()
    if fixed:
        rlog("시작 전 상태 파일 복구", done=fixed)
    p = start_loop()
    restarts = []      # 최근 재시작 시각
    last_sig = {}      # 직전 재시작 원인
    last_doctor = 0
    backoff = 10
    last_files = time.time()
    try:
        while not stopping["v"]:
            time.sleep(CHECK_SEC)
            reason = None
            if p.poll() is not None:
                if p.returncode == 0:
                    rlog("루프 정상 종료(대회 끝)"); break
                reason = f"루프 프로세스 종료(exit {p.returncode})"
            else:
                hb = health.heartbeat() or {}
                lim = HANG.get(hb.get("where"), HANG_DEFAULT)
                if hb and time.time() - hb.get("t", time.time()) > lim:
                    reason = f"심장 박동 {int(time.time() - hb['t'])}초 끊김(단계 {hb.get('where')})"
                    stop_loop(p)
            if time.time() - last_doctor > DOCTOR_EVERY:
                last_doctor = time.time()
                try:  # 복구 담당(탐지·진단·정해진 수리). 따로 프로세스라 죽어도 수리 담당은 안 죽음
                    subprocess.run([sys.executable, os.path.join(HERE, "doctor.py")], timeout=240, cwd=HERE,
                                   stdout=open(os.path.join(HERE, "doctor.out"), "a"), stderr=subprocess.STDOUT)
                except Exception as e:
                    rlog("복구 담당 실행 실패", err=str(e)[:200])
            if time.time() - last_files > 300:
                last_files = time.time()
                fixed = health.check_files()
                if fixed:
                    rlog("상태 파일 복구", done=fixed)
            if not reason:
                if time.time() - (restarts[-1] if restarts else 0) > 1800:
                    backoff = 10  # 30분 무사하면 간격 초기화
                continue
            fixed = health.check_files()
            now = time.time()
            restarts = [t for t in restarts if now - t < 3600] + [now]
            wait = backoff
            sig = health.err_sig(reason + " " + tail(LOOP_OUT, 3)[-200:])
            if p.returncode != 143 and sig == last_sig.get("v") and now - last_sig.get("t", 0) < 3600:
                wait = max(wait, SAME_CAUSE_WAIT)  # 같은 원인으로 또 죽음: 최소 30분 쉬고 다시(주인 @실행 12-18)
                rlog("같은 원인 반복", sig=sig, waitSec=wait)
            last_sig.update(v=sig, t=now)
            if len(restarts) >= 4:
                d = diagnose(reason)
                wait = max(wait, apply(d, p))
                rlog("진단", reason=reason, decision=d, restartsLastHour=len(restarts))
            rlog("재시작", reason=reason, filesFixed=fixed, waitSec=wait, loopTail=tail(LOOP_OUT, 8)[-600:])
            time.sleep(wait)
            backoff = min(300, backoff * 2)
            p = start_loop()
    finally:
        stop_loop(p)
        try:
            os.remove(PIDFILE)
        except Exception:
            pass
        rlog("수리 담당 종료")


if __name__ == "__main__":
    main()
