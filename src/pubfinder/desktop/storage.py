"""창용 저장소: 데이터 폴더, 설정 파일, 지난 결과 목록, 여러 건 조사의 CSV."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import threading
import tomllib
from dataclasses import fields as dataclass_fields
from pathlib import Path
from typing import Any

from ..aside.settings import AsideSettings
from ..config import load
from ..fields import COUNTRY_CODE_KEY
from ..files import replace_file
from ..present import cost_of, state_of
from ..query import QueryError, make_query
from ..runner import LEFT_RUNNING, RunOptions

CONFIG_NAME = "pubfinder.local.toml"
RUNS_DIR = "pubfinder-runs"
RUN_ID = re.compile(r"^\d{8}T\d{6}-[0-9a-f]{8}$")
MAX_BATCH_ROWS = 200
# 화면에서 바꿀 수 있는 설정 키.
EDITABLE_ASIDE = {"model": str, "effort": str, "fallback_model": str, "executable": str, "research_timeout": float}
# 비우면 설정 파일에서 키를 지우는 칸. 대체 모델은 비워 저장하면 "바꾸지 않음"이라 키를 남긴다.
OPTIONAL_ASIDE = {"executable"}
# 화면의 모델 기본값. 설정 파일에 키가 없을 때만 쓴다.
# 주 모델은 Aside에 Claude 계정으로 연결한 모델, 대체 모델은 Anthropic API 모델이다. 명령줄에는 기본값이 없다.
DEFAULT_MODEL = "claude-code/claude-sonnet-5-6"
DEFAULT_FALLBACK_MODEL = "anthropic/claude-sonnet-5-6"
EDITABLE_RESEARCH = {"korean_place_as_korea": bool, "confirmation": bool}


def _writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".pubfinder-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def default_data_dir() -> Path:
    """exe면 exe가 있는 폴더, 소스로 돌리면 현재 폴더. 쓸 수 없으면 %LOCALAPPDATA%\\pubfinder."""
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
    if _writable(base):
        return base
    fallback = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "pubfinder"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(float(value)) if isinstance(value, float) else str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


class Store:
    def __init__(self, data_dir: Path, *, settings_overrides: dict | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / CONFIG_NAME
        self.runs_dir = self.data_dir / RUNS_DIR
        # 시험에서 가짜 Aside를 쓰려고 덮어쓰는 값. 화면 설정보다 먼저다.
        self.settings_overrides = dict(settings_overrides or {})
        # 결과마다 (파일의 수정 시각·크기, 요약). 목록을 열 때마다 모든 결과를 다시 읽지 않게 한다.
        self._rows: dict[str, tuple[tuple[int, int], dict | None]] = {}
        self._rows_lock = threading.Lock()

    # 설정 -----------------------------------------------------------------------------------------------------

    def load_config(self) -> tuple[dict, dict]:
        return load(self.config_path) if self.config_path.is_file() else ({}, {})

    def settings(self) -> AsideSettings:
        """저장된 설정으로 만든 Aside 설정. 추론 강도가 비어 있을 수 있어 check()는 부르는 쪽이 한다."""
        aside, _ = self.load_config()
        known = {item.name for item in dataclass_fields(AsideSettings)}
        values = {"model": DEFAULT_MODEL, "effort": "", "fallback_model": DEFAULT_FALLBACK_MODEL,
                  **{k: v for k, v in aside.items() if k in known}}
        values.update(self.settings_overrides)
        return AsideSettings(**values)

    def options(self) -> RunOptions:
        _, research = self.load_config()
        defaults = RunOptions()
        return RunOptions(
            out_dir=self.runs_dir,
            korean_place_as_korea=bool(research.get("korean_place_as_korea", defaults.korean_place_as_korea)),
            excluded_domains=tuple(research.get("excluded_domains", defaults.excluded_domains)),
            run_deadline=float(research.get("run_deadline", defaults.run_deadline)),
            keep_captures=bool(research.get("keep_captures", defaults.keep_captures)),
            confirmation=bool(research.get("confirmation", defaults.confirmation)),
        )

    def settings_view(self) -> dict:
        aside, research = self.load_config()
        settings = self.settings()
        return {
            "model": settings.model,
            "effort": settings.effort,
            "fallback_model": settings.fallback_model,
            "executable": aside.get("executable", ""),
            "default_executable": str(AsideSettings(model="", effort="").executable),
            "research_timeout": float(aside.get("research_timeout", settings.research_timeout)),
            "korean_place_as_korea": bool(research.get("korean_place_as_korea", True)),
            "confirmation": bool(research.get("confirmation", True)),
            "configured": bool(settings.model and settings.effort),
        }

    def save_settings(self, values: dict) -> None:
        """화면에서 바꾼 값만 고치고 설정 파일의 다른 키는 그대로 둔다."""
        raw: dict[str, dict] = {"aside": {}, "research": {}}
        if self.config_path.is_file():
            raw = tomllib.loads(self.config_path.read_text(encoding="utf-8-sig"))
            raw.setdefault("aside", {})
            raw.setdefault("research", {})
        for key, kind in EDITABLE_ASIDE.items():
            if key not in values:
                continue
            value = values[key]
            if kind is str:
                value = str(value or "").strip()
                if key in OPTIONAL_ASIDE and not value:
                    raw["aside"].pop(key, None)
                    continue
            else:
                value = float(value)
                if value <= 0:
                    raise ValueError(f"{key}는 0보다 커야 합니다")
            raw["aside"][key] = value
        for key in EDITABLE_RESEARCH:
            if key in values:
                raw["research"][key] = bool(values[key])
        lines = ["# pubfinder 설정. 창의 설정 탭에서 고칠 수 있다.", "[aside]"]
        lines += [f"{key} = {_toml_value(value)}" for key, value in raw["aside"].items()]
        lines += ["", "[research]"]
        lines += [f"{key} = {_toml_value(value)}" for key, value in raw["research"].items()]
        text = "\n".join(lines) + "\n"
        tomllib.loads(text)  # 쓰기 전에 다시 읽혀야 한다.
        temporary = self.config_path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        replace_file(temporary, self.config_path)

    # 결과 -----------------------------------------------------------------------------------------------------

    def run_folder(self, run_id: str) -> Path:
        if not RUN_ID.fullmatch(run_id or ""):
            raise ValueError("실행 ID가 올바르지 않습니다")
        return self.runs_dir / run_id

    def load_result(self, run_id: str) -> dict:
        return json.loads((self.run_folder(run_id) / "result.json").read_text(encoding="utf-8"))

    def list_results(self) -> list[dict]:
        """지난 결과의 요약을 새것부터. 한 번 읽은 결과는 파일이 바뀌었을 때만 다시 읽는다."""
        with self._rows_lock:
            kept: dict[str, tuple[tuple[int, int], dict | None]] = {}
            try:
                names = sorted((name for name in os.listdir(self.runs_dir) if RUN_ID.fullmatch(name)), reverse=True)
            except OSError:
                names = []
            for name in names:
                try:
                    stat = os.stat(self.runs_dir / name / "result.json")
                except OSError:
                    continue
                stamp = (stat.st_mtime_ns, stat.st_size)
                known = self._rows.get(name)
                if known is None or known[0] != stamp or known[1] is None:  # 잠깐 잠겨 읽지 못한 것은 다시 읽는다.
                    try:
                        known = (stamp, summary(self.load_result(name), name))
                    except Exception:  # noqa: BLE001 - 읽을 수 없는 파일 하나 때문에 목록 전체가 비지 않게 한다.
                        known = (stamp, None)
                kept[name] = known
            self._rows = kept
            return [row for _, row in kept.values() if row is not None]


def summary(result: dict, run_id: str) -> dict:
    """목록과 여러 건 표에 쓰는 한 줄 요약."""
    query, run, fields = result.get("query") or {}, result.get("run") or {}, result.get("fields") or {}
    state = state_of(result)

    def confirmed(name: str, key: str = "value") -> str:
        item = fields.get(name) or {}
        return str(item.get(key) or "") if item.get("status") == "adopted" else ""

    return {
        "run_id": run_id,
        "status": result.get("status", ""),
        "state": state.key,
        "label": state.label,
        "tone": state.tone,
        "title": query.get("title", ""),
        "venue": query.get("venue", ""),
        "year": query.get("year", ""),
        "adopted_count": (result.get("summary") or {}).get("adopted_count", 0),
        "presentation_date": confirmed("presentation_date"),
        "venue_name": confirmed("venue_name"),
        "host_country": confirmed("host_country", COUNTRY_CODE_KEY),
        "reason": result.get("reason", ""),
        "model": run.get("model", ""),
        "effort": run.get("effort", ""),
        "model_changed": bool(run.get("model_fallback")),
        "elapsed_seconds": run.get("elapsed_seconds"),
        "cost": cost_of(result),
        "left_running": LEFT_RUNNING in (result.get("warnings") or []),
    }


def recent_usage(rows: list[dict], model: str, effort: str, limit: int = 5) -> dict:
    """같은 모델·추론 강도로 끝낸 최근 조사의 시간(초)과 사용료(달러)의 범위.

    끝내지 못한 조사와 대체 모델로 바꾼 조사는 뺀다. 사용료를 모르는 조사가 섞였으면 사용료는 내지 않는다.
    """
    same = [row for row in rows if row["status"] != "failed" and not row["model_changed"]
            and (row["model"], row["effort"]) == (model, effort)
            and isinstance(row["elapsed_seconds"], (int, float))][:limit]
    if not same:
        return {"count": 0}
    seconds, costs = [row["elapsed_seconds"] for row in same], [row["cost"] for row in same]
    known = all(cost is not None for cost in costs)
    return {"count": len(same), "seconds": (min(seconds), max(seconds)), "cost": (min(costs), max(costs)) if known else None}


_HEADERS = {
    "title": {"title", "논문명", "제목", "논문 제목"},
    "venue": {"venue", "학술대회명", "학술대회", "출처명", "행사명"},
    "authors": {"authors", "author", "저자", "저자명"},
    "year": {"year", "연도", "날짜", "발표연도"},
}
SAMPLE_CSV = ("﻿title,venue,authors,year\n"
              "첫 번째 논문 제목,학술대회명 2026,저자1; 저자2,2026\n"
              "두 번째 논문 제목,다른 학술대회 2026,저자3,2026\n")


def _broken_quote(text: str) -> int:
    """따옴표가 맞지 않는 줄의 번호. 없으면 0."""
    number = 0
    try:
        for _ in csv.reader(io.StringIO(text, newline=""), strict=True):
            number += 1
    except csv.Error:
        return number + 1
    return 0


def parse_batch_csv(text: str) -> tuple[list[dict], list[str]]:
    """CSV 글을 조사 입력 목록으로. 칸 이름은 영어(title, venue, authors, year)나 한국어(논문명, 학술대회명, 저자, 연도)."""
    text = (text or "").lstrip("﻿")
    if text.startswith("PK\x03\x04"):
        return [], ["엑셀 파일은 바로 읽지 못합니다. 엑셀에서 'CSV UTF-8' 형식으로 저장해 고르세요"]
    try:
        lines = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error:
        return [], ["CSV의 꼴이 맞지 않습니다. 엑셀에서 'CSV UTF-8' 형식으로 다시 저장해 고르세요"]
    if not lines:
        return [], ["CSV가 비어 있습니다"]
    # 닫지 않은 따옴표가 있으면 뒤의 논문들이 그 칸에 들어간다. 여러 줄에 걸친 칸이 있을 때만 엄격히 다시 본다.
    if any("\n" in cell or "\r" in cell for row in lines for cell in row) and (number := _broken_quote(text)):
        return [], [f"{number}번째 줄의 따옴표(\")가 맞지 않습니다. 고친 뒤 다시 고르세요"]
    header = lines[0]
    columns: dict[str, int] = {}
    for index, name in enumerate(header):
        key = name.strip().lower()
        for field, aliases in _HEADERS.items():
            if key in aliases and field not in columns:
                columns[field] = index
    missing = [label for label, field in (("논문명", "title"), ("학술대회명", "venue"), ("저자", "authors")) if field not in columns]
    if missing:
        return [], [f"첫 줄에서 칸 이름을 찾지 못했습니다: {', '.join(missing)}. 엑셀에서 'CSV UTF-8' 형식으로 저장한 파일인지도 확인하세요"]
    rows, errors = [], []
    for line_no, row in enumerate(lines[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(rows) >= MAX_BATCH_ROWS:
            errors.append(f"{MAX_BATCH_ROWS}건까지만 받습니다. {line_no}번째 줄부터 뺐습니다")
            break

        def cell(field: str, row: list[str] = row) -> str:
            index = columns.get(field)
            return row[index].strip() if index is not None and index < len(row) else ""

        authors = [name.strip() for name in re.split(r"[;；]", cell("authors")) if name.strip()]
        values = {"title": cell("title"), "venue": cell("venue"), "authors": authors, "year": cell("year")}
        try:
            make_query(values["title"], values["venue"], authors, values["year"])
        except QueryError as exc:
            errors.append(f"{line_no}번째 줄: {exc}")
            continue
        rows.append(values)
    return rows, errors


def batch_csv(rows: list[dict]) -> str:
    """조사 입력을 `parse_batch_csv`가 다시 읽는 CSV로. 끝내지 못한 논문만 따로 저장할 때 쓴다."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["title", "venue", "authors", "year"])
    writer.writerows([row["title"], row["venue"], "; ".join(row["authors"]), row["year"]] for row in rows)
    return "\ufeff" + buffer.getvalue()
