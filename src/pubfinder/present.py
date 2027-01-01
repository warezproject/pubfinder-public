"""결과를 사람이 읽을 말로 바꾼다. 창, 명령줄 요약, 엑셀 저장, 지난 결과 목록이 함께 쓴다.

새로 판정하는 것은 없다. 저장된 결과에 든 조사 기록과 다시 연 원문의 확인 기록에서 보일 문장과 까닭을 고르므로, 예전 판으로
받아 둔 결과도 같은 말로 보인다. 저장된 값과 판정(`status`, `adopted`)은 바꾸지 않는다.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, NamedTuple

from .fields import COUNTRY_CODE_KEY, FIELDS, LABELS, TITLE_FIELDS
from .quotes import comparable
from .textutil import fingerprint, has_hangul

ROLES = {"primary": "1차 조사", "review": "2차 조사", "confirm": "확인 조사"}
VALUE_TEXT = {"conference_scope": {"international": "국제", "domestic": "국내"}}


# 상태 -----------------------------------------------------------------------------------------------------------

class State(NamedTuple):
    """결과 한 건의 상태. tone은 ok(확인), warn(사람이 볼 것), bad(끝내지 못함), muted(그 밖)."""

    key: str
    label: str
    detail: str
    tone: str


STATES = {state.key: state for state in (
    State("verified", "확인됨", "발표일과 제목을 확인했습니다. 같은 논문인지는 근거를 한 번 열어 확인하세요.", "ok"),
    State("title_differs", "제목 다름", "발표일은 확인했지만 찾은 제목이 입력한 제목과 다릅니다. 같은 논문인지 근거를 열어 확인하세요.",
          "warn"),
    State("date_missing", "발표일 확인 안 됨", "이 논문은 찾았지만 발표일은 확인하지 못했습니다.", "warn"),
    State("title_missing", "제목 확인 안 됨", "발표일은 확인했지만 제목은 확인하지 못했습니다.", "warn"),
    State("event_only", "행사 정보만 확인", "이 논문이 발표됐는지는 확인하지 못했습니다.", "warn"),
    State("partial", "일부만 확인", "일부 항목만 확인했습니다.", "warn"),
    State("not_verified", "확인된 것 없음", "두 조사에서 같다고 확인된 항목이 없습니다.", "warn"),
    State("not_found", "찾지 못함", "1차 조사가 이 논문을 찾지 못해 확인하지 않았습니다. 발표하지 않았다는 뜻은 아닙니다.", "warn"),
    State("blocked", "접근 막힘", "페이지 접근이 막혀 확인하지 못했습니다.", "bad"),
    State("failed", "끝내지 못함", "조사를 끝내지 못했습니다. 확인된 값은 없습니다.", "bad"),
    State("cancelled", "취소함", "조사를 취소했습니다. 확인된 값은 없습니다.", "muted"),
)}
_LOOK = "같은 논문인지 근거를 열어 확인하세요."


def _title_key(value: object) -> str:
    # ´와 ¨는 NFKC가 결합 글자로 풀기 전에 지운다. 숫자 사이의 점은 값이 달라지므로(2.8과 28) 남긴다.
    text = unicodedata.normalize("NFKC", re.sub("[´¨]", "", str(value or ""))).casefold()
    text = re.sub("(?<=\\d)[.·\u119e∙⋅・‧•](?=\\d)", "<", text)
    return "".join(char for char in text if unicodedata.category(char)[0] not in "PZC" and char not in "~∼`^\u119e∙⋅−")


def same_title(given: object, found: object) -> bool:
    """띄어쓰기·문장부호·대소문자만 다르면 같은 제목이다. 글자나 수식 기호가 다르면 다른 제목이다."""
    left, right = _title_key(given), _title_key(found)
    return left == right if left or right else str(given or "").strip() == str(found or "").strip()


def comparison(result: dict) -> dict[str, dict]:
    """입력과 찾은 값의 비교. 예전 결과의 제목도 `same_title`로 다시 본다."""
    rows = {}
    for name, row in (result.get("input_comparison") or {}).items():
        same = same_title(row.get("input"), row.get("found")) if name in TITLE_FIELDS else bool(row.get("same"))
        rows[name] = {**row, "same": same}
    return rows


def was_cancelled(result: dict) -> bool:
    """사용자가 멈춘 조사인가. 0.3.3까지는 시간 초과와 같은 사유(incomplete)로 저장했다."""
    reason = str(result.get("reason") or "")
    if reason in {"cancelled", "confirm:incomplete"}:
        return True
    role, _, kind = reason.partition(":")
    session = ((result.get("run") or {}).get("sessions") or {}).get(role)
    return kind == "incomplete" and isinstance(session, dict) and session.get("termination") == "cancelled"


def _adopted(result: dict, name: str) -> bool:
    return ((result.get("fields") or {}).get(name) or {}).get("status") == "adopted"


def state_of(result: dict) -> State:
    status = str(result.get("status") or "")
    if status == "failed":
        return STATES["cancelled" if was_cancelled(result) else "failed"]
    titles = [row for name, row in comparison(result).items() if name in TITLE_FIELDS]
    differs = any(not row["same"] for row in titles)
    # 입력은 한글 제목인데 원문에서는 영문 제목만 확인한 경우 등. 견준 것이 없으니 같다고 적지 않는다.
    uncompared = not titles and "input_comparison" in result
    if status == "verified":
        if differs:
            return STATES["title_differs"]
        if uncompared:
            other = "영문" if has_hangul((result.get("query") or {}).get("title")) else "한글"
            return STATES["verified"]._replace(
                detail=f"발표일은 확인했습니다. 제목은 {other} 제목만 확인해 입력한 제목과 견주지 못했습니다. {_LOOK}")
        return STATES["verified"]
    if status == "partial":
        if (result.get("summary") or {}).get("identity_agreed") is False:
            return STATES["event_only"]
        if result.get("fields") and not _adopted(result, "presentation_date"):
            if differs:
                return STATES["date_missing"]._replace(
                    detail=f"발표일은 확인하지 못했고, 찾은 제목도 입력한 제목과 다릅니다. {_LOOK}")
            if uncompared:
                return STATES["date_missing"]._replace(
                    detail=f"발표일은 확인하지 못했고, 제목도 입력한 제목과 견주지 못했습니다. {_LOOK}")
            return STATES["date_missing"]
        if result.get("fields") and not any(_adopted(result, name) for name in TITLE_FIELDS):
            return STATES["title_missing"]
    return STATES.get(status) or State(status, str(result.get("status_text") or status), "", "muted")


# 확인하지 못한 까닭 -----------------------------------------------------------------------------------------------

REASON_TEXT = {
    "reconcile_agree": "확인",
    "outcome_not_found": "1차 조사가 이 논문을 찾지 못함",
    "one_sided": "한쪽 조사만 찾음 · 직접 확인",
    "unconfirmed": "두 조사 모두 찾지 못함",
    "reconcile_disagree": "두 조사의 값이 다름 · 직접 확인",
    "reconcile_primary_only": "두 조사의 값을 같다고 볼 수 없음 · 직접 확인",
    "reconcile_review_only": "두 조사의 값을 같다고 볼 수 없음 · 직접 확인",
    "reconcile_neither": "두 조사의 값을 같다고 볼 수 없음 · 직접 확인",
    "identity_not_agreed": "같은 논문인지 확인되지 않음",
    "event_year_unconfirmed": "행사연도가 입력한 연도와 같은지 확인되지 않음",
    "capture_unverified": "근거 문장을 원문에서 확인하지 못함",
    "values_differ": "두 조사의 값이 다름 · 직접 확인",
    "core_not_verified": "논문·연도·발표일·제목 가운데 확인되지 않은 것이 있어 확인으로 보지 않음",
    "country_code_missing": "나라 코드가 없음",
    "country_code_invalid": "나라 코드의 꼴이 틀림",
    "country_ambiguous": "개최국이 분명하지 않음",
    "country_direct_evidence_missing": "개최국을 직접 밝힌 문장이 없음",
    "country_online_only": "온라인으로만 연 행사",
    "country_multiple": "개최국이 여럿임",
    "country_undetermined": "개최국이 정해지지 않음",
    "korean_place_rule_off": "나라 이름 없는 한글 장소를 한국으로 보는 설정이 꺼져 있음",
    "classification_direct_evidence_missing": "국내·국제 성격을 밝힌 문장이 없음",
    "classification_ambiguous": "국내 행사인지 국제 행사인지 분명하지 않음",
    "research_unconfirmed": "조사가 확인하지 못함",
    "confirmation_unconfirmed": "한쪽 조사만 찾음 · 확인 조사도 찾지 못함",
    "confirmation_reconcile_disagree": "한쪽 조사만 찾음 · 확인 조사의 값은 다름 · 직접 확인",
    "confirmation_year_mismatch": "날짜의 연도가 행사연도와 맞는지 확인되지 않음 · 직접 확인",
}


def reason_text(rule: str, *, year: str | None = None, found: bool = False) -> str:
    """판정 규칙 이름을 한국어 까닭으로. `year`가 빈 문자열이면 연도를 모르는 조사고, `found`면 값을 낸 조사가 있는 항목이다."""
    if rule == "unconfirmed" and found:
        return "두 조사가 함께 확인한 값이 아님 · 직접 확인"
    base = rule.removeprefix("confirmation_")
    if base == "event_year_unconfirmed" and year == "":
        return "연도를 알 수 없어 확인하지 않음"
    if rule.startswith("confirmation_") and rule not in REASON_TEXT:
        return "확인 조사도 했지만 " + REASON_TEXT.get(base, base)
    return REASON_TEXT.get(rule, rule)


CAPTURE_PROBLEMS = {
    "blocked": "접근이 막혀 다시 열지 못함",
    "too_large": "파일이 커서 다시 열지 못함",
    "parse_failed": "PDF를 읽지 못함",
    "empty": "다시 연 화면에 글이 없음",
    "redirect_pending": "화면이 다 열리지 않아 견주지 못함",
    "access_failed": "주소를 다시 열지 못함",
    "unsafe": "주소를 확인할 수 없어 다시 열지 않음",
    "deadline_exceeded": "시간이 모자라 다시 열지 못함",
}
NO_MATCH = "다시 연 원문에서 이 문장을 찾지 못함"
SHORT_QUOTE = "견줄 숫자·영문·한글이 모자라 원문과 견주지 못함"
# 글자가 이보다 적은 PDF는 그림으로만 된 것으로 본다(`text_chars`는 0.3.4부터 남긴다).
_FEW_CHARS = 100


def _problem(capture: dict | None, quote: str, capture_count: int) -> str:
    """이 문장을 원문에서 확인하지 못한 까닭."""
    status = str((capture or {}).get("status") or "not_captured")
    if status == "fetched":
        chars = (capture or {}).get("text_chars")
        if isinstance(chars, int) and chars < _FEW_CHARS and "pdf" in str((capture or {}).get("content_type")).lower():
            return "글자를 읽을 수 없는 PDF라 견주지 못함"
        return NO_MATCH if comparable(quote) else SHORT_QUOTE
    if status == "not_captured":
        return "근거 주소가 많아 다시 열지 않음" if capture_count > 20 else "다시 열지 않음"
    return CAPTURE_PROBLEMS.get(status, "주소를 다시 열지 못함")


# 항목 -----------------------------------------------------------------------------------------------------------

class Quote(NamedTuple):
    """근거 문장 하나. ok는 프로그램이 다시 연 원문에서 그 문장을 찾았다는 뜻이고, 아니면 why에 까닭이 있다."""

    roles: str
    text: str
    url: str
    locator: str
    ok: bool
    why: str


class Found(NamedTuple):
    """조사 하나가 이 항목에 낸 값. 값이 없으면 memo에 그 조사가 적은 사유가 있다."""

    role: str
    value: str
    quotes: tuple[Quote, ...]
    memo: str


class FieldView(NamedTuple):
    name: str
    label: str
    confirmed: bool
    value: str
    quotes: tuple[Quote, ...]
    found: tuple[Found, ...]
    reason: str
    differs: bool
    by_confirmation: bool

    @property
    def sourced(self) -> bool:
        """확인한 값의 근거 문장 가운데 하나라도 원문에서 확인했는가."""
        return self.confirmed and any(quote.ok for quote in self.quotes)

    @property
    def found_something(self) -> bool:
        return any(item.value for item in self.found)

    @property
    def tone(self) -> str:
        if self.confirmed:
            return "ok" if self.sourced and not self.differs else "warn"
        return "warn" if self.found_something else "muted"

    @property
    def mark(self) -> str:
        return "✓ 확인" if self.confirmed else "확인 못 함"

    @property
    def proof(self) -> str:
        """표의 '원문' 칸에 보일 말."""
        if not self.confirmed:
            return "찾은 값 있음" if self.found_something else ""
        text = "원문 확인" if self.sourced else "원문에서 확인 못 함"
        return f"입력과 다름 · {text}" if self.differs else text


def value_text(name: str, value: object, code: object = "") -> str:
    """화면에 보일 값. 국내·국제 구분은 한국어로, 개최국은 나라 코드를 붙인다."""
    text = VALUE_TEXT.get(name, {}).get(str(value or ""), str(value or ""))
    return f"{text} ({code})" if text and code else text


def _captures(result: dict) -> dict[str, dict] | None:
    rows = ((result.get("proof") or {}).get("bundle") or {}).get("captures")
    if not isinstance(rows, list):
        return None
    return {str(row.get("url") or ""): row for row in rows if isinstance(row, dict)}


def _quotes(rows: list[tuple[str, dict]], captures: dict[str, dict] | None) -> tuple[Quote, ...]:
    """(조사 이름, 근거)를 같은 문장끼리 묶는다. 원문에서 확인한 문장이 앞이고, 나머지 차례는 받은 그대로다."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for role, item in rows:
        url, text = str(item.get("url") or ""), str(item.get("quote") or "")
        if not url and not text:
            continue
        kept = merged.setdefault((url, text), {"roles": [], "locator": "", "ok": False})
        if role and role not in kept["roles"]:
            kept["roles"].append(role)
        kept["locator"] = kept["locator"] or str(item.get("locator") or "")
        # 확인 기록(proof)이 없는 결과는 저장된 표시를 그대로 쓴다.
        kept["ok"] = kept["ok"] or (captures is None and bool(item.get("quote_verified")))
    quotes = []
    for (url, text), kept in merged.items():
        ok, why = kept["ok"], ""
        if captures is not None:
            capture = captures.get(url)
            ok = ((capture or {}).get("status") == "fetched"
                  and fingerprint(text) in ((capture or {}).get("verified_quotes") or []))
            why = "" if ok else _problem(capture, text, len(captures))
        quotes.append(Quote("·".join(kept["roles"]), text, url, kept["locator"], ok, why))
    return tuple(sorted(quotes, key=lambda quote: not quote.ok))


