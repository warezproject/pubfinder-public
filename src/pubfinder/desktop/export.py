"""결과를 엑셀 파일(.xlsx)이나 엑셀용 CSV로 쓴다.

엑셀 파일은 두 장이다. '결과'는 논문마다 한 줄, '항목별 근거'는 근거 문장마다 한 줄이다. 결과는 하나씩 읽어 바로 줄로 바꾸므로
많이 저장해도 메모리를 적게 쓴다.
"""

from __future__ import annotations

import contextlib
import csv
import uuid
from pathlib import Path
from typing import Callable, Iterable

from .. import xlsx
from ..fields import COUNTRY_CODE_KEY
from ..files import replace_file
from ..present import VALUE_TEXT, FieldView, Quote, cost_of, field_views, notices, state_of
from .labels import EFFORT_LABELS, problem_text, run_time

Results = Iterable[tuple[str, dict]]

# (칸 제목, 항목 이름, 엑셀 너비)
FIELD_COLUMNS = (
    ("행사명", "venue_name", 34), ("발표일", "presentation_date", 12), ("행사 시작일", "event_start", 12),
    ("행사 종료일", "event_end", 12), ("장소", "location", 28), ("개최국", "host_country", 16),
    ("국내·국제 구분", "conference_scope", 14), ("세션", "session", 28), ("발표 시각", "presentation_time", 14),
    ("영문 제목", "title_en", 40), ("한글 제목", "title_ko", 40), ("저자(원문 순서)", "observed_authors", 34),
    ("주관", "organizer", 24),
)
RESULT_COLUMNS = (
    ("실행 ID", 26.0), ("조사한 때", 16.0), ("상태", 16.0), ("입력 논문명", 44.0), ("입력 학술대회명", 28.0), ("입력 저자", 28.0),
    ("입력 연도", 9.0), *((label, float(width)) for label, _, width in FIELD_COLUMNS), ("국가 코드", 9.0), ("확인한 항목 수", 9.0),
    ("직접 볼 것", 60.0), ("끝내지 못한 까닭", 30.0), ("걸린 시간(분)", 9.0), ("사용료(달러, Aside 기록)", 12.0), ("모델", 28.0),
    ("추론 강도", 9.0),
)
EVIDENCE_COLUMNS = (
    ("실행 ID", 26.0), ("입력 논문명", 40.0), ("항목", 16.0), ("확인", 12.0), ("값", 36.0), ("조사", 18.0), ("근거 문장", 64.0),
    ("원문", 30.0), ("주소", 46.0), ("위치", 24.0), ("까닭", 36.0),
)


def _value(result: dict, name: str) -> str:
    """확인한 값만. 개최국의 나라 코드는 따로 칸이 있어 붙이지 않는다."""
    item = (result.get("fields") or {}).get(name) or {}
    value = str(item.get("value") or "") if item.get("status") == "adopted" else ""
    return VALUE_TEXT.get(name, {}).get(value, value)


def _country_code(result: dict) -> str:
    item = (result.get("fields") or {}).get("host_country") or {}
    return str(item.get(COUNTRY_CODE_KEY) or "") if item.get("status") == "adopted" else ""


def _to_check(result: dict, views: list[FieldView]) -> list[str]:
    """사람이 직접 볼 것."""
    unproven = [view.label for view in views if view.confirmed and not view.sourced]
    found = [view.label for view in views if not view.confirmed and view.found_something]
    state = state_of(result)
    # 제목을 견주지 못한 결과는 상태 칸만 보면 알 수 없다.
    uncompared = [state.detail] if "견주지 못했습니다" in state.detail else []
    return [*uncompared, *notices(result), *(["원문에서 문장을 확인하지 못한 항목: " + ", ".join(unproven)] if unproven else []),
            *(["확인하지 못했지만 찾은 값이 있는 항목: " + ", ".join(found)] if found else [])]


def _input(result: dict) -> list[str]:
    query = result.get("query") or {}
    return [str(query.get("title") or ""), str(query.get("venue") or ""),
            "; ".join(map(str, query.get("authors") or [])), str(query.get("year") or "")]


def _reason(result: dict) -> str:
    return problem_text(str(result.get("reason") or "")) if state_of(result).key == "failed" else ""


