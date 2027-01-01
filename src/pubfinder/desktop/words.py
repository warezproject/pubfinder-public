"""창에 보이는 말. 짧고 친절하게, '~해요'로 적는다.

기록·명령줄·엑셀에 쓰는 말(`present`)은 그대로 두고 창에서는 `say`로 바꿔 보인다. 뜻은 원래 말과 같아야 하고, 더 세게 말하지 않는다.
"""

from __future__ import annotations

import errno
import re
import time
from typing import Any, Iterable, NamedTuple

from ..present import (
    CAPTURE_PROBLEMS,
    NO_MATCH,
    SHORT_QUOTE,
    FieldView,
    comparison,
    state_of,
)
from ..query import QueryError, make_query
from ..runner import LEFT_RUNNING

# 저장하는 값은 Aside가 받는 이름 그대로다. 목록에 없는 값(설정 파일에 직접 적은 것)은 그대로 보인다.
EFFORT_LABELS = {"low": "낮음", "medium": "보통", "high": "높음"}
EFFORT_WORDS = {"low": "짧게 찾아봐요. 시간과 사용료가 적게 드는 편이에요.", "medium": "중간만큼 찾아봐요. 시간과 사용료도 중간쯤이에요.",
                "high": "오래 찾아봐요. 시간과 사용료가 많이 드는 편이에요."}
MODEL_NAMES = {"claude-code/claude-sonnet-5-6": "Claude 계정으로 쓰는 Claude Sonnet 5.6이에요.",
               "anthropic/claude-sonnet-5-6": "Anthropic API로 쓰는 Claude Sonnet 5.6이에요."}
MODEL_SHORT = {"claude-code/claude-sonnet-5-6": "Claude Sonnet 5.6(Claude 계정)", "anthropic/claude-sonnet-5-6": "Claude Sonnet 5.6(Anthropic API)"}
FIELD_NAMES = {"venue_name": "행사명", "presentation_date": "발표일", "event_start": "시작일", "event_end": "종료일", "organizer": "주관",
               "location": "장소", "host_country": "개최국", "conference_scope": "국내·국제", "title_ko": "한글 제목", "title_en": "영문 제목",
               "observed_authors": "저자", "session": "발표 세션", "presentation_time": "발표 시각"}
ROLE_NAMES = {"1차 조사": "첫 번째 조사", "2차 조사": "두 번째 조사", "확인 조사": "한 번 더 한 조사"}
# 조사 기록(trail)의 목적 → 그 페이지가 무엇인가.
PLACES = {"identify_event": "학술대회 홈페이지", "program": "발표 일정표", "date": "날짜를 본 페이지", "presentations": "논문 목록",
          "session": "발표 세션 페이지"}
WELCOME = "논문이 학술대회에서 언제 발표됐는지 AI가 찾아요"
VENUE_ONLY = "학술대회에서 발표한 논문만 찾을 수 있어요. 학술지 논문은 찾지 못해요."
ASIDE_BUSY = ("Aside는 쓰지 말아 주세요", "조사하는 동안 쓰면 엉킬 수 있어요.\n다른 프로그램은 괜찮아요.")
KEEP_OPEN = ("끝나면 알려 드려요", "다른 화면을 봐도 계속 찾아요.\n창을 닫으면 조사도 멈춰요.")
KEEP_DONE = ("끝나면 알려 드려요", "창을 닫으면 멈춰요.\n끝난 논문의 결과는 남아요.")
STOPPING = ("조사를 멈추고 있어요", "Aside에서 하던 일을 마무리하고 있어요. 금방 끝나요.")
ASIDE_OPENING = ("clock", "Aside를 켜고 있어요", "켜지면 바로 시작할 수 있어요.", "blue")
# 지금 시작하면 바로 실패할 때 시작 단추 아래에 보일 말.
NOT_READY = {"closed": "Aside를 켠 뒤에 다시 눌러 주세요.", "missing": "Aside를 설치하거나 위치를 고른 뒤에 다시 눌러 주세요.",
             "no_cli": "Aside CLI를 설치하거나 위치를 고른 뒤에 다시 눌러 주세요."}
LOOK = "같은 논문인지 근거를 열어 봐 주세요."
# Aside의 상태(`Controller.aside`) → (그림, 머리말, 설명, 색). 켜져 있거나 알 수 없으면 조사 중에 쓰지 말라고 부탁한다.
_ASIDE = {"closed": ("alert", "Aside가 꺼져 있어요", "Aside를 먼저 켜 주세요.", "warn"),
          "missing": ("alert", "Aside가 필요해요", "AI가 Aside 브라우저로 논문을 찾아요.\n이미 설치했으면 위치를 골라 주세요.", "warn"),
          "no_cli": ("alert", "Aside CLI가 필요해요", "Aside의 Settings > Developers에서 설치해 주세요.\n이미 설치했으면 위치를 골라 주세요.", "warn")}
ASIDE_SITE, ASIDE_CLI_SITE = "https://aside.com", "https://docs.aside.com/help/developers"
ASIDE_BACK = ("check", "Aside가 켜졌어요", "이제 조사할 수 있어요.", "ok")
ASIDE_ON = ("check", "Aside가 켜져 있어요", "AI가 Aside 브라우저로 찾아요.\n조사하는 동안에는 쓰지 말아 주세요.", "ok")  # 처음 준비할 때


def aside_note(state: str) -> tuple[str, str, str, str]:
    """시작하기 전에 보일 말."""
    return _ASIDE.get(state, ("ban", *ASIDE_BUSY, "muted"))


def aside_status(state: str) -> tuple[str, str, str, str]:
    """설정에 보일 말. 점검한 적이 없을 때 쓴다."""
    if state == "open":
        return "check", "Aside가 켜져 있어요", "잘 되는지 한번 점검해 보세요.", "ok"
    return _ASIDE.get(state, ("search", "아직 점검하지 않았어요", "조사할 준비가 됐는지 확인해 드려요.", "blue"))


def setup_words(state: str) -> str:
    """처음 준비 화면의 설명. 먼저 할 일이 있으면 그것부터 적는다."""
    first = {"closed": "Aside를 켜고 ", "missing": "Aside를 설치하고 ", "no_cli": "Aside CLI를 설치하고 "}.get(state, "")
    return f"{first}하나만 고르면 {'' if first else '바로 '}시작할 수 있어요. 나중에 설정에서 바꿀 수 있어요."