def field_view(result: dict, name: str) -> FieldView:
    """항목 하나를 보일 모양으로. 값을 확인한 항목은 그 값을 낸 조사의 근거만 모은다."""
    item = (result.get("fields") or {}).get(name) or {}
    captures, confirmed = _captures(result), item.get("status") == "adopted"
    found, rows = [], []
    for role, label in ROLES.items():
        claim = (item.get("candidates") or {}).get(role)
        if not isinstance(claim, dict):
            continue
        evidence = [(label, row) for row in claim.get("evidence") or [] if isinstance(row, dict)]
        value = str(claim.get("value") or "")
        found.append(Found(label, value_text(name, value, claim.get(COUNTRY_CODE_KEY)), _quotes(evidence, captures),
                           "" if value else str(claim.get("reason") or "").strip()))
        rows += evidence if value else []
    stored = item.get("evidence") or {}
    reason = ""
    if not confirmed:
        rule = str(item.get("reason") or "")
        known = rule in REASON_TEXT or rule.startswith("confirmation_")
        year = (result.get("query") or {}).get("year")
        some = any(one.value.strip() for one in found)
        reason = reason_text(rule, year=year, found=some) if known else str(item.get("reason_text") or rule)
    row = comparison(result).get(name) if name in TITLE_FIELDS else None
    return FieldView(
        name=name, label=LABELS.get(name, str(item.get("label") or name)), confirmed=confirmed,
        value=value_text(name, item.get("value"), item.get(COUNTRY_CODE_KEY)) if confirmed else "",
        quotes=_quotes([("", stored), *rows], captures) if confirmed else (),
        found=tuple(found), reason=reason, differs=bool(confirmed and row and not row["same"]),
        by_confirmation=item.get("adopted_by") == "confirmation" and "confirm" in (item.get("candidates") or {}))


