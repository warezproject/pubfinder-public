"""세션 기록 요약과 실패 분류. 결과 파일이 없을 때 왜 없는지 가르는 데 쓴다.

Aside 1.x는 세션 폴더에 `messages.jsonl`을 남겼다(`summarize`). Aside 2.x(2026-12 확인, CLI 2.26.1220.1820)의
`aside exec` 세션은 저장하지 않는 세션(ephemeral)이라 이 파일이 없다. 2.x에서는 `aside session inspect --json`
(상태·모델·마지막 답·오류)과 계정 DB의 턴 기록(모델·사용량)을 합쳐 같은 꼴로 요약한다(`summarize_session`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# 공급자 사용량·속도 한도 문구.
_USAGE_LIMIT_RE = re.compile(
    r"usage[\s_-]*limit|rate[\s_-]*limit|too many requests|limit has been reached|"
    r"insufficient[\s_-]*quota|quota exceeded|out of credits?\b|\b429\b|"
    r"credit[\s_-]*balance.{0,40}too[\s_-]*low|enforced[\s_-]*spend[\s_-]*limit", re.IGNORECASE)
# 인증·공급자 연결 문제(계정에 모델이 연결되지 않은 경우 포함).
_AUTH_RE = re.compile(
    r"not signed in|unauthorized|authentication failed|\b401\b|authentication_error|permission_error|"
    r"invalid[\s_-]*(?:x-)?api[\s_-]*key|no api key|not available for this account|connect the provider|"
    r"api[\s_-]*key.{0,30}(?:missing|not (?:set|found|configured|provided)|invalid)", re.IGNORECASE)
# 그 가운데 공급자 계정의 잔액(크레딧)이 바닥난 경우. 기다려도 풀리지 않으므로 대체 모델로 바꿀 근거가 된다.
# 2026-11-25 실제 Aside 세션 기록: `400 {"type":"error","error":{"type":"invalid_request_error",
# "message":"Your credit balance is too low to access the Anthropic API. ..."}}`
_CREDIT_RE = re.compile(
    r"credit[\s_-]*balance.{0,40}too[\s_-]*low|out of credits?\b|insufficient[\s_-]*(?:quota|credits?|balance)|"
    r"purchase (?:more )?credits", re.IGNORECASE)
# Aside CLI 2.x와 아직 1.x인 데몬이 함께 돌면 탭 연결은 되는데 조사 세션의 웹소켓이 열리지 않는다(2026-12-07 관측).
# 공급자 문제가 아니므로 대체 모델로 바꾸지 않고 Aside 앱을 다시 켜라고 안내한다.
SESSION_CONNECTION_ERROR = "failed to connect chat websocket"
# 세션을 시작하지 못한 `aside exec`가 표준출력에 남기는 오류 줄(` • Error <문구>`).
_EXEC_ERROR_LINE = re.compile(r"^\s*(?:•\s*)?Error\s+(\S.*)$", re.MULTILINE)
NO_MODEL_WORK = "session_ended_without_model_work"


def clean(text: str) -> str:
    return ANSI.sub("", text or "")


def read_text(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def error_kind(messages: list[str]) -> str:
    text = " ".join(messages)
    if SESSION_CONNECTION_ERROR in text.lower():
        return "session_connection"
    if _USAGE_LIMIT_RE.search(text) or _CREDIT_RE.search(text):
        return "usage_limit"
    if _AUTH_RE.search(text):
        return "auth"
    return "provider_error" if messages else ""


def out_of_credit(summary: dict[str, Any]) -> bool:
    """공급자가 잔액 부족으로 요청을 거절해 모델이 일하지 못하고 끝난 세션인가."""
    errors = " ".join(str(item) for item in summary.get("errors") or [])
    return bool(errors) and bool(_CREDIT_RE.search(errors)) and not str(summary.get("final_text") or "").strip()


# 대체 모델로 넘어가는 까닭과 화면 문구(2026-11-25 사용자 결정: 한도·잔액·연결 문제일 때만).
REFUSAL_TEXT = {"out_of_credit": "잔액 부족", "usage_limit": "사용량 한도", "auth": "공급자 연결·인증 문제"}


def provider_refusal(summary: dict[str, Any]) -> str:
    """공급자가 요청을 거절해 모델이 답을 내지 못하고 끝난 세션이면 그 까닭(out_of_credit·usage_limit·auth).

    모델 이름 오타 같은 다른 오류는 빈 문자열이다. 설정 실수를 다른 공급자 사용료로 덮지 않게 한다.
    """
    errors = [str(item) for item in summary.get("errors") or []]
    if not errors or str(summary.get("final_text") or "").strip():
        return ""
    if out_of_credit(summary):
        return "out_of_credit"
    kind = error_kind(errors)
    return kind if kind in {"usage_limit", "auth"} else ""


def provider_message(text: str) -> str:
    """공급자 오류 줄(`400 {"error": {"message": ...}}`)에서 사람이 읽을 문구만. 꼴이 다르면 앞부분 그대로."""
    text = str(text or "")
    start = text.find("{")
    if start >= 0:
        try:
            value = json.loads(text[start:])
        except ValueError:
            value = None
        error = value.get("error") if isinstance(value, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        if isinstance(message, str) and message.strip():
            return message.strip()[:300]
    return text.strip()[:300]


def _no_model_work(summary: dict[str, Any]) -> bool:
    usage = summary.get("usage") if isinstance(summary.get("usage"), dict) else {}
    if usage.get("total_tokens") is None and summary.get("source") == "session_inspect":
        # 2.x에서 턴 기록을 읽지 못해 토큰 수를 모른다. 답도 도구 호출도 없으면 일하지 않은 것으로 본다.
        return not summary.get("tool_calls") and not str(summary.get("final_text") or "").strip()
    try:
        tokens = int(usage.get("total_tokens") or 0)
    except (TypeError, ValueError):
        return False
    return tokens == 0 and not summary.get("tool_calls") and not str(summary.get("final_text") or "").strip()


def is_start_failure(summary: dict[str, Any]) -> bool:
    """오류만 남기고 모델 토큰·도구 호출·최종 응답 없이 끝난 세션. 조사 시도가 아니라 기동 실패다."""
    errors = summary.get("errors") or []
    if not errors or error_kind([str(item) for item in errors]) in {"usage_limit", "auth", "session_connection"}:
        return False
    return _no_model_work(summary)


def _empty(available: bool, source: str) -> dict[str, Any]:
    return {
        "models": [], "providers": [],
        "usage": {"input": 0, "output": 0, "cache_read": 0, "total_tokens": 0, "cost_total": None},
        "errors": [], "error_kind": "", "final_text": "", "tool_calls": [], "finished": False,
        "available": available, "source": source,
    }


def _add_usage(summary: dict[str, Any], usage: Any, costs: list[float]) -> None:
    usage = usage if isinstance(usage, dict) else {}
    for source, target in (("input", "input"), ("output", "output"), ("cacheRead", "cache_read"),
                           ("totalTokens", "total_tokens")):
        try:
            summary["usage"][target] += int(usage.get(source) or 0)
        except (TypeError, ValueError):
            pass
    cost = usage.get("cost")
    if isinstance(cost, dict) and isinstance(cost.get("total"), (int, float)):
        costs.append(float(cost["total"]))


def _add_assistant(summary: dict[str, Any], item: dict, *, final_on_stop: bool = True) -> None:
    """assistant 메시지 하나의 모델·오류·도구 호출·최종 응답을 요약에 더한다."""
    for key, bucket in (("model", "models"), ("provider", "providers")):
        value = str(item.get(key) or "")
        if value and value not in summary[bucket]:
            summary[bucket].append(value)
    if item.get("stopReason") == "error" or item.get("errorMessage"):
        summary["errors"].append(str(item.get("errorMessage") or "assistant_error")[:500])
    for part in item.get("content") or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "toolCall":
            summary["tool_calls"].append(str(part.get("name") or "")[:100])
        elif part.get("type") == "text" and (item.get("stopReason") == "stop" or not final_on_stop):
            summary["final_text"] = str(part.get("text") or "")


def _settle(summary: dict[str, Any], costs: list[float]) -> dict[str, Any]:
    if costs:
        summary["usage"]["cost_total"] = round(sum(costs), 6)
    summary["error_kind"] = "start_failed" if is_start_failure(summary) else error_kind(summary["errors"])
    if summary["errors"]:
        summary["finished"] = False
    return summary


def summarize(path: Path | None) -> dict[str, Any]:
    """Aside 1.x 세션 기록(messages.jsonl)에서 모델·사용량·오류·최종 응답·도구 호출 이름을 읽는다. 모르는 비용은 None이다."""
    summary = _empty(path is not None, "messages.jsonl")
    if path is None:
        return summary
    costs: list[float] = []
    for line in read_text(Path(path)).splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role == "turn-lifecycle" and item.get("event") == "finished":
            summary["finished"] = True
            continue
        if role != "assistant":
            continue
        _add_assistant(summary, item)
        _add_usage(summary, item.get("usage"), costs)
    return _settle(summary, costs)


def _json_value(text: Any) -> Any:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def summarize_session(info: dict[str, Any] | None, turns: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Aside 2.x 세션을 `summarize`와 같은 꼴로 요약한다.

    `info`는 `aside session inspect --json` 출력({"session", "answer", "error"}), `turns`는 계정 DB(`state.db`)의
    `session_turns` 행(`final_assistant_message`, `token_usage`, `aborted_at`, `abort_reason`)이다. 둘 다 없으면
    읽지 못한 것이다. 턴 기록을 못 읽으면 사용량은 모름(None)이고, 모델은 세션 설정의 모델을 쓴다.
    """
    summary = _empty(info is not None or turns is not None, "session_inspect")
    costs: list[float] = []
    if turns is None:
        summary["usage"]["total_tokens"] = None
    for turn in turns or []:
        _add_usage(summary, _json_value(turn.get("token_usage")), costs)
        messages = _json_value(turn.get("final_assistant_message"))
        for item in messages if isinstance(messages, list) else [messages]:
            if isinstance(item, dict) and item.get("role") == "assistant":
                _add_assistant(summary, item, final_on_stop=False)
        if turn.get("abort_reason"):
            summary["errors"].append(f"aborted:{str(turn['abort_reason'])[:200]}")
    session = (info or {}).get("session") if isinstance((info or {}).get("session"), dict) else {}
    error = (info or {}).get("error")
    if isinstance(error, str) and error.strip() and error.strip()[:500] not in summary["errors"]:
        summary["errors"].append(error.strip()[:500])
    elif isinstance(error, dict) and error:
        summary["errors"].append(json.dumps(error, ensure_ascii=False)[:500])
    answer = (info or {}).get("answer")
    if isinstance(answer, str) and answer.strip():
        summary["final_text"] = answer
    model = session.get("model") if isinstance(session.get("model"), dict) else {}
    if not summary["models"] and str(model.get("modelId") or "") and summary["final_text"].strip():
        # 턴 기록이 없으면 세션 설정의 모델을 쓴다. Aside 2.x는 고른 모델만 쓴다(strictModelSelection).
        summary["models"].append(str(model["modelId"]))
        if model.get("provider"):
            summary["providers"].append(str(model["provider"]))
        summary["model_source"] = "session_settings"
    summary["status"] = str(session.get("status") or "")
    summary["finished"] = summary["status"] in {"idle", "completed"} and bool(summary["final_text"].strip())
    return _settle(summary, costs)