# 기록의 말 → 창의 말 ---------------------------------------------------------------------------------------------------

SAY = {
    # 결과의 뜻(`present.STATES`). 머리말에 이미 적은 것은 되풀이하지 않는다.
    "발표일과 제목을 확인했습니다. 같은 논문인지는 근거를 한 번 열어 확인하세요.": "따로 두 번 찾은 답이 같아요. 같은 논문인지 근거를 한 번 열어 봐 주세요.",
    "이 논문은 찾았지만 발표일은 확인하지 못했습니다.": "논문은 찾았지만 언제 발표했는지는 나오지 않았어요.",
    "이 논문이 발표됐는지는 확인하지 못했습니다.": "이 논문이 발표됐는지는 확인하지 못했어요.",
    "일부 항목만 확인했습니다.": "확인한 것과 확인하지 못한 것을 나눠 적었어요.",
    "두 조사에서 같다고 확인된 항목이 없습니다.": "두 조사의 답이 같은 항목이 없어요.",
    "1차 조사가 이 논문을 찾지 못해 확인하지 않았습니다. 발표하지 않았다는 뜻은 아닙니다.": "발표하지 않았다는 뜻은 아니에요.",
    "페이지 접근이 막혀 확인하지 못했습니다.": "막힌 페이지를 직접 열어 보거나, 나중에 다시 조사해 주세요.",
    "조사를 끝내지 못했습니다. 확인된 값은 없습니다.": "그래서 조사를 끝내지 못했어요. 적은 내용은 그대로 있어요.",
    "조사를 취소했습니다. 확인된 값은 없습니다.": "확인된 값은 없어요. 적은 내용은 그대로 있어요.",
    # 확인하지 못한 까닭(`present.REASON_TEXT`)
    "확인": "확인했어요",
    "1차 조사가 이 논문을 찾지 못함": "첫 번째 조사가 논문을 찾지 못했어요",
    "한쪽 조사만 찾음 · 직접 확인": "한 조사에서만 찾았어요",
    "두 조사 모두 찾지 못함": "두 조사 모두 찾지 못했어요",
    "두 조사의 값이 다름 · 직접 확인": "두 조사의 답이 달라요",
    "두 조사의 값을 같다고 볼 수 없음 · 직접 확인": "두 조사의 답을 같다고 보기 어려워요",
    "두 조사가 함께 확인한 값이 아님 · 직접 확인": "두 조사가 함께 확인한 답이 아니에요",
    "같은 논문인지 확인되지 않음": "같은 논문인지 확인하지 못했어요",
    "행사연도가 입력한 연도와 같은지 확인되지 않음": "입력한 연도의 행사인지 확인하지 못했어요",
    "연도를 알 수 없어 확인하지 않음": "연도를 몰라서 확인하지 않았어요",
    "근거 문장을 원문에서 확인하지 못함": "근거 문장을 페이지에서 확인하지 못했어요",
    "논문·연도·발표일·제목 가운데 확인되지 않은 것이 있어 확인으로 보지 않음": "논문, 연도, 발표일, 제목이 모두 확인되지는 않았어요",
    "나라 코드가 없음": "나라 코드가 없어요",
    "나라 코드의 꼴이 틀림": "나라 코드가 올바르지 않아요",
    "개최국이 분명하지 않음": "어느 나라인지 분명하지 않아요",
    "개최국을 직접 밝힌 문장이 없음": "나라를 직접 적은 문장이 없어요",
    "온라인으로만 연 행사": "온라인으로만 연 행사예요",
    "개최국이 여럿임": "나라가 여럿이에요",
    "개최국이 정해지지 않음": "나라가 정해지지 않았어요",
    "나라 이름 없는 한글 장소를 한국으로 보는 설정이 꺼져 있음": "나라 이름이 없어요. 설정에서 '한글 장소는 한국으로 보기'를 켜고 다시 조사하면 한국으로 봐요",
    "국내·국제 성격을 밝힌 문장이 없음": "국내인지 국제인지 적은 문장이 없어요",
    "국내 행사인지 국제 행사인지 분명하지 않음": "국내인지 국제인지 분명하지 않아요",
    "조사가 확인하지 못함": "조사에서 확인하지 못했어요",
    "한쪽 조사만 찾음 · 확인 조사도 찾지 못함": "한 조사에서만 찾았고, 한 번 더 찾아도 나오지 않았어요",
    "한쪽 조사만 찾음 · 확인 조사의 값은 다름 · 직접 확인": "한 조사에서만 찾았고, 한 번 더 찾은 답은 달라요",
    "날짜의 연도가 행사연도와 맞는지 확인되지 않음 · 직접 확인": "날짜의 연도가 행사 연도와 맞는지 확인하지 못했어요",
    # 근거 문장을 원문에서 확인하지 못한 까닭
    CAPTURE_PROBLEMS["blocked"]: "페이지가 막혀서 다시 열지 못했어요",
    CAPTURE_PROBLEMS["too_large"]: "파일이 커서 다시 열지 못했어요",
    CAPTURE_PROBLEMS["parse_failed"]: "PDF를 읽지 못했어요",
    CAPTURE_PROBLEMS["empty"]: "다시 연 페이지에 글이 없어요",
    CAPTURE_PROBLEMS["redirect_pending"]: "페이지가 다 열리지 않아 비교하지 못했어요",
    CAPTURE_PROBLEMS["access_failed"]: "페이지를 다시 열지 못했어요",
    CAPTURE_PROBLEMS["unsafe"]: "주소를 확인할 수 없어 다시 열지 않았어요",
    CAPTURE_PROBLEMS["deadline_exceeded"]: "시간이 모자라 다시 열지 못했어요",
    NO_MATCH: "페이지를 다시 열었지만 이 문장이 보이지 않았어요",
    SHORT_QUOTE: "문장이 짧아서 페이지와 비교하지 못했어요",
    "글자를 읽을 수 없는 PDF라 견주지 못함": "글자를 읽을 수 없는 PDF라 비교하지 못했어요",
    "근거 주소가 많아 다시 열지 않음": "근거가 많아서 이 페이지는 다시 열지 않았어요",
    "다시 열지 않음": "이 페이지는 다시 열지 않았어요",
    # 주의 글(`present.notices`)
    LEFT_RUNNING: "Aside에 아직 도는 작업이 있을 수 있어요. Aside를 열어 남은 작업이 있으면 멈춰 주세요.",
    "확인 조사의 값을 맞춰 보지 못해, 한쪽 조사만 찾은 항목은 확인하지 못했습니다.":
        "한 번 더 찾은 답을 비교하지 못해서, 한 조사에서만 찾은 것은 확인하지 못했어요.",
    "확인 조사를 끝내지 못해, 한쪽 조사만 찾은 항목은 확인하지 못했습니다.":
        "한 번 더 찾기를 끝내지 못해서, 한 조사에서만 찾은 것은 확인하지 못했어요.",
    "두 조사의 값을 맞춰 보지 못해, 글자가 똑같은 값만 확인으로 보았습니다.":
        "두 조사의 답을 비교하지 못해서, 글자가 똑같은 답만 확인으로 봤어요.",
    "확인한 발표일의 연도가 입력한 연도와 다릅니다. 같은 논문인지 근거를 열어 확인하세요.": f"발표일의 연도가 입력한 연도와 달라요. {LOOK}",
    "연도를 알 수 없어 개최국과 국내·국제 구분은 확인하지 않았습니다. 연도를 적고 다시 조사하면 확인합니다.":
        "연도를 몰라서 개최국과 국내·국제는 확인하지 않았어요. 연도를 적고 다시 조사하면 확인해요.",
}
_PATTERNS = (
    (re.compile(r"발표일은 확인했습니다\. 제목은 (\S+) 제목만 확인해 입력한 제목과 견주지 못했습니다\. .*"),
     r"제목은 \1 제목만 확인해서 입력한 제목과 비교하지 못했어요. " + LOOK),
    (re.compile(r"발표일은 확인하지 못했고, 찾은 제목도 입력한 제목과 다릅니다\. .*"), "찾은 제목도 입력한 제목과 달라요. " + LOOK),
    (re.compile(r"발표일은 확인하지 못했고, 제목도 입력한 제목과 견주지 못했습니다\. .*"), "제목도 입력한 제목과 비교하지 못했어요. " + LOOK),
    (re.compile(r"접근이 막혀 다시 열지 못한 근거 주소가 (\d+)개 있습니다\."), r"페이지가 막혀서 다시 열지 못한 근거가 \1개 있어요."),
    (re.compile(r"(\S+) 모델을 쓸 수 없어\((.+?)\) 대체 모델 (\S+?)로 바꿔 조사했습니다\."), r"앞 모델을 쓸 수 없어서(\2) 다른 모델로 조사했어요: \3"),
)


