"""문자열 정규화와 지문(sha256), 반쪽 글자 고치기. 판정·인용 확인·입력 결속이 함께 쓴다."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

_HANGUL = re.compile(r"[가-힣]")
_HALF = re.compile("[\ud800-\udfff]")


def mend(value: Any, errors: str = "replace") -> Any:
    """짝을 잃은 반쪽 이모지(UTF-16 서로게이트)를 U+FFFD로 바꾼다. 목록과 객체는 안쪽까지 본다.

    JSON의 `\\ud83d` 같은 표기로 들어오고, 그대로 두면 지문을 만들거나 파일로 쓸 때 UTF-8 오류로 조사가 멈춘다.
    둘로 나뉘어 있지만 짝이 맞는 것은 한 글자로 되살린다. `errors="ignore"`면 반쪽을 지운다.
    """
    if isinstance(value, str):
        if value.isascii() or not _HALF.search(value):
            return value
        return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", errors)
    if isinstance(value, dict):
        return {mend(key, errors): mend(item, errors) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(mend(item, errors) for item in value)
    return value


def encoded(value: object) -> str:
    """키 순서와 공백을 고정한 JSON 문자열."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(value: object) -> str:
    return hashlib.sha256(encoded(value).encode("utf-8")).hexdigest()


def normalized(value: object) -> str:
    """NFKC, 공백 하나로 접기, 앞뒤 공백 제거, 대소문자 무시. 두 조사 값의 비교에 쓴다."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip().casefold()


def text_key(value: object) -> str:
    """숫자·영문·한글만 남긴다. 인용이 다시 연 원문에 있는지 볼 때 쓴다."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[^0-9a-z가-힣]+", "", text)


def has_hangul(value: object) -> bool:
    return bool(_HANGUL.search(str(value or "")))
