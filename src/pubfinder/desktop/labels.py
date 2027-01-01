"""창과 저장 파일에 보이는 이름과 안내 문구."""

from __future__ import annotations

from ..fields import LABELS as FIELD_LABELS  # noqa: F401 - 창 쪽에서 항목 이름도 여기서 가져간다.

# 작업과 논문 한 편의 진행 상태. 조사가 끝난 결과의 상태는 `present.state_of`가 정한다.
JOB_LABELS = {"queued": "대기", "running": "조사 중", "done": "끝남", "failed": "끝내지 못함", "cancelled": "취소함",
              "skipped": "조사 안 함", "stopped": "중간에 멈춤"}

# 저장하는 값은 Aside가 받는 이름 그대로다. 목록에 없는 값(설정 파일에 직접 적은 것)은 그대로 보인다.
EFFORT_LABELS = {"low": "낮음", "medium": "보통", "high": "높음"}

CHECK_LABELS = {
    "settings": "조사 설정(모델·추론 강도)", "preflight": "Aside 준비(CLI·로그인·브라우저)", "version": "Aside 판",
    "daemon_version": "Aside 앱(데몬) 판", "host_profiles": "브라우저 프로필", "repl_page_capture": "화면 다시 열기", "repl_file_capture": "PDF 받기",
    "exec_session_id": "짧은 세션 실행", "model_fallback": "대체 모델로 전환", "session_folder": "세션 폴더",
    "result_file": "결과 파일", "transcript": "모델 응답", "session_list": "세션 목록",
}

# (사유에 든 말, 표에 넣을 짧은 말, 어떻게 하면 되는지). 앞에 있는 것이 먼저 맞는다.
# 잔액 부족은 research_unavailable보다 먼저 본다.
PROBLEMS = [
    ("aside_executable_missing", "Aside CLI를 찾지 못함",
     "Aside CLI를 찾지 못했습니다. Aside를 설치했는지 보고, 다른 곳에 있으면 설정의 CLI 경로를 적으세요."),
    ("aside_not_running", "Aside가 꺼져 있음", "Aside 브라우저가 꺼져 있습니다. Aside 앱을 켜고 다시 하세요."),
    ("aside_account_not_signed_in", "Aside에 로그인하지 않음",
     "Aside CLI가 로그인되지 않았습니다. PowerShell에서 aside login을 실행하고 Aside 앱의 Settings > Account > Devices에서 승인하세요."),
    ("aside_browser_unavailable", "Aside에 연결되지 않음",
     "Aside 브라우저와 연결되지 않았습니다. Aside 앱을 껐다 켜고 다시 하세요."),
    ("aside_daemon_unresponsive", "Aside가 응답하지 않음",
     "Aside 앱은 켜져 있는데 응답하지 않습니다. 잠시 뒤 다시 하고, 그래도 같으면 Aside 앱을 완전히 끄고(트레이 아이콘 포함) 다시 켜세요. "
     "Aside가 정상인데도 계속 나오면 설정 파일 [aside]에 daemon_guard = false를 적으세요."),
    ("aside_daemon_version_mismatch", "Aside 판이 서로 다름",
     "Aside CLI와 Aside 앱(데몬)의 판이 다릅니다. Aside 앱을 완전히 끄고(트레이 아이콘 포함) 다시 켠 뒤 다시 하세요. 그래도 같으면 "
     "PowerShell에서 aside update를 실행하세요."),
    ("session_connection", "Aside에 연결되지 않음",
     "Aside 조사 세션이 브라우저에 연결되지 못했습니다. Aside 앱을 완전히 끄고 다시 켠 뒤 다시 하세요."),
    ("aside_repl_timeout", "Aside 응답이 늦음", "Aside 브라우저 응답이 늦습니다. Aside 앱을 껐다 켜고 다시 하세요."),
    ("aside_version_failed", "Aside CLI를 실행하지 못함",
     "Aside CLI를 실행하지 못했습니다. PowerShell에서 aside --version이 되는지 보세요."),
    ("aside_launch_failed", "Aside CLI를 실행하지 못함",
     "Aside CLI를 실행하지 못했습니다. PowerShell에서 aside --version이 되는지 보세요."),
    ("aside_preflight_timeout", "Aside 응답이 늦음", "Aside 응답이 늦습니다. Aside 앱을 껐다 켜고 다시 하세요."),
    ("aside_repl_", "Aside에 연결되지 않음", "Aside 브라우저와 연결되지 않았습니다. Aside 앱을 껐다 켜고 다시 하세요."),
    ("aside_unavailable", "Aside를 쓸 수 없음", "Aside가 준비되지 않았습니다. 설정 탭에서 점검을 눌러 까닭을 보세요."),
    ("out_of_credit", "모델 잔액 부족",
     "모델 공급자 계정의 잔액(크레딧)이 부족합니다. 공급자 결제 화면에서 충전하거나, 설정 탭의 '주 모델을 못 쓸 때 쓸 모델'에 Aside 앱에 연결한 "
     "다른 모델 이름을 적고 저장하세요."),
    ("research_unavailable", "모델을 쓸 수 없음", "모델을 쓸 수 없습니다. 사용량 한도, 모델 연결, 모델 이름을 확인하세요."),
    ("research_not_started", "조사가 시작되지 않음", "Aside 세션이 시작되지 않았습니다. 잠시 뒤 다시 하세요."),
    ("instructions_unreadable", "지시 파일을 읽지 못함",
     "조사 세션이 지시 파일을 읽지 못했습니다. 설정 파일 [aside]에 instructions_file = false를 적으면 지시를 통째로 보냅니다."),
    ("incomplete", "시간이 넘음", "조사 시간이 넘었습니다. 다시 하거나 설정에서 제한 시간을 늘리세요."),
    ("result_missing", "조사 결과를 받지 못함", "조사가 결과 파일 없이 끝났습니다. 다시 하세요."),
    ("invalid_result", "조사 결과의 형식이 틀림", "조사 결과 형식이 맞지 않았습니다. 다시 하세요."),
    ("unexpected_error", "프로그램 오류", "프로그램 안에서 예상하지 못한 오류가 났습니다. 다시 하세요."),
    ("Aside 모델을 정하세요", "모델을 정하지 않음",
     "설정 탭의 Aside 모델 칸에 모델 이름을 적거나 목록에서 고르고 저장을 누르세요."),
    ("추론 강도를 정하세요", "추론 강도를 정하지 않음", "설정 탭에서 추론 강도를 고르고 저장을 누르세요."),
    ("model_usage_limit", "모델 사용량 한도",
     "모델 공급자의 사용량 한도에 걸렸습니다. 잠시 뒤 다시 하거나, 설정 탭의 '주 모델을 못 쓸 때 쓸 모델'에 쓸 수 있는 다른 모델을 적으세요."),
    ("model_auth", "모델 연결 문제",
     "모델 공급자 연결이나 인증에 문제가 있습니다. Aside 앱 설정에서 그 공급자가 연결돼 있는지, 모델 이름이 Aside에 나온 그대로인지 확인하세요."),
    ("model_error", "모델 오류",
     "모델 공급자가 오류를 냈습니다. 문구를 보고, 모델 이름이 Aside 앱에 나온 이름과 같은지 확인하세요."),
    ("session_record_missing", "세션 기록을 읽지 못함",
     "Aside 세션 기록(session inspect)을 읽지 못했습니다. Aside 판이 바뀌었을 수 있으니 aside update로 최신판을 받거나 pubfinder 새 판을 받으세요."),
    ("done_marker_missing", "점검을 끝까지 하지 못함",
     "모델이 점검 지시를 끝까지 따르지 않았습니다. 다시 하거나 다른 모델로 해 보세요."),
]