def say(text: str) -> str:
    """기록에 쓰는 말을 창의 말로. 표에 없는 말은 그대로 둔다."""
    if text in SAY:
        return SAY[text]
    for pattern, shown in _PATTERNS:
        if match := pattern.fullmatch(text):
            return with_model_names(match.expand(shown))
    if text.startswith("확인 조사도 했지만 "):
        return "한 번 더 찾아봤지만 " + say(text.removeprefix("확인 조사도 했지만 "))
    return text


def with_model_names(text: str) -> str:
    """글에 든 모델 이름을 쉬운 이름으로. 모르는 모델은 Aside에 나온 이름 그대로 둔다."""
    for name, short in MODEL_SHORT.items():
        text = text.replace(name, short)
    return text


# 문제와 할 일 ---------------------------------------------------------------------------------------------------------

class Problem(NamedTuple):
    """끝내지 못한 까닭 하나. `short`는 표와 엑셀에, `title`과 `steps`(할 일)는 화면에 보인다."""

    key: str  # 사유에 든 말
    short: str
    title: str
    steps: tuple[str, ...]


_AGAIN = "한 번 더 시도해 주세요."
_RESTART = "Aside를 껐다가 다시 켜 주세요."
_FULL_RESTART = "Aside를 완전히 껐다가 켜 주세요. 작업 표시줄 오른쪽 끝의 아이콘에서도 꺼야 해요."
_IN_FILE = "설정의 '폴더 열기'를 눌러 pubfinder.local.toml을 메모장으로 열고, [aside] 바로 아래 줄에 {}를 적어 주세요."
_CLI_PLACE = ("설정의 'Aside 위치'에 적은 것이 있으면 지워 주세요. 기본 위치에서 다시 찾아요.",
              "그래도 같으면 PowerShell에서 aside --version이 되는지 봐 주세요.")
