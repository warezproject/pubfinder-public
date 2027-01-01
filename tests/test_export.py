"""결과를 엑셀 파일과 CSV로 쓰기. 쓴 파일을 표준 라이브러리로 다시 풀어 내용을 본다."""

import csv
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pubfinder import xlsx
from pubfinder.desktop.export import csv_rows, save
from tests import helpers as h

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
RELATION = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def read_sheet(path: Path, number: int) -> tuple[list[dict[str, str]], dict[str, str]]:
    """(첫 줄의 제목으로 읽은 줄들, 칸 → 누르면 열리는 주소)."""
    with zipfile.ZipFile(path) as book:
        root = ElementTree.fromstring(book.read(f"xl/worksheets/sheet{number}.xml"))
        name = f"xl/worksheets/_rels/sheet{number}.xml.rels"
        targets = ({item.get("Id"): item.get("Target") for item in ElementTree.fromstring(book.read(name))}
                   if name in book.namelist() else {})
    rows = []
    for row in root.findall("m:sheetData/m:row", NS):
        rows.append({re.sub(r"\d", "", cell.get("r")): "".join(cell.itertext()) for cell in row})
    titles = rows[0]
    links = {item.get("ref"): targets[item.get(RELATION)] for item in root.findall("m:hyperlinks/m:hyperlink", NS)}
    return [{titles[key]: value for key, value in row.items()} for row in rows[1:]], links


class ExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_xlsx_has_results_and_evidence(self):
        observed = h.observations(with_time=False)
        run = {"elapsed_seconds": 210.0, "model": "fake-provider/fake-model", "effort": "medium",
               "sessions": {"primary": {"usage": {"cost_total": 0.1}}}}
        good = h.full_result(review_obs=observed, run=run)
        bad = {"status": "failed", "reason": "primary:incomplete", "query": {"title": "끝내지 못한 논문"}, "run": {}}
        path = self.folder / "결과.xlsx"
        self.assertEqual(save(path, [("20270101T101010-00000001", good), ("20270101T101011-00000002", bad)]), 2)
        with zipfile.ZipFile(path) as book:
            for name in book.namelist():
                ElementTree.fromstring(book.read(name))  # 모든 부분이 올바른 XML이다.
        (first, second), _ = read_sheet(path, 1)
        self.assertEqual((first["상태"], first["발표일"], first["국내·국제 구분"], first["개최국"], first["국가 코드"]),
                         ("확인됨", "2026-06-10", "국제", "Republic of Korea", "KR"))
        self.assertEqual((first["조사한 때"], first["걸린 시간(분)"], first["사용료(달러, Aside 기록)"], first["추론 강도"]),
                         ("2027-01-01 10:10", "3.5", "0.1", "보통"))
        self.assertNotIn("발표 시각", first)  # 확인하지 못한 값은 비운다.
        self.assertIn("확인하지 못했지만 찾은 값이 있는 항목: 발표 시각", first["직접 볼 것"])
        self.assertEqual((second["상태"], second["끝내지 못한 까닭"]), ("끝내지 못함", "시간이 넘음"))
        evidence, links = read_sheet(path, 2)
        date = next(row for row in evidence if row["항목"] == "발표일")
        self.assertEqual((date["확인"], date["값"], date["원문"], date["주소"]), ("확인", "2026-06-10", "원문 확인", h.PROGRAM_URL))
        clock = next(row for row in evidence if row["항목"] == "발표 시각")
        self.assertEqual((clock["확인"], clock["값"], clock["조사"]), ("확인 못 함", "14:00-15:30", "1차 조사"))
        self.assertIn("한쪽 조사만 찾음", clock["까닭"])
        self.assertIn(h.PROGRAM_URL, links.values())
        self.assertEqual({row["항목"] for row in evidence} & {"한글 제목"}, {"한글 제목"})  # 값이 없는 항목도 한 줄 있다.

    def test_evidence_sheet_has_every_sentence_and_says_what_was_not_checked(self):
        sentences = [h.ev(h.PROGRAM_URL, "Session B2: Probing Methods, Wednesday 10 June 2026", "official_program"),
                     h.ev(h.PROGRAM_URL, "Wednesday 10 June 2026, 14:00-15:30", "official_program")]
        observed = h.observations()
        observed["fields"]["presentation_date"] = h.claim("2026-06-10", "individual_presentation", sentences)
        path = self.folder / "결과.xlsx"
        for captures, proof in ((None, "원문 확인"), ({}, "다시 열지 않음")):
            result = h.full_result(observed, captures=captures)
            save(path, iter([("20270101T101010-00000001", result)]))
            (row,), _ = read_sheet(path, 1)
            dates = [row for row in read_sheet(path, 2)[0] if row["항목"] == "발표일"]
            self.assertEqual({row["근거 문장"] for row in dates}, {sentence["quote"] for sentence in sentences})
            self.assertEqual({row["원문"] for row in dates}, {proof})
            self.assertEqual("원문에서 문장을 확인하지 못한 항목" in row.get("직접 볼 것", ""), captures == {})

    def test_title_that_was_not_compared_comes_first(self):
        no_date = h.observations()
        no_date["fields"]["presentation_date"] = h.unknown()
        for observed, state in ((h.observations(), "확인됨"), (no_date, "발표일 확인 안 됨")):
            result = h.full_result(observed, observed, query=h.make_test_query(title="지어낸 학술대회 논문"))
            header, row = csv_rows([("20270101T101010-00000001", result)])
            cells = dict(zip(header, row, strict=True))
            self.assertEqual(cells["상태"], state)
            self.assertIn("견주지 못했습니다", cells["직접 볼 것"].split(" / ")[0].split("\n")[0])

    def test_csv_keeps_korean_and_does_not_run_formulas(self):
        result = h.full_result(query=h.make_test_query(title='=HYPERLINK("https://example.org")'))
        path = self.folder / "결과.csv"
        self.assertEqual(save(path, iter([("20270101T101010-00000001", result)])), 1)
        self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
        with path.open(encoding="utf-8-sig", newline="") as file:
            row = next(csv.DictReader(file))
        self.assertEqual(row["입력 논문명"], '\'=HYPERLINK("https://example.org")')
        self.assertEqual(row["발표일"], "2026-06-10")

    def test_failed_save_keeps_the_old_file(self):
        path = self.folder / "결과.xlsx"
        path.write_bytes(b"old")

        def broken():
            yield "20270101T101010-00000001", h.full_result()
            raise OSError("읽다가 오류")

        for results, error in ((broken(), OSError), (iter(()), ValueError)):
            with self.assertRaises(error):
                save(path, results)
            self.assertEqual(path.read_bytes(), b"old")
        with self.assertRaisesRegex(ValueError, "xlsx"):
            save(self.folder / "결과.txt", iter(()))
        self.assertEqual([item.name for item in self.folder.iterdir()], ["결과.xlsx"])  # 쓰다 만 파일이 남지 않는다.


