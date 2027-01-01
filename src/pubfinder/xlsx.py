"""엑셀 파일(.xlsx)을 표준 라이브러리만으로 쓴다.

글은 모두 글자 그대로 넣으므로 `=`로 시작하는 값도 수식으로 읽히지 않는다. 첫 줄은 제목 줄로 고정하고 거르기 단추를 붙인다.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import IO, Iterable, NamedTuple, Union
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr

# 엑셀이 정한 한도. 넘기면 엑셀이 파일을 고치겠다고 묻거나 열지 못한다.
MAX_ROWS = 1_048_576
MAX_TEXT = 32_767
MAX_LINKS = 65_530
MAX_URL = 2_079

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml."
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
# XML에 넣을 수 없는 글자(제어 글자, 짝 잃은 반쪽 글자).
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
# 엑셀은 글 속의 `_x000D_` 같은 꼴을 글자 하나로 읽는다. 앞 밑줄을 `_x005F_`로 적어 글자 그대로 보이게 한다.
_ESCAPED = re.compile(r"_(?=x[0-9A-Fa-f]{4}_)")
_WEB = re.compile(r"(https?://)([^/?#]*)(.*)", re.I | re.S)
# 칸 모양: 0 글, 1 제목 줄, 2 주소.
_STYLES = (
    f'{_HEAD}<styleSheet xmlns="{_MAIN}">'
    '<fonts count="3">'
    '<font><sz val="10"/><color rgb="FF1F1F1F"/><name val="맑은 고딕"/><family val="3"/><charset val="129"/></font>'
    '<font><b/><sz val="10"/><color rgb="FF1F1F1F"/><name val="맑은 고딕"/><family val="3"/><charset val="129"/></font>'
    '<font><u/><sz val="10"/><color rgb="FF0B57D0"/><name val="맑은 고딕"/><family val="3"/><charset val="129"/></font>'
    '</fonts>'
    '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EDF3"/><bgColor indexed="64"/></patternFill></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="3">'
    + "".join(f'<xf numFmtId="0" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" applyFont="1" applyFill="1" '
              f'applyAlignment="1"><alignment vertical="{place}" wrapText="1"/></xf>'
              for font, fill, place in ((0, 0, "top"), (1, 2, "center"), (2, 0, "top")))
    + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


class Link(NamedTuple):
    """누르면 열리는 주소 칸."""

    url: str


Cell = Union[str, int, float, Link, None]


class Sheet(NamedTuple):
    name: str
    columns: tuple[tuple[str, float], ...]  # (칸 제목, 글자 수로 적은 너비)
    rows: Iterable[tuple[Cell, ...]]


def _units(text: str) -> int:
    """엑셀이 세는 글자 수(UTF-16). 이모지 같은 글자는 둘로 센다."""
    return len(text) + sum(char > "\uffff" for char in text)


def _text(value: str) -> str:
    text = _BAD.sub("", value.replace("\r\n", "\n").replace("\r", "\n"))
    if _units(text) > MAX_TEXT:
        text = text.encode("utf-16-le")[:(MAX_TEXT - 1) * 2].decode("utf-16-le", "ignore") + "…"
    return escape(_ESCAPED.sub("_x005F_", text))


def _column(index: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _target(url: str) -> tuple[str, str] | None:
    """누르는 주소로 쓸 (주소, # 뒤 자리). 웹 주소가 아니거나 엑셀이 받지 않는 꼴이면 None이고, 그때는 글로만 넣는다."""
    found = _WEB.fullmatch(_BAD.sub("", str(url or "")).strip())
    if not found:
        return None
    scheme, host, rest = found.groups()
    if not host.isascii():
        name, colon, port = host.partition(":")
        try:
            host = name.encode("idna").decode("ascii") + colon + port  # 한글 도메인은 `xn--` 꼴로 적는다.
        except UnicodeError:
            return None
    # 이미 %로 적힌 글자는 그대로 두고 빈칸·따옴표·한글처럼 그대로 적을 수 없는 글자만 바꾼다.
    host, rest = (quote(part, safe="%/:?#@!$&'()*+,;=-._~") for part in (host, rest))
    if not host or "%" in host:
        return None  # 도메인 자리에 빈칸 같은 글자가 든 주소가 하나만 있어도 엑셀이 파일 전체를 열지 못한다.
    address, _, place = f"{scheme}{host}{rest}".partition("#")
    return (address, place) if len(address) + len(place) < MAX_URL else None


def _cell(row: int, index: int, value: Cell, style: int = 0) -> str:
    if value is None or value == "":
        return ""
    where = f"{_column(index)}{row}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{where}" s="{style}"><v>{value}</v></c>'
    text = value.url if isinstance(value, Link) else str(value)
    return f'<c r="{where}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{_text(text)}</t></is></c>'


def _write_sheet(out: IO[bytes], sheet: Sheet, *, first: bool) -> tuple[int, list[str]]:
    """시트 하나를 줄마다 써 나간다. (줄 수, 주소 목록)을 돌려준다. 주소 차례가 관계 번호다."""
    def put(text: str) -> None:
        out.write(text.encode("utf-8"))

    selected = ' tabSelected="1"' if first else ""
    put(f'{_HEAD}<worksheet xmlns="{_MAIN}" xmlns:r="{_DOC}"><sheetViews><sheetView{selected} workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="15"/><cols>'
        + "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>'
                  for i, (_, width) in enumerate(sheet.columns, 1)) + "</cols><sheetData>")
    put('<row r="1">' + "".join(_cell(1, i, title, 1) for i, (title, _) in enumerate(sheet.columns)) + "</row>")
    count, targets, links = 1, [], []
    for count, row in enumerate(sheet.rows, 2):
        if count > MAX_ROWS:
            raise ValueError("엑셀 한 장에 들어가지 않을 만큼 많습니다. 나눠서 저장하세요")
        cells = []
        for index, value in enumerate(row):
            target = _target(value.url) if isinstance(value, Link) and len(targets) < MAX_LINKS else None
            if target:
                address, place = target
                targets.append(address)
                links.append(f'<hyperlink ref="{_column(index)}{count}" r:id="rId{len(targets)}"'
                             + (f" location={quoteattr(place)}" if place else "") + "/>")
            cells.append(_cell(count, index, value, 2 if target else 0))
        put(f'<row r="{count}">{"".join(cells)}</row>')
    put(f'</sheetData><autoFilter ref="A1:{_column(len(sheet.columns) - 1)}{count}"/>'
        + (f'<hyperlinks>{"".join(links)}</hyperlinks>' if links else "") + "</worksheet>")
    return count, targets