_NO_ROOM = ("디스크가 가득 참", "디스크에 남은 공간이 없어요", ("필요 없는 파일을 지우고 다시 시도해 주세요.",))
_OTHER_MODEL = "다른 모델이 있으면 설정의 '못 쓸 때 대신 쓸 모델'에 골라 두세요."
# 앞에 있는 것이 먼저 맞는다. 잔액 부족은 research_unavailable보다 먼저 본다.
PROBLEMS = tuple(Problem(*row) for row in (
    ("aside_executable_missing", "Aside CLI를 찾지 못함", "Aside CLI를 찾지 못했어요",
     ("Aside의 Settings > Developers에서 CLI를 설치했는지 봐 주세요.", "다른 곳에 설치했으면 설정의 'Aside 위치'에서 골라 주세요.")),
    ("aside_not_running", "Aside가 꺼져 있음", "Aside가 꺼져 있었어요", ("Aside를 켠 뒤에 다시 시도해 주세요.", f"켜져 있는데도 안 되면 {_FULL_RESTART}")),
    ("aside_account_not_signed_in", "Aside에 로그인하지 않음", "Aside에 로그인해 주세요",
     ("PowerShell을 열어 aside login을 실행해 주세요.", "Aside 앱의 Settings > Account > Devices에서 승인해 주세요.")),
    ("aside_browser_unavailable", "Aside에 연결되지 않음", "Aside와 연결되지 않아요", (_RESTART,)),
    ("aside_daemon_unresponsive", "Aside가 응답하지 않음", "Aside가 응답하지 않아요",
     ("잠시 뒤에 다시 시도해 주세요.", f"그래도 같으면 {_FULL_RESTART}",
      f"Aside를 잘 쓰고 있는데도 계속 나오면 {_IN_FILE.format('daemon_guard = false')}")),
    ("aside_daemon_version_mismatch", "Aside 판이 서로 다름", "Aside의 버전이 서로 달라요",
     (_FULL_RESTART, "그래도 같으면 PowerShell에서 aside update를 실행해 주세요.")),
    ("session_connection", "Aside에 연결되지 않음", "Aside와 연결되지 않아요", (_FULL_RESTART,)),
    ("aside_repl_timeout", "Aside 응답이 늦음", "Aside의 응답이 늦어요", (_RESTART,)),
    ("aside_version_failed", "Aside CLI를 실행하지 못함", "Aside CLI를 실행하지 못했어요", _CLI_PLACE),
    ("aside_launch_failed", "Aside CLI를 실행하지 못함", "Aside CLI를 실행하지 못했어요", _CLI_PLACE),
    ("aside_preflight_timeout", "Aside 응답이 늦음", "Aside의 응답이 늦어요", (_RESTART,)),
    ("aside_repl_", "Aside에 연결되지 않음", "Aside와 연결되지 않아요", (_RESTART,)),
    ("aside_unavailable", "Aside를 쓸 수 없음", "Aside가 준비되지 않았어요", ("설정에서 '점검하기'를 눌러 까닭을 봐 주세요.",)),
    ("out_of_credit", "모델 잔액 부족", "AI 모델의 잔액이 부족해요", ("모델 공급자의 결제 화면에서 충전해 주세요.", _OTHER_MODEL)),
    ("research_unavailable", "모델을 쓸 수 없음", "AI 모델을 쓸 수 없어요",
     ("모델의 사용량 한도가 찼는지 봐 주세요.", "Aside에 그 모델이 연결돼 있는지, 이름이 맞는지 봐 주세요.")),
    ("research_not_started", "조사가 시작되지 않음", "조사가 시작되지 않았어요", ("잠시 뒤에 다시 시도해 주세요.",)),
    ("instructions_unreadable", "지시 파일을 읽지 못함", "Aside가 조사 지시를 읽지 못했어요",
     (_IN_FILE.format("instructions_file = false"), "저장한 뒤에 다시 시도해 주세요.")),
    ("incomplete", "시간이 넘음", "제한 시간이 지났어요", (_AGAIN, "자주 그러면 설정에서 제한 시간을 늘려 주세요.")),
    ("result_missing", "조사 결과를 받지 못함", "조사 결과를 받지 못했어요", (_AGAIN,)),
    ("invalid_result", "조사 결과의 형식이 틀림", "조사 결과를 읽지 못했어요", (_AGAIN,)),
    ("No space left", *_NO_ROOM),
    ("[WinError 112]", *_NO_ROOM),
    ("PermissionError", "결과를 저장하지 못함", "결과를 저장하지 못했어요",
     ("보안 프로그램이 pubfinder를 막고 있는지 봐 주세요.", "그래도 같으면 PC를 껐다가 켠 뒤에 다시 시도해 주세요.")),
    ("unexpected_error", "프로그램 오류", "프로그램에 문제가 생겼어요", (_AGAIN,)),
    ("Aside 모델을 정하세요", "모델을 정하지 않음", "AI 모델을 먼저 정해 주세요", ("설정의 '주로 쓸 모델'을 채워 주세요.",)),
    ("추론 강도를 정하세요", "추론 강도를 정하지 않음", "얼마나 꼼꼼히 찾을지 먼저 정해 주세요", ("설정에서 하나를 골라 주세요.",)),
    ("설정 파일", "설정 파일을 읽지 못함", "설정 파일을 읽지 못했어요",
     ("pubfinder를 껐다가 다시 켜 주세요. 켤 때 무엇이 틀렸는지 알려 드려요.",)),  # 위의 두 글에도 '설정 파일'이 있어 그 뒤에 둔다.
    ("model_usage_limit", "모델 사용량 한도", "AI 모델의 사용량 한도가 찼어요", ("잠시 뒤에 다시 시도해 주세요.", _OTHER_MODEL)),
    ("model_auth", "모델 연결 문제", "AI 모델과 연결되지 않아요",
     ("Aside 설정에서 그 모델이 연결돼 있는지 봐 주세요.", "모델 이름이 Aside에 나온 그대로인지 봐 주세요.")),
    ("model_error", "모델 오류", "AI 모델에서 오류가 났어요", ("잠시 뒤에 다시 시도해 주세요.", "그래도 같으면 모델 이름이 Aside에 나온 그대로인지 봐 주세요.")),
    ("session_record_missing", "세션 기록을 읽지 못함", "Aside의 조사 기록을 읽지 못했어요",
     ("PowerShell에서 aside update를 실행해 주세요.", "그래도 같으면 pubfinder의 새 버전을 받아 주세요.")),
    ("done_marker_missing", "점검을 끝까지 하지 못함", "점검을 끝까지 하지 못했어요", ("다시 점검하거나 다른 모델로 바꿔 주세요.",)),
))


def problem_of(reason: str) -> Problem:
    """사유에 맞는 문제. 모르는 사유면 그 글을 그대로 보인다."""
    reason = str(reason or "")
    return next((problem for problem in PROBLEMS if problem.key in reason), Problem("", reason, "조사를 끝내지 못했어요", (_AGAIN,)))


def problem_line(reason: str) -> str:
    """까닭과 먼저 할 일을 한 줄로."""
    problem = problem_of(reason)
    return f"{problem.title}. {problem.steps[0]}"


def problem_text(reason: str) -> str:
    """표와 엑셀에 넣을 짧은 까닭."""
    return problem_of(reason).short


# 결과의 머리말 --------------------------------------------------------------------------------------------------------

class Head(NamedTuple):
    title: str
    words: str


_TITLES = {"title_differs": "찾은 제목이 입력과 달라요", "date_missing": "발표일을 확인하지 못했어요", "title_missing": "제목을 확인하지 못했어요",
           "event_only": "행사 정보만 확인했어요", "partial": "일부만 확인했어요", "not_verified": "확인된 것이 없어요",
           "not_found": "이 논문을 찾지 못했어요", "blocked": "페이지가 막혀서 확인하지 못했어요", "cancelled": "조사를 멈췄어요"}


NOT_STARTED = "그래서 시작하지 못했어요. 적은 내용은 그대로 있고, 사용료도 들지 않았어요."
# 찾지 못한 논문을 고쳐서 다시 조사할 때 칸 아래에 보일 말.
RETRY_HINTS = {"title": "발표할 때 쓴 제목이나 영문 제목으로 바꿔 보세요.", "venue": "줄여 쓴 이름이면 정식 이름으로 바꿔 보세요."}


def aside_was_closed(reason: str) -> bool:
    """Aside가 꺼져 있어서 멈췄는가. 켜기만 하면 이어서 할 수 있는 것은 이때뿐이다."""
    return "aside_not_running" in str(reason or "")