class XlsxTests(unittest.TestCase):
    def write(self, *values) -> tuple[list[dict[str, str]], dict[str, str], bytes]:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.xlsx"
            xlsx.write(path, [xlsx.Sheet("시트 & '하나'", (("값", 10.0), ("수", 5.0)), [(value, 1) for value in values])])
            with zipfile.ZipFile(path) as book:
                raw = book.read("xl/worksheets/sheet1.xml")
                ElementTree.fromstring(book.read("xl/workbook.xml"))
            return *read_sheet(path, 1), raw

    def test_text_stays_text(self):
        rows, _, raw = self.write("=1+1", "<b>&amp;", "줄\r\n바꿈", "종\x07소리", "짝\ud83d없음", "_x000D_", "가" * 40000)
        values = [row["값"] for row in rows]
        self.assertEqual(values[:5], ["=1+1", "<b>&amp;", "줄\n바꿈", "종소리", "짝없음"])
        self.assertEqual(values[5], "_x005F_x000D_")  # 엑셀은 이것을 `_x000D_`로 보인다.
        self.assertEqual((len(values[6]), values[6][-1]), (32767, "…"))
        self.assertNotIn(b"<f>", raw)

    def test_only_web_addresses_become_links(self):
        rows, links, _ = self.write(xlsx.Link("https://example.org/가 나?q=1#자리"), xlsx.Link("file:///C:/a.exe"),
                                    xlsx.Link("https://example.org/" + "a" * 2100))
        self.assertEqual(links, {"A2": "https://example.org/%EA%B0%80%20%EB%82%98?q=1"})
        self.assertEqual(rows[1]["값"], "file:///C:/a.exe")

    def test_addresses_excel_cannot_open_stay_text(self):
        # 도메인 자리에 한글이나 빈칸이 있는 주소가 하나만 있어도 엑셀이 파일 전체를 열지 못했다.
        addresses = ["https://한글주소.example/a", "https://conf.example .org/a", "https://conf%20x.example.org/", "https:///a", "https://a..한글/b",
                     "http://한글주소.한국:8080/a"]
        rows, links, _ = self.write(*map(xlsx.Link, addresses))
        name, top = (f"xn--{word.encode('punycode').decode()}" for word in ("한글주소", "한국"))
        self.assertEqual(links, {"A2": f"https://{name}.example/a", "A7": f"http://{name}.{top}:8080/a"})
        self.assertEqual([row["값"] for row in rows], addresses)


if __name__ == "__main__":
    unittest.main()
