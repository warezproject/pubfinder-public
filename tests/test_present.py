"""결과를 사람에게 보일 말로 바꾸는 규칙. 판정은 실제 코드가 하고, 여기서는 무엇을 어떤 차례로 보이는지만 본다."""

import copy
import unittest

from pubfinder.output import render_text
from pubfinder.present import (
    NO_MATCH,
    SHORT_QUOTE,
    comparison,
    cost_of,
    field_view,
    field_views,
    notices,
    reason_text,
    same_title,
    state_of,
    was_cancelled,
)
from pubfinder.runner import LEFT_RUNNING
from tests import helpers as h

OTHER = "A Different Made-up Paper That Shares Only a Few Words"


def changed(**fields) -> dict:
    """기본 조사에서 몇 항목만 바꾼 것."""
    observed = h.observations()
    observed["fields"].update(fields)
    return observed


def failed(reason: str, **sessions) -> dict:
    return {"status": "failed", "reason": reason, "query": {"title": h.TITLE}, "run": {"sessions": sessions}}


class StateTests(unittest.TestCase):
    def test_verified_and_title_differs(self):
        result = h.full_result()
        self.assertEqual((state_of(result).key, state_of(result).label), ("verified", "확인됨"))
        # 같은 논문이라고 판정했어도 찾은 제목이 입력과 다르면 사람이 먼저 보게 한다.
        result = h.full_result(query=h.make_test_query(title=OTHER))
        self.assertEqual(result["status"], "verified")
        self.assertEqual((state_of(result).label, state_of(result).tone), ("제목 다름", "warn"))
        self.assertTrue(field_view(result, "title_en").differs)
        self.assertEqual(field_view(result, "title_en").proof, "입력과 다름 · 원문 확인")
        self.assertIn("입력과 다른 항목: 영문 제목", " ".join(notices(result)))

    def test_partial_results_say_what_is_missing(self):
        no_date = changed(presentation_date=h.unknown())
        self.assertEqual(state_of(h.full_result(no_date, no_date)).label, "발표일 확인 안 됨")
        no_title = changed(title_en=h.unknown())
        self.assertEqual(state_of(h.full_result(no_title, no_title)).label, "제목 확인 안 됨")
        # 발표일이 없을 때도 제목이 다르거나 견주지 못했으면 함께 적는다.
        self.assertNotIn("제목", state_of(h.full_result(no_date, no_date)).detail)
        for title, text in ((OTHER, "찾은 제목도 입력한 제목과 다릅니다"), ("지어낸 학술대회 논문", "제목도 입력한 제목과 견주지 못했습니다")):
            state = state_of(h.full_result(no_date, no_date, query=h.make_test_query(title=title)))
            self.assertEqual(state.label, "발표일 확인 안 됨")
            self.assertIn(text, state.detail)
        # 같은 논문인지 합의하지 못하면 행사 항목만 남는다.
        self.assertEqual(state_of(h.full_result(reconcile=h.agree_all(identity="disagree"))).label, "행사 정보만 확인")

    def test_not_found_is_not_shown_as_not_presented(self):
        state = state_of({"status": "not_found"})
        self.assertEqual(state.label, "찾지 못함")
        self.assertIn("발표하지 않았다는 뜻은 아닙니다", state.detail)

    def test_title_in_another_language_was_not_compared(self):
        # 한글 제목으로 물었는데 원문에는 영문 제목만 있으면 견준 것이 없다. 같다고 적지 않는다.
        result = h.full_result(query=h.make_test_query(title="지어낸 학술대회 논문"))
        self.assertEqual(comparison(result).get("title_en"), None)
        self.assertEqual(state_of(result).key, "verified")
        self.assertIn("견주지 못했습니다", state_of(result).detail)

    def test_same_title_ignores_only_spacing_and_marks(self):
        self.assertTrue(same_title("GPT-4: A Study", "gpt4 a  study."))
        self.assertTrue(same_title("한글 제목 - 부제", "한글제목: 부제"))
        self.assertFalse(same_title("C++ 연구", "C 연구"))
        self.assertFalse(same_title("A Study of X", "A Study of Y"))
        self.assertTrue(same_title("한국어·영어 말뭉치 연구", "한국어‧영어 말뭉치 연구"))
        self.assertTrue(same_title("지어낸 ´말´ 연구", "지어낸 말 연구"))
        for first, second in (("2.8 GHz 안테나", "28 GHz 안테나"), ("3·1 운동 기록", "31 운동 기록")):
            self.assertFalse(same_title(first, second), first)  # 숫자 사이의 점은 값을 바꾼다.
            self.assertTrue(same_title(first, first.replace("·", "ㆍ")), first)

    def test_cancelled_results_from_older_versions(self):
        stopped = {"termination": "cancelled"}
        self.assertEqual(state_of(failed("cancelled")).label, "취소함")
        # 0.3.3까지는 취소도 시간 초과와 같은 사유로 남았다.
        self.assertTrue(was_cancelled(failed("primary:incomplete", primary=stopped)))
        self.assertFalse(was_cancelled(failed("primary:incomplete", primary={"termination": "timeout"})))
        self.assertEqual(state_of(failed("primary:incomplete", primary={"termination": "timeout"})).label, "끝내지 못함")
        # 1차 조사가 시간을 넘겨 프로그램이 2차 조사를 멈춘 것은 취소가 아니다.
        self.assertFalse(was_cancelled(failed("primary:incomplete", primary={"termination": "timeout"}, review=stopped)))

    def test_unknown_status_is_shown_as_is(self):
        self.assertEqual(state_of({"status": "later", "status_text": "새 상태"}).label, "새 상태")