def not_started(reason: str) -> bool:
    """세션을 하나도 시작하지 않고 멈춘 까닭인가. 사용료가 들지 않았다고 말해도 되는 것은 이때뿐이다."""
    return str(reason or "").startswith("aside_unavailable")


def head_of(result: dict) -> Head:
    """결과 한 건을 한 문장으로. 가장 알고 싶은 것(언제 발표했나, 왜 못 했나)을 먼저 말한다."""
    state, reason = state_of(result), str(result.get("reason") or "")
    date = (result.get("fields") or {}).get("presentation_date") or {}
    day = day_text(str(date.get("value") or "")) if date.get("status") == "adopted" else ""
    if state.key == "verified":
        return Head(f"{day}에 발표했다고 나와요", say(state.detail))
    if state.key == "failed":
        return Head(problem_of(reason).title, NOT_STARTED if not_started(reason) else say(state.detail))
    if state.key in {"title_differs", "title_missing"}:
        return Head(_TITLES[state.key], f"발표일은 {day}로 나왔어요. {LOOK}")
    if state.key == "date_missing" and any((claim or {}).get("value") for claim in (date.get("candidates") or {}).values()):
        return Head(_TITLES[state.key], "논문은 찾았어요. 나온 날짜가 맞는지 근거를 열어 봐 주세요.")
    return Head(_TITLES.get(state.key, state.label), say(state.detail))


DATES = {"presentation_date", "event_start", "event_end"}


def shown(view: FieldView, value: str) -> str:
    """화면에 보일 값. 날짜만 읽기 쉽게 바꾼다(복사하거나 엑셀에 넣는 값은 2026-06-25 그대로다)."""
    return day_text(value) if view.name in DATES else value


def value_line(view: FieldView, result: dict) -> str:
    """목록의 한 줄에 적을 값. 입력한 것과 같으면 그렇게 말하고, 답이 둘이면 둘 다 보인다."""
    if same := same_note(view, result):
        return same
    if view.value:
        return shown(view, view.value)
    answers = [shown(view, value) for value in dict.fromkeys(one.value for one in view.found if one.value)]
    if len(answers) == 2 and max(map(len, answers)) <= 12:
        return f"한 번은 {answers[0]}, 한 번은 {answers[1]}"
    return " / ".join(answers)


def answer_note(view: FieldView, result: dict) -> tuple[str, str]:
    """찾은 답을 어떻게 봐야 하는가 → (말, 색). 색은 ok(믿어도 됨), warn(직접 볼 것), muted(알아 둘 것)."""
    if not view.confirmed:
        return say(view.reason), "warn" if view.found_something else "muted"
    if view.differs:
        return "입력한 제목과 달라요", "warn"
    if view.by_confirmation:
        return "한 번만 나와서 다시 찾았고, 같은 답이 나왔어요", "ok"
    return "따로 두 번 찾은 답이 같아요", "ok"


def source_note(view: FieldView) -> tuple[str, str]:
    """확인한 답의 근거 문장이 페이지에 그대로 있었는가."""
    if view.sourced:
        return "근거 페이지에 이 문장이 있어요", "ok"
    return ("근거 문장을 페이지에서 확인하지 못했어요" if view.quotes else "근거 문장이 없어요"), "warn"


def blocked_text(views: Iterable[FieldView]) -> str:
    """막혀서 다시 열지 못한 근거가 있는 항목과 할 일. 어느 항목인지 모르면 빈 글."""
    names = [FIELD_NAMES.get(view.name, view.label) for view in views
             if any(quote.why == CAPTURE_PROBLEMS["blocked"] for quote in (*view.quotes, *(quote for one in view.found for quote in one.quotes)))]
    return f"{', '.join(names)}의 근거 페이지가 막혀서 다시 열지 못했어요.\n주소를 눌러 직접 봐 주세요." if names else ""


def same_note(view: FieldView, result: dict) -> str:
    """제목이나 저자가 입력과 같을 때의 말."""
    row = comparison(result).get(view.name)
    if not view.confirmed or not row or not row["same"]:
        return ""
    return {"observed_authors": "입력한 저자와 같아요", "title_ko": "입력한 제목과 같아요", "title_en": "입력한 제목과 같아요"}.get(view.name, "")


def spelling_note(view: FieldView, result: dict) -> str:
    """제목이 아닌 항목이 입력과 다를 때의 말."""
    row = comparison(result).get(view.name)
    if not view.confirmed or view.differs or not row or row["same"]:
        return ""
    return "입력과 표기가 달라요. 한글과 영문의 차이일 수 있어요" if view.name == "observed_authors" else "입력과 달라요"


def remark(view: FieldView, result: dict) -> str:
    """목록에서 값 아래에 적을 한마디. 확인했고 근거까지 맞으면 빈 글."""
    answer, source = answer_note(view, result), source_note(view)
    if not view.confirmed:
        return answer[0]
    return ". ".join(filter(None, (answer[0] if answer[1] == "warn" else "", spelling_note(view, result), source[0] if source[1] == "warn" else "")))


def same_people(result: dict) -> str:
    """제목이 다를 때 같은 논문인지 가늠할 단서. 저자가 모두 같을 때만 말한다."""
    row, count = comparison(result).get("observed_authors"), len((result.get("query") or {}).get("authors") or [])
    if not row or not row["same"]:
        return ""
    return f"저자{f' {count}명은 모두' if count > 1 else '는'} 같아요. 제목을 바꿔 발표했거나, 다른 논문일 수 있어요."


# 조사 중 --------------------------------------------------------------------------------------------------------------

STEPS = ("따로 두 번 찾기", "한 조사에서만 찾은 것 한 번 더 찾기", "근거 페이지 다시 열기", "두 답 비교하기")
_STAGES = (
    ("Aside 준비 확인 중", 0, "Aside를 준비하고 있어요", "준비하는 중"),
    ("앞에서 취소한 조사를 마무리하는 중", 0, "멈춘 조사를 마무리하고 있어요", "준비하는 중"),
    ("1차·2차 조사 중", 0, "두 조사가 서로 모르게 찾고 있어요", "찾는 중"),
    ("2차 조사를 다시 하는 중", 0, "두 번째 조사를 다시 하고 있어요", "찾는 중"),
    (r"한쪽만 찾은 항목 (\d+)개 확인 조사 중", 1, r"한 조사에서만 찾은 \1개를 다시 찾고 있어요", "한 번 더 찾는 중"),
    (r"근거 주소 (\d+)개 다시 여는 중", 2, r"페이지 \1개에 근거 문장이 있는지 보고 있어요", "근거 여는 중"),
    ("두 조사 대조 중", 3, "두 조사의 답이 같은지 보고 있어요", "비교하는 중"),
    ("두 조사를 다시 대조 중", 3, "두 조사의 답을 다시 비교하고 있어요", "비교하는 중"),
    ("확인 조사 대조 중", 3, "한 번 더 찾은 답을 비교하고 있어요", "비교하는 중"),
    ("앞 논문이 실패해 잠시 기다리는 중", -1, "앞 논문에서 문제가 생겨 잠시 기다리고 있어요", "잠시 기다리는 중"),
)