def _plain(text: str) -> str:
    """`=`처럼 수식의 첫 글자로 시작하는 글 앞에 작은따옴표를 붙인다. 웹에서 온 글을 엑셀이 수식으로 실행하지 않게 한다(CSV만)."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def csv_rows(results: Results) -> Iterable[list[object]]:
    yield ["실행 ID", "상태", "입력 논문명", "입력 학술대회명", "입력 저자", "입력 연도", *(label for label, _, _ in FIELD_COLUMNS),
           "국가 코드", "확인한 항목 수", "직접 볼 것", "끝내지 못한 까닭"]
    for run_id, result in results:
        views = field_views(result)
        row = [run_id, state_of(result).label, *_input(result), *(_value(result, name) for _, name, _ in FIELD_COLUMNS),
               _country_code(result), sum(view.confirmed for view in views), " / ".join(_to_check(result, views)), _reason(result)]
        yield [_plain(cell) if isinstance(cell, str) else cell for cell in row]


def _result_row(run_id: str, result: dict, views: list[FieldView]) -> tuple[xlsx.Cell, ...]:
    run = result.get("run") or {}
    seconds, effort = run.get("elapsed_seconds"), str(run.get("effort") or "")
    return (run_id, run_time(run_id), state_of(result).label, *_input(result),
            *(_value(result, name) for _, name, _ in FIELD_COLUMNS), _country_code(result),
            sum(view.confirmed for view in views), "\n".join(_to_check(result, views)), _reason(result),
            round(seconds / 60, 1) if isinstance(seconds, (int, float)) else None, cost_of(result),
            str(run.get("model") or ""), EFFORT_LABELS.get(effort, effort))


def _evidence_rows(run_id: str, result: dict, views: list[FieldView]) -> Iterable[tuple[xlsx.Cell, ...]]:
    title = str((result.get("query") or {}).get("title") or "")

    def row(view: FieldView, value: str, role: str, quote: Quote | None) -> tuple[xlsx.Cell, ...]:
        mark = ("확인(입력과 다름)" if view.differs else "확인") if view.confirmed else "확인 못 함"
        source = ("원문 확인" if quote.ok else quote.why) if quote else ""
        return (run_id, title, view.label, mark, value, role, quote.text if quote else "", source,
                xlsx.Link(quote.url) if quote and quote.url else None, quote.locator if quote else "", view.reason)

    for view in views:
        if view.confirmed:
            yield from (row(view, view.value, quote.roles if quote else "", quote) for quote in view.quotes or (None,))
            continue
        for found in view.found:
            if found.value:
                yield from (row(view, found.value, found.role, quote) for quote in found.quotes or (None,))
        if not view.found_something:
            yield row(view, "", "", None)


def write_xlsx(path: Path, results: Results) -> int:
    first, second = [], []
    for run_id, result in results:
        views = field_views(result)
        first.append(_result_row(run_id, result, views))
        second += _evidence_rows(run_id, result, views)
    xlsx.write(path, [xlsx.Sheet("결과", RESULT_COLUMNS, first), xlsx.Sheet("항목별 근거", EVIDENCE_COLUMNS, second)])
    return len(first)


def write_csv(path: Path, results: Results) -> int:
    """엑셀에서 한글이 깨지지 않게 BOM을 붙인 CSV. 논문마다 한 줄이고 확인한 값만 칸에 넣는다."""
    rows = list(csv_rows(results))
    with path.open("w", encoding="utf-8-sig", errors="replace", newline="") as file:
        csv.writer(file).writerows(rows)
    return len(rows) - 1


WRITERS: dict[str, Callable[[Path, Results], int]] = {".xlsx": write_xlsx, ".csv": write_csv}


def save(path: str | Path, results: Results) -> int:
    """파일 이름 끝(.xlsx, .csv)에 맞는 꼴로 저장하고 건수를 돌려준다. 다 쓴 뒤에 이름을 바꿔, 쓰다 실패해도 있던 파일이 남는다."""
    path = Path(path)
    writer = WRITERS.get(path.suffix.lower())
    if writer is None:
        raise ValueError("파일 이름을 .xlsx나 .csv로 끝내 주세요")
    temporary = path.with_name(f"~{uuid.uuid4().hex[:8]}{path.suffix}")
    try:
        try:
            count = writer(temporary, results)
        except PermissionError as exc:
            raise PermissionError("이 폴더에는 저장할 수 없습니다. 다른 폴더를 고르세요") from exc
        if not count:
            raise ValueError("저장할 결과를 읽지 못했습니다")
        try:
            replace_file(temporary, path)
        except PermissionError as exc:
            raise PermissionError("이 파일을 바꿀 수 없습니다. 엑셀에 열려 있으면 닫고 다시 저장하세요") from exc
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
    return count