class QuoteTests(unittest.TestCase):
    def test_checked_quote_comes_first(self):
        # 첫 문장이 원문에 없고 둘째 문장이 있으면, 원문에서 확인한 둘째 문장을 먼저 보인다.
        wrong = h.ev(h.PROGRAM_URL, "This sentence is not on the page at all", "official_program")
        right = h.ev(h.PROGRAM_URL, "Session B2: Probing Methods, Wednesday 10 June 2026", "official_program")
        observed = changed(presentation_date=h.claim("2026-06-10", "individual_presentation", [wrong, right]))
        view = field_view(h.full_result(observed), "presentation_date")
        self.assertEqual([quote.ok for quote in view.quotes], [True, False])
        self.assertEqual(view.quotes[0].text, right["quote"])
        self.assertEqual(view.quotes[1].why, NO_MATCH)
        self.assertEqual((view.mark, view.proof, view.tone), ("✓ 확인", "원문 확인", "ok"))

    def test_confirmed_without_a_checked_quote_is_a_warning(self):
        short = [h.ev(h.PROGRAM_URL, "B2", "official_program")]
        observed = changed(session=h.claim("B2: Probing Methods", "paper_metadata", short))
        view = field_view(h.full_result(observed, observed), "session")
        self.assertTrue(view.confirmed)
        self.assertEqual((view.proof, view.tone, view.quotes[0].why), ("원문에서 확인 못 함", "warn", SHORT_QUOTE))

    def test_why_a_source_could_not_be_checked(self):
        for status, text in (("blocked", "접근이 막혀"), ("too_large", "파일이 커서"), ("parse_failed", "PDF를 읽지 못함"),
                             ("access_failed", "주소를 다시 열지 못함")):
            captures = {h.EVENT_URL: h.page_capture(h.EVENT_URL), h.PROGRAM_URL: {"status": status, "kind": "page"}}
            view = field_view(h.full_result(captures=captures), "presentation_date")
            self.assertIn(text, view.quotes[0].why)
            self.assertEqual(view.tone, "warn")

    def test_values_found_for_an_unconfirmed_field(self):
        # 한쪽 조사만 찾은 값도 어느 조사가 어디서 찾았는지 보인다.
        result = h.full_result(review_obs=changed(presentation_time=h.unknown("no time on the page")))
        view = field_view(result, "presentation_time")
        self.assertEqual((view.mark, view.reason, view.proof), ("확인 못 함", "한쪽 조사만 찾음 · 직접 확인", "찾은 값 있음"))
        first, second = view.found
        self.assertEqual((first.role, first.value, first.quotes[0].url), ("1차 조사", "14:00-15:30", h.PROGRAM_URL))
        self.assertEqual((second.role, second.value, second.memo), ("2차 조사", "", "no time on the page"))
        # 값을 낸 조사가 있으면 '찾지 못함'이라고 적지 않는다.
        self.assertEqual(reason_text("unconfirmed"), "두 조사 모두 찾지 못함")
        self.assertNotIn("찾지 못함", reason_text("unconfirmed", found=True))

    def test_results_without_recorded_evidence_still_show(self):
        result = {"status": "verified", "fields": {"session": {"status": "adopted", "value": "B2"},
                                                   "presentation_time": {"status": "not_adopted", "reason_text": "예전 까닭"}}}
        views = {view.name: view for view in field_views(result)}
        self.assertEqual((len(views), views["session"].value, views["session"].quotes), (13, "B2", ()))
        self.assertEqual(views["presentation_time"].reason, "예전 까닭")
        self.assertEqual(field_views(failed("primary:incomplete")), [])