def stage_of(stage: str) -> tuple[int, str, str]:
    """진행 글 → (몇 번째 단계, 화면의 말, 목록의 짧은 말). 모르는 글이면 단계는 -1이다."""
    for pattern, step, words, short in _STAGES:
        if match := re.fullmatch(pattern, stage or ""):
            return step, match.expand(words), short
    return -1, stage or "곧 시작해요", stage or "준비하는 중"


_UNFINISHED = {"queued": "기다리는 중", "cancelled": "멈춤", "skipped": "조사 안 함"}  # 조사하다가 멈춘 것과 시작하지 않은 것을 가른다.


def _failed_text(reason: str) -> str:
    """끝내지 못한 까닭을 짧게. 모르는 까닭은 길 수 있어 적지 않는다."""
    problem = problem_of(reason)
    return problem.short if problem.key else "끝내지 못함"


def row_text(summary: dict) -> str:
    """목록의 오른쪽에 적을 결과의 상태."""
    state = summary.get("state", "")
    if state == "failed":
        return _failed_text(summary.get("reason", ""))
    return _UNFINISHED.get(state) or str(summary.get("label") or "")


def item_text(item: dict) -> str:
    """여러 편 목록의 오른쪽에 적을 말."""
    state = item.get("state", "")
    if state == "running":
        return stage_of(item.get("stage") or "")[2]
    if state == "failed":
        return _failed_text(item.get("error", ""))
    if state == "cancelled" and not item.get("summary"):
        state = "skipped"
    return _UNFINISHED.get(state) or row_text(item.get("summary") or {})


def batch_text(total: int, done: int, reason: str = "", *, cancelled: bool = False, look: int = 0, rest: int = 0) -> tuple[str, str]:
    """여러 편 조사가 끝났거나 멈췄을 때의 머리말과 설명.

    `done`은 결과가 나온 논문, `look`은 확인이 필요한 논문, `rest`는 확인됐지만 직접 볼 항목이 남은 논문의 수다. `reason`은 중간에 멈춘 까닭이다.
    """
    left = total - done
    came = f"{total}편 가운데 {done}편의 결과가 나왔어요" if done else "결과가 나온 논문은 없어요"
    if cancelled:
        return "조사를 멈췄어요", "" if total == 1 else f"{came}."
    if reason:
        problem = problem_of(reason)
        so = f"그래서 {total}편 가운데 {done}편까지 하고 멈췄어요." if done else "그래서 조사를 끝내지 못했어요." if total == 1 else \
            "그래서 결과가 나온 논문 없이 멈췄어요."
        return problem.title, so if aside_was_closed(reason) else f"{so} {problem.steps[0]}"  # 켜는 일은 오른쪽 카드가 맡는다.
    if left:
        why = "목록에서 까닭을 보고 이어서 조사할 수 있어요."
        return ("조사를 끝내지 못했어요", why) if total == 1 else (came, f"{left}편은 끝내지 못했어요. {why}")
    notes = [f"확인이 필요한 논문이 {look}편 있어요."] if look else []
    notes += [f"확인된 논문 {rest}편에{'도' if look else ''} 직접 볼 항목이 남았어요."] if rest else []
    return "조사가 끝났어요" if total == 1 else f"{total}편을 모두 조사했어요", " ".join(notes) or "논문을 누르면 자세한 결과가 나와요."


def closing_text(kinds: set[str]) -> tuple[str, str, str]:
    """하던 일이 있는데 창을 닫을 때의 물음(제목, 설명, 닫지 않는 단추)."""
    if "batch" in kinds:
        return ("조사를 멈추고 끝낼까요?", "끝난 논문의 결과는 남아요.\n남은 논문은 다음에 '여러 편 조사'에서 이어서 할 수 있어요."
                + ("\n'한 편 조사'로 찾던 논문은 결과가 남지 않아요." if "search" in kinds else ""), "계속 조사하기")
    if "search" in kinds:
        return "조사를 멈추고 끝낼까요?", "지금 찾고 있는 논문은 결과가 남지 않아요.", "계속 조사하기"
    return "점검을 멈추고 끝낼까요?", "", "계속 점검하기"


# 날짜·시간·사용료 ------------------------------------------------------------------------------------------------------

def day_text(value: str) -> str:
    """2026-06-25 → 2026년 6월 25일. 꼴이 다르면 그대로."""
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value or "")
    return f"{match[1]}년 {int(match[2])}월 {int(match[3])}일" if match else value


def run_time(run_id: str) -> str:
    """실행 ID(20261125T170512-…)의 조사 시각. 꼴이 다르면 빈 글."""
    if len(run_id or "") < 13 or run_id[8] != "T":
        return ""
    return f"{run_id[0:4]}-{run_id[4:6]}-{run_id[6:8]} {run_id[9:11]}:{run_id[11:13]}"


def run_day(run_id: str) -> str:
    """조사한 날(목록의 제목 줄). 올해면 연도를 뺀다."""
    if not run_time(run_id):
        return ""
    day = time.strptime(run_id[:8], "%Y%m%d")
    year = "" if day.tm_year == time.localtime().tm_year else f"{day.tm_year}년 "
    return f"{year}{day.tm_mon}월 {day.tm_mday}일 {'월화수목금토일'[day.tm_wday]}요일"


def run_clock(run_id: str) -> str:
    return run_time(run_id)[11:]


def elapsed_text(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}분 {rest}초" if minutes else f"{rest}초"