def model_verification(summary: dict[str, Any], requested: str) -> str:
    """기록의 모델 이름이 요청한 `provider/model`의 모델 부분과 같은가(matched·mismatch·unavailable)."""
    models = summary.get("models") or []
    if not models:
        return "unavailable"
    wanted = requested.rsplit("/", 1)[-1]
    return "matched" if all(str(model).rsplit("/", 1)[-1] == wanted for model in models) else "mismatch"


def adopt_exec_errors(summary: dict[str, Any], stdout_text: str, stderr_text: str = "") -> dict[str, Any]:
    """결과 파일 없이 스스로 끝난 세션의 기록에 실패 사유를 채운다. 모델이 일했거나 오류가 이미 있으면 그대로 둔다.

    오류 줄은 표준출력과 표준오류에서 찾는다. 2026-11-25 실제 Aside는 세션을 만든 뒤 쓸 수 없는 모델이면
    표준오류에 ` • Error Requested model … is not available for this account. …`을 쓰고 종료 코드 1로 끝났다.
    """
    if summary.get("errors") or not _no_model_work(summary):
        return summary
    text = clean(stdout_text)
    lines = _EXEC_ERROR_LINE.findall(text)
    if not lines and text.strip():
        # 세션 기록은 없지만 `aside exec`가 답을 표준출력에 냈다. 세션 폴더가 이미 지워진 경우로 보고 기동 실패로 두지 않는다.
        summary["stdout_answer"] = True
        return summary
    lines = lines or _EXEC_ERROR_LINE.findall(clean(stderr_text))
    summary["errors"] = [line.strip()[:500] for line in lines[:5]] or [NO_MODEL_WORK]
    summary["error_kind"] = "start_failed" if is_start_failure(summary) else error_kind(summary["errors"])
    return summary