class NoticeTests(unittest.TestCase):
    def test_window_leaves_out_command_line_words(self):
        result = h.full_result(query=h.make_test_query(year="", venue="IMAGCONF"),
                               warnings=("1차 결과: 형식을 다듬음(code_word)",))
        window, terminal = " ".join(notices(result)), " ".join(notices(result, window=False))
        self.assertNotIn("--year", window)
        self.assertNotIn("code_word", window)
        self.assertIn("연도를 적고 다시 조사하면", window)
        self.assertIn("--year", terminal)
        self.assertIn("code_word", terminal)

    def test_year_is_not_blamed_when_the_paper_was_not_found(self):
        result = h.full_result(query=h.make_test_query(year="", venue="IMAGCONF"))
        for status, told in (("partial", True), ("not_found", False), ("blocked", False)):
            self.assertEqual("다시 조사하면 확인합니다" in " ".join(notices({**result, "status": status})), told, status)

    def test_notes_written_by_the_run_have_no_codes(self):
        fallback = "a/b 모델을 쓸 수 없어(잔액 부족) 대체 모델 c/d로 바꿔 조사했습니다(credit balance is too low)."
        warnings = (LEFT_RUNNING, fallback, "차단돼 다시 열지 못한 근거 주소 2개가 있습니다.",
                    "대조 답을 쓰지 못해 문자열 일치 정책으로 판정했습니다(failed:incomplete).",
                    "확인 조사를 끝내지 못해 한쪽만 찾은 항목은 채택하지 않았습니다(result_missing).")
        shown = notices(h.full_result(warnings=warnings))
        self.assertEqual(len(shown), len(warnings))
        self.assertEqual(shown[0], LEFT_RUNNING)
        self.assertIn("2개", shown[2])
        self.assertNotRegex(" ".join(shown), "credit|차단|incomplete|result_missing|채택")

    def test_date_outside_the_given_year_is_pointed_out(self):
        result = h.full_result()
        self.assertNotIn("연도", " ".join(notices(result)))
        result["fields"]["presentation_date"]["value"] = "2025-12-30"
        self.assertIn("확인한 발표일의 연도가 입력한 연도와 다릅니다", " ".join(notices(result)))

    def test_summary_names_the_source_problem(self):
        captures = {h.EVENT_URL: h.page_capture(h.EVENT_URL), h.PROGRAM_URL: {"status": "blocked", "kind": "page"}}
        text = render_text(h.full_result(captures=captures, review_obs=changed(presentation_time=h.unknown())))
        self.assertIn("✓ 발표일: 2026-06-10 (원문에서 확인 못 함: 접근이 막혀 다시 열지 못함)", text)
        self.assertIn("✓ 장소: Busan, Republic of Korea (원문 확인)", text)
        self.assertIn("· 발표 시각: 확인 못 함 - 한쪽 조사만 찾음", text)
        self.assertIn(f"1차 조사: 14:00-15:30 {h.PROGRAM_URL}", text)

    def test_showing_does_not_change_the_result(self):
        result = h.full_result(query=h.make_test_query(title=OTHER))
        before = copy.deepcopy(result)
        render_text(result), notices(result), field_views(result), state_of(result)
        self.assertEqual(result, before)

    def test_cost_is_known_only_when_every_session_has_it(self):
        sessions = {"primary": {"usage": {"cost_total": 0.1}}, "review": {"usage": {"cost_total": 0.25}}}
        self.assertEqual(cost_of({"run": {"sessions": sessions}}), 0.35)
        self.assertIsNone(cost_of({"run": {"sessions": {**sessions, "reconcile": {"usage": None}}}}))
        self.assertIsNone(cost_of({}))


if __name__ == "__main__":
    unittest.main()
