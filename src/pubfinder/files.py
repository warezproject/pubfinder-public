"""다 쓴 파일을 제자리로 옮기기."""

from __future__ import annotations

import os
import time
from pathlib import Path


def replace_file(source: Path, target: Path, wait: float = 2.0) -> None:
    """`source`의 이름을 `target`으로 바꾼다. 백업·보안 프로그램이 새 파일을 잠깐 열고 있으면 `wait`초까지 다시 한다."""
    deadline = time.monotonic() + wait
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)