# 앱은 켜져 있는데 데몬이 준비되지 않아 CLI를 부르지 않았을 때의 사유.
DAEMON_UNRESPONSIVE = "aside_daemon_unresponsive"


def failure_status(record: dict, summary: dict) -> str:
    """세션 실행이 조사 결과를 낼 수 없는 상태면 그 이름, 아니면 빈 문자열."""
    if summary.get("model_verification") == "mismatch":
        # 요청한 모델이 아닌 모델이 조사했다. 사용자가 정한 모델로 한 조사가 아니므로 결과를 쓰지 않는다.
        return "research_unavailable"
    if out_of_credit(summary):
        # 화면이 충전·대체 모델 안내를 따로 보이도록 이유를 붙인다.
        return "research_unavailable:out_of_credit"
    if summary.get("error_kind") == "session_connection":
        # Aside 앱(데몬)과 CLI의 판이 달라 세션이 브라우저에 붙지 못했다. 앱을 다시 켜야 풀린다.
        return "research_unavailable:session_connection"
    if record.get("termination") == "launch_failed" and record.get("error_type") == DAEMON_UNRESPONSIVE:
        return f"research_unavailable:{DAEMON_UNRESPONSIVE}"
    if record.get("termination") == "launch_failed" or summary.get("error_kind") in {"usage_limit", "auth"}:
        return "research_unavailable"
    if record.get("termination") in {"timeout", "cancelled", "deadline"}:
        return "incomplete"
    if is_start_failure(summary):
        return "research_not_started"
    return ""
