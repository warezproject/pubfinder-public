"""같은 자리 확인 조사: 한쪽 조사만 값을 낸 항목과 한쪽만 확인한 같은 논문 여부를 세 번째 세션으로 다시 본다.

확인 세션에는 값을 낸 쪽 근거의 위치(주소·위치 설명·범위)만 주고 값·인용·사유는 주지 않는다. 확인 세션이 그 위치를
직접 읽어 낸 보고와, 값을 낸 쪽 관찰을 항목별로 모은 합성 보고를 대조 세션이 다시 비교한다. 채택은 `verdict`가 한다.
여기 함수는 모두 순수 함수라, 저장된 두 보고로 대상·위치·합성을 언제든 다시 계산해 볼 수 있다.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from .fields import FIELDS

MAX_HINTS = 12
MAX_HINTS_PER_TARGET = 3
MAX_LOCATOR = 200


def value_of(report: dict, name: str) -> str:
    return str(((report.get("fields") or {}).get(name) or {}).get("value") or "").strip()


def _same_paper(report: dict) -> bool:
    return (report.get("identity") or {}).get("value") == "same_paper"


def confirmation_targets(primary: dict, review: dict) -> dict[str, Any]:
    """한쪽만 같은 논문으로 확인했는지와, 정확히 한쪽만 값을 낸 항목."""
    return {
        "identity": _same_paper(primary) != _same_paper(review),
        "fields": [name for name in FIELDS if bool(value_of(primary, name)) != bool(value_of(review, name))],
    }


def has_targets(targets: dict) -> bool:
    return bool(targets.get("identity") or targets.get("fields"))


def _locator(locator: object, value: str) -> str:
    """위치 설명에 그 항목의 값이 그대로 들어 있으면 가린다. 확인 세션이 값을 미리 알면 확인이 되지 않는다."""
    text = str(locator or "")
    if len(value) >= 4:
        text = re.sub(re.escape(value), "[값 생략]", text, flags=re.IGNORECASE)
    return text[:MAX_LOCATOR]


def confirmation_hints(primary: dict, review: dict, targets: dict) -> list[dict[str, str]]:
    """값을 낸 쪽 근거의 위치만 뽑는다."""
    sources: list[tuple[str, dict, str]] = []
    if targets.get("identity"):
        found = primary if _same_paper(primary) else review
        sources.append(("identity", found.get("identity") or {}, ""))
    for name in targets.get("fields") or []:
        found = primary if value_of(primary, name) else review
        sources.append((name, found["fields"][name], value_of(found, name)))
    hints: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for target, claim, value in sources:
        for evidence in (claim.get("evidence") or [])[:MAX_HINTS_PER_TARGET]:
            url, scope = str(evidence.get("url") or "").strip(), str(evidence.get("scope") or "")
            locator = _locator(evidence.get("locator"), value)
            if not url or (url, locator, scope) in seen or len(hints) >= MAX_HINTS:
                continue
            seen.add((url, locator, scope))
            hints.append({"target": target, "url": url, "locator": locator, "scope": scope})
    return hints


def _event_rank(claim: dict, year: str) -> int:
    if claim.get("status") != "confirmed":
        return 0
    if claim.get("scope") != "event_year" or not claim.get("evidence"):
        return 1
    return 3 if year and claim.get("value") == year else 2


def one_sided_composite(primary: dict, review: dict, targets: dict, *, year: str = "") -> dict[str, Any]:
    """대상 항목마다 값을 낸 쪽 관찰을 모은 보고. 나머지 항목은 1차 것이다."""
    identity = review if _same_paper(review) and not _same_paper(primary) else primary
    event = max((primary, review), key=lambda report: _event_rank(report.get("event") or {}, year))
    fields = dict(primary.get("fields") or {})
    for name in targets.get("fields") or []:
        if not value_of(primary, name):
            fields[name] = review["fields"][name]
    return copy.deepcopy({"identity": identity["identity"], "event": event["event"], "fields": fields,
                          "limitations": list(primary.get("limitations") or [])})