def field_views(result: dict) -> list[FieldView]:
    """항목 13개를 정한 차례로. 판정까지 가지 못한 결과는 빈 목록이다."""
    return [field_view(result, name) for name in FIELDS] if result.get("fields") else []


def confirmed_count(result: dict) -> int:
    return sum(_adopted(result, name) for name in FIELDS)


def cost_of(result: dict) -> float | None:
    """세션마다 Aside가 적은 모델 사용료의 합(달러). 한 세션이라도 모르면 None."""
    sessions = (result.get("run") or {}).get("sessions") or {}
    costs = [((item or {}).get("usage") or {}).get("cost_total") for item in sessions.values()]
    return round(sum(costs), 4) if costs and all(isinstance(cost, (int, float)) for cost in costs) else None


# 주의 글 --------------------------------------------------------------------------------------------------------

# 세션 답의 형식을 다듬은 기록(영어 코드). 결과 파일과 명령줄에만 남긴다.
_FORMAT_NOTES = ("1차 결과: ", "2차 결과: ", "2차 재조사 결과: ", "확인 조사 결과: ")
# 결과 자료에서 다시 만드는 글.
_REBUILT = ("입력과 다르게 채택된 항목:", "연도가 없어 ")
_NOTE_TEXT = (
    (re.compile(r"확인 조사의 대조 답을 쓰지 못해 .*?\((.*)\)\.", re.S),
     "확인 조사의 값을 맞춰 보지 못해, 한쪽 조사만 찾은 항목은 확인하지 못했습니다"),
    (re.compile(r"확인 조사를 끝내지 못해 .*?\((.*)\)\.", re.S),
     "확인 조사를 끝내지 못해, 한쪽 조사만 찾은 항목은 확인하지 못했습니다"),
    (re.compile(r"대조 답을 쓰지 못해 .*?\((.*)\)\.", re.S),
     "두 조사의 값을 맞춰 보지 못해, 글자가 똑같은 값만 확인으로 보았습니다"),
    (re.compile(r"차단돼 다시 열지 못한 근거 주소 (\d+)개가 있습니다\."),
     "접근이 막혀 다시 열지 못한 근거 주소가 {0}개 있습니다"),
    (re.compile(r"(.+ 모델을 쓸 수 없어\([^()]*\) 대체 모델 .+?로 바꿔 조사했습니다)\((.*)\)\.", re.S), "{0}"),
)