def long_text(seconds: float) -> str:
    """여러 편에 걸린 시간. 한 시간이 넘으면 초는 적지 않는다."""
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours}시간 {rest // 60}분" if hours else elapsed_text(seconds)


def _range(low: str, high: str) -> str:
    return low if low == high else f"{low}~{high}"


def span_text(low: float, high: float) -> str:
    """초로 받은 범위를 '4~8분'이나 '1시간 30분~3시간'으로. 한 시간이 넘으면 10분 단위로 적는다."""
    def one(minutes: int) -> str:
        hours, rest = divmod(round(minutes, -1), 60)
        return " ".join(filter(None, (f"{hours}시간" if hours else "", f"{rest}분" if rest else "")))

    first, last = (max(1, round(value / 60)) for value in (low, high))
    return f"{_range(str(first), str(last))}분" if last < 60 else _range(one(first), one(last))


def usage_text(usage: dict | None, count: int = 1) -> tuple[str, str]:
    """드는 시간과 사용료(머리말, 설명). 이 PC에 남은 기록이 있을 때만 숫자를 적는다."""
    if not usage or not usage.get("count"):
        return ("한 편에 몇 분 걸려요" if count > 1 else "몇 분 걸려요"), "Aside에 연결한 AI 모델의 사용료가 들어요."
    low, high = (value * count for value in usage["seconds"])
    words = span_text(low, high)
    if usage.get("cost") and usage["cost"][1] >= 0.01:
        digits = 0 if usage["cost"][1] * count >= 10 else 2  # 어림이라 큰 금액은 소수까지 적지 않는다.
        words += f", {_range(*(f'{value * count:.{digits}f}' for value in usage['cost']))}달러"
    told = f"같은 설정으로 한 지난 {usage['count']}편으로 어림했어요."
    return f"{words}쯤 들어요", told if usage.get("cost") else f"AI 모델의 사용료도 들어요.\n시간은 {told}"


# 입력과 파일 ----------------------------------------------------------------------------------------------------------

_INPUTS = (("논문명이 필요", "논문 제목을 적어 주세요."), ("출처명(학술대회명)이 필요", "학술대회 이름을 적어 주세요."),
           ("저자명이 한 명 이상 필요", "저자를 한 명 이상 적어 주세요."), ("연도 입력에서 4자리", "연도를 4자리로 적어 주세요."),
           ("연도가 둘 이상", "연도를 하나만 적어 주세요."), ("2000자 이내", "제목과 학술대회 이름은 2,000자까지 적을 수 있어요."),
           ("저자는 100명", "저자는 100명까지, 이름은 300자까지 적을 수 있어요."))
_FILES = (("엑셀 파일은 바로", "엑셀 파일은 바로 읽지 못해요. 엑셀에서 'CSV UTF-8' 형식으로 저장해 골라 주세요."),
          ("CSV의 꼴이", "파일을 읽지 못했어요. 엑셀에서 'CSV UTF-8' 형식으로 다시 저장해 골라 주세요."),
          ("CSV가 비어", "파일이 비어 있어요."))


def input_problem(message: str) -> str:
    """입력이 틀린 까닭을 창의 말로."""
    return next((shown for part, shown in _INPUTS if part in message), message)


def field_problems(title: str, venue: str, authors: list[str], year: str) -> dict[str, str]:
    """칸마다 틀린 까닭. 한 번에 모두 보이게 칸을 하나씩 따로 본다."""
    found = {}
    for name, values in (("title", (title, "학술대회", ["저자"], "")), ("venue", ("제목", venue, ["저자"], "")),
                         ("authors", ("제목", "학술대회", authors, "")), ("year", ("제목", "학술대회", ["저자"], year))):
        try:
            make_query(*values)
        except QueryError as exc:
            found[name] = input_problem(str(exc)).removeprefix("연도를 ")  # 연도 칸은 좁고, 이름이 바로 위에 있다.
    return found


class Dropped(NamedTuple):
    """파일에서 뺀 줄."""

    line: int  # 파일의 몇 번째 줄인가. 줄의 문제가 아니면 0
    words: str
    over: int = 0  # 한 번에 조사할 수 있는 편수를 넘어서 뺀 논문의 수


def file_problem(message: str) -> Dropped:
    """CSV에서 뺀 까닭을 창의 말로."""
    if match := re.match(r"(\d+)번째 줄: (.*)", message, re.S):
        return Dropped(int(match[1]), input_problem(match[2]))
    if match := re.match(r"(\d+)번째 줄의 따옴표", message):
        return Dropped(int(match[1]), "따옴표(\")가 맞지 않아요. 고친 뒤 다시 골라 주세요.")
    if match := re.match(r"(\d+)건까지만 받습니다\. (\d+)번째 줄부터 (\d+)건", message):
        return Dropped(int(match[2]), f"한 번에 {match[1]}편까지만 돼요. 이 줄부터는 다른 파일로 나눠 주세요.", int(match[3]))
    if match := re.match(r"첫 줄에서 칸 이름을 찾지 못했습니다: (.*?)\. ", message):
        return Dropped(1, f"첫 줄에 칸 이름이 없어요: {match[1]}. 예시 파일처럼 적고 'CSV UTF-8' 형식으로 저장해 주세요.")
    return Dropped(0, next((shown for part, shown in _FILES if part in message), message))


def write_problem(error: object) -> str:
    """설정 같은 파일을 쓰지 못한 까닭과 할 일."""
    if getattr(error, "errno", None) == errno.ENOSPC or getattr(error, "winerror", None) == 112:
        return "디스크에 남은 공간이 없어요. 필요 없는 파일을 지우고 다시 해 주세요."
    if isinstance(error, PermissionError):
        return "다른 프로그램이 설정 파일을 쓰고 있을 수 있어요. 잠시 뒤에 다시 해 주세요."
    if isinstance(error, FileNotFoundError):
        return "저장할 폴더가 없어요. 지웠거나 다른 곳으로 옮긴 것 같아요."
    return "잠시 뒤에 다시 해 주세요." if isinstance(error, OSError) else "설정 파일을 읽지 못했어요. pubfinder를 껐다가 다시 켜 주세요."


def save_problem(error: object) -> str:
    """저장하지 못한 까닭."""
    said = str(error)
    if "이 폴더에는" in said:
        return "이 폴더에는 저장할 수 없어요. 다른 폴더를 골라 주세요."
    if "저장할 결과를 읽지" in said:
        return "저장할 결과를 읽지 못했어요. 지웠거나 다른 곳으로 옮긴 것 같아요."
    if isinstance(error, PermissionError):
        return "다른 프로그램(엑셀 등)에서 열려 있으면 닫고 다시 저장해 주세요. 그래도 안 되면 다른 폴더에 저장해 주세요."
    return write_problem(error) if isinstance(error, OSError) else said


def open_problem(error: object) -> str:
    """고른 파일을 읽지 못한 까닭."""
    if isinstance(error, FileNotFoundError):
        return "파일이 없어요. 지웠거나 다른 곳으로 옮긴 것 같아요."
    if isinstance(error, PermissionError):
        return "다른 프로그램에서 열려 있으면 닫고 다시 골라 주세요."
    return write_problem(error) if isinstance(error, OSError) else str(error)


def records_text(old: Any) -> str:
    """예전 폴더에서 찾은 기록. '설정과 지난 결과 12편이'처럼 뒤에 '있어요'가 온다."""
    return "설정과 " * old.settings + f"지난 결과 {old.results}편이" if old.results else "설정이"


def brought_text(settings: bool, results: int, unread: bool = False, kept: bool = False, failed: int = 0) -> str:
    """기록을 가져온 뒤의 알림."""
    missed = " 설정 파일은 읽지 못해서 뺐어요." if unread else " 설정은 지금 것을 그대로 써요." if kept else ""
    missed += f" {failed}편은 복사하지 못했어요. 디스크에 남은 공간이 있는지 보고 다시 가져와 주세요." if failed else ""
    if not settings and not results:
        return missed.strip() if failed else f"새로 가져올 기록이 없어요.{missed}"
    return f"{'설정과 ' * (settings and results > 0)}{f'지난 결과 {results}편을' if results else '설정을'} 가져왔어요.{missed}"


def folder_problem(error: object) -> str:
    """폴더를 열지 못한 까닭."""
    return "지웠거나 다른 곳으로 옮긴 것 같아요." if isinstance(error, ValueError) else str(error)


# 점검 ----------------------------------------------------------------------------------------------------------------

# (점검 이름들, 모두 통과했을 때의 말, 까닭을 모르고 실패했을 때의 말). `check.py`가 남기는 이름을 사람이 아는 일로 묶는다.
CHECKS = (
    (("settings",), "모델과 꼼꼼한 정도를 정했어요", "설정이 덜 됐어요"),
    (("preflight", "host_profiles"), "Aside가 켜져 있고 로그인돼 있어요", "Aside가 준비되지 않았어요"),
    (("version", "daemon_version"), "Aside의 버전이 맞아요", "Aside의 버전을 확인하지 못했어요"),
    (("repl_page_capture", "repl_file_capture"), "근거 페이지를 다시 열 수 있어요", "근거 페이지를 다시 열지 못했어요"),
    (("exec_session_id", "model_fallback", "session_folder", "result_file", "transcript", "session_list"), "AI 모델이 답해요",
     "AI 모델의 답을 받지 못했어요"),
)


class Check(NamedTuple):
    tone: str  # ok, warn(조사는 되지만 알아 둘 것), bad
    title: str
    steps: tuple[str, ...] = ()
    code: str = ""  # 물어볼 때 쓸 오류 코드와, 모델 공급자가 보낸 말


_OTHER_ANSWERED = Check("warn", "대신 쓸 모델이 답했어요", ("주로 쓸 모델을 쓸 수 없었어요. 한도나 연결을 봐 주세요.", "그동안은 대신 쓸 모델의 사용료가 들어요."))


def check_rows(report: dict) -> list[Check]:
    """점검 결과를 사람이 아는 일로 묶는다. 실패한 일에는 무엇을 하면 되는지를 붙인다."""
    checks = {str(check.get("name")): check for check in report.get("checks") or []}
    rows = []
    for names, good, bad in CHECKS:
        found = [checks[name] for name in names if name in checks]
        failed = [check for check in found if not check.get("ok")]
        if failed and names[0] == "version" and not checks.get("preflight", {}).get("ok", True):
            continue  # Aside가 준비되지 않아 버전을 못 읽은 것이다. 같은 까닭을 두 번 적지 않는다.
        if not failed:
            rows += [Check("ok", good)] if found else []
            rows += [_OTHER_ANSWERED] if "model_fallback" in names and "model_fallback" in checks else []
            continue
        # 안내는 종류(kind)로 고른다. 공급자 오류 문구 속 낱말이 엉뚱한 안내와 맞지 않게 한다.
        problems = [problem_of(check_reason(check)) for check in failed]
        known = next((problem for problem in problems if problem.key), None)
        rows.append(Check("bad", known.title if known else bad, known.steps if known else (_AGAIN,), _check_code(failed[-1])))
    return rows


def _check_code(check: dict) -> str:
    """실패한 점검의 오류 코드. 모델 공급자가 보낸 말이 있으면 다음 줄에 붙인다."""
    detail = check.get("detail") if isinstance(check.get("detail"), dict) else {}
    reason = str(detail.get("reason") or "")
    kind = detail.get("kind") or (reason if reason.isidentifier() else detail.get("status"))  # 까닭이 글이면 코드로 적지 않는다.
    code = ":".join(str(part) for part in (check.get("name"), kind, detail.get("error_type")) if part)
    said = reason.partition(": ")[2] if str(detail.get("kind") or "").startswith("model_") else ""
    return f"오류 코드  {code}" + (f"\n공급자가 보낸 말  {said}" if said else "")


def check_time(stamp: str) -> str:
    """2027-01-01T21:10:05 → 1월 1일 21:10. 올해가 아니면 연도도 적는다."""
    return f"{run_day(stamp.replace('-', '')[:8] + 'T000000-').rsplit(' ', 1)[0]} {stamp[11:16]}" if len(stamp) >= 16 else ""


def check_reason(check: dict) -> str:
    detail = check.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("kind") or detail.get("reason") or detail.get("status") or "")
    return str(detail or "")


# 지난 결과 거르기 ------------------------------------------------------------------------------------------------------

FILTERS = (("all", "모두"), ("ok", "확인됨"), ("look", "확인 필요"), ("none", "찾지 못함"), ("bad", "끝내지 못함"))
_GROUPS = {"verified": "ok", "not_found": "none", "blocked": "bad", "failed": "bad", "cancelled": "bad"}


def filter_of(state: str) -> str:
    """결과의 상태가 드는 거르기 단추."""
    return _GROUPS.get(state, "look")


def look_text(count: int) -> str:
    """확인된 논문에도 직접 볼 항목이 남았으면 목록에 적는다."""
    return f"볼 항목 {count}개" if count else ""