def write(target: Path | IO[bytes], sheets: list[Sheet]) -> None:
    """시트들을 한 파일로 쓴다. 줄은 하나씩 받아 바로 쓰므로 많아도 메모리를 적게 쓴다."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as book:
        sizes = []
        for number, sheet in enumerate(sheets, 1):
            with book.open(f"xl/worksheets/sheet{number}.xml", "w", force_zip64=True) as out:
                count, targets = _write_sheet(out, sheet, first=number == 1)
            sizes.append(count)
            if targets:
                book.writestr(f"xl/worksheets/_rels/sheet{number}.xml.rels", f'{_HEAD}<Relationships xmlns="{_RELS}">' + "".join(
                    f'<Relationship Id="rId{i}" Type="{_DOC}/hyperlink" Target={quoteattr(address)} TargetMode="External"/>'
                    for i, address in enumerate(targets, 1)) + "</Relationships>")
        book.writestr("xl/styles.xml", _STYLES)
        names = [sheet.name.replace("'", "''") for sheet in sheets]
        book.writestr("xl/workbook.xml", f'{_HEAD}<workbook xmlns="{_MAIN}" xmlns:r="{_DOC}"><sheets>' + "".join(
            f'<sheet name={quoteattr(sheet.name)} sheetId="{number}" r:id="rId{number}"/>'
            for number, sheet in enumerate(sheets, 1)) + "</sheets><definedNames>" + "".join(
            f'<definedName name="_xlnm._FilterDatabase" localSheetId="{index}" hidden="1">'
            + escape(f"'{names[index]}'!$A$1:${_column(len(sheet.columns) - 1)}${sizes[index]}") + "</definedName>"
            for index, sheet in enumerate(sheets)) + "</definedNames></workbook>")
        book.writestr("xl/_rels/workbook.xml.rels", f'{_HEAD}<Relationships xmlns="{_RELS}">' + "".join(
            f'<Relationship Id="rId{number}" Type="{_DOC}/worksheet" Target="worksheets/sheet{number}.xml"/>'
            for number, _ in enumerate(sheets, 1)) + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_DOC}/styles" Target="styles.xml"/>'
            "</Relationships>")
        book.writestr("_rels/.rels", f'{_HEAD}<Relationships xmlns="{_RELS}"><Relationship Id="rId1" '
                      f'Type="{_DOC}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("[Content_Types].xml", f'{_HEAD}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/>'
                      f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPE}sheet.main+xml"/>'
                      f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}styles+xml"/>' + "".join(
                          f'<Override PartName="/xl/worksheets/sheet{number}.xml" ContentType="{_TYPE}worksheet+xml"/>'
                          for number, _ in enumerate(sheets, 1)) + "</Types>")