def _note(text: str, *, codes: bool) -> str:
    for pattern, shown in _NOTE_TEXT:
        if match := pattern.fullmatch(text):
            shown_text = shown.format(*match.groups())
            code = match.groups()[-1]
            return f"{shown_text}({code})." if codes and code and "{0}개" not in shown else f"{shown_text}."
    return text


def notices(result: dict, *, window: bool = True) -> list[str]:
    """사람이 알아야 할 글. `window`면 명령줄 말과 영어 코드를 뺀다."""
    notes = []
    for text in map(str, result.get("warnings") or []):
        if text.startswith(_REBUILT) or (window and text.startswith(_FORMAT_NOTES)):
            continue
        notes.append(_note(text, codes=not window))
    different = [name for name, row in comparison(result).items() if not row["same"]]
    if different:
        notes.append("입력과 다른 항목: " + ", ".join(LABELS.get(name, name) for name in different)
                     + f". {_LOOK}"
                     + (" 저자는 한글·영문 표기 차이일 수 있습니다." if "observed_authors" in different else ""))
    query = result.get("query") or {}
    day = str(((result.get("fields") or {}).get("presentation_date") or {}).get("value") or "")
    if query.get("year") and _adopted(result, "presentation_date") and not day.startswith(str(query["year"])):
        notes.append(f"확인한 발표일의 연도가 입력한 연도와 다릅니다. {_LOOK}")
    # 논문을 찾지 못했거나 접근이 막혔으면 까닭은 연도가 아니다.
    judged = result.get("fields") and result.get("status") not in {"not_found", "blocked"}
    if judged and "year" in query and not query["year"]:
        how = "연도를 적고" if window else "--year로 연도를 적고"
        notes.append(f"연도를 알 수 없어 개최국과 국내·국제 구분은 확인하지 않았습니다. {how} 다시 조사하면 확인합니다.")
    return list(dict.fromkeys(notes))