def _problem(reason: str) -> tuple[str, str]:
    return next(((short, hint) for key, short, hint in PROBLEMS if key in (reason or "")), ("", ""))


def hint_for(reason: str) -> str:
    """사유에 맞는 안내. 모르는 사유면 빈 문자열."""
    return _problem(reason)[1]


def problem_text(reason: str) -> str:
    """표에 넣을 짧은 까닭. 모르는 사유는 그대로 보인다."""
    return _problem(reason)[0] or str(reason or "")


def item_text(item: dict) -> str:
    """여러 건 표의 '진행' 칸. 조사가 끝났으면 결과의 상태, 끝내지 못했으면 까닭도."""
    state = item.get("state", "")
    if state == "running":
        return item.get("stage") or JOB_LABELS["running"]
    label = (item.get("summary") or {}).get("label") or JOB_LABELS.get(state, state)
    return f"{label} · {problem_text(item['error'])}" if state == "failed" and item.get("error") else label


def run_time(run_id: str) -> str:
    """실행 ID(20261125T170512-…)의 조사 시각. 꼴이 다르면 빈 문자열."""
    if len(run_id or "") < 13 or run_id[8] != "T":
        return ""
    return f"{run_id[0:4]}-{run_id[4:6]}-{run_id[6:8]} {run_id[9:11]}:{run_id[11:13]}"


def elapsed_text(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}분 {rest}초" if minutes else f"{rest}초"


def _range(low: str, high: str) -> str:
    return low if low == high else f"{low}~{high}"


def usage_text(usage: dict | None) -> str:
    """한 건에 드는 시간과 사용료. 이 PC에 남은 기록이 있을 때만 숫자를 적는다."""
    if not usage or not usage.get("count"):
        return "한 건에 몇 분 걸리고, Aside에 연결한 모델의 사용료가 듭니다."
    minutes = _range(*(str(max(1, round(value / 60))) for value in usage["seconds"]))
    each = "한 건에 " if usage["count"] > 1 else ""
    text = f"지금 모델과 추론 강도로 한 지난 {usage['count']}건은 {each}{minutes}분"
    if usage.get("cost") and usage["cost"][1] >= 0.01:
        return f"{text}, {_range(*(f'{value:.2f}' for value in usage['cost']))}달러였습니다(Aside 기록)."
    return f"{text} 걸렸습니다."


def lines_text(errors: list[str], shown: int = 3) -> str:
    """CSV에서 조사하지 못하는 줄의 안내. 많거나 길면 줄여 표와 단추를 밀어내지 않게 한다."""
    lines = [text if len(text) <= 80 else f"{text[:79]}…" for text in errors if "번째 줄: " in text]
    others = [text for text in errors if "번째 줄: " not in text]
    if len(lines) > shown:
        lines = [*lines[:shown], f"외 {len(lines) - shown}줄"]
    return " · ".join([*lines, *others])
