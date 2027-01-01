"""한쪽 조사만 찾은 항목의 같은 자리 확인 조사: 대상·위치 뽑기, 채택 규칙, 가짜 Aside로 도는 전체 흐름."""

import copy
import json
import unittest
from pathlib import Path

from pubfinder.confirmation import confirmation_hints, confirmation_targets, one_sided_composite
from pubfinder.output import build_result, render_text
from pubfinder.prompts import CONFIRM_SCHEMA
from pubfinder.quotes import capture_summary
from pubfinder.reconcile import parse_reconcile
from pubfinder.results import ResultError, parse_confirmation_result
from pubfinder.runner import Run, RunOptions
from pubfinder.verdict import CONFIRM_POLICY, RECONCILE_POLICY, STRING_POLICY, judge, make_bundle, report, verify_result
from tests import helpers as h
from tests.fakes import scenes


def without(*names: str, identity: bool = True) -> dict:
    obs = h.observations()
    for name in names:
        obs["fields"][name] = h.unknown(**({"country_code": ""} if name == "host_country" else {}))
    if not identity:
        obs["identity"] = h.unknown()
    return obs


def changed(name: str, **values) -> dict:
    obs = h.observations()
    obs["fields"][name].update(values)
    return obs


def confirmed_bundle(primary: dict, review: dict, confirm: dict, *, first: dict | None = None,
                     second: dict | None = None, year: str = "2026", captures: dict | None = None) -> dict:
    query = h.make_test_query(year=year, venue="IMAGCONF" if not year else h.VENUE)
    one = report("primary", copy.deepcopy(primary), run_id="run-1", session_id="session-a")
    two = report("review", copy.deepcopy(review), run_id="run-1", session_id="session-b", review_run_id="review-1")
    three = report("confirm", copy.deepcopy(confirm), run_id="run-1", session_id="session-c")
    targets = confirmation_targets(one, two)
    pages = captures if captures is not None else {url: h.page_capture(url) for url in h.PAGES}
    return make_bundle(
        query.source_input(), outcome="found", review_run_id="review-1", primary=one, review=two,
        captures=capture_summary([one, two, three], pages), reconcile=parse_reconcile(first or h.agree_all()),
        korean_place_as_korea=True, excluded_domains=("arxiv.org",),
        confirmation={"run_id": "confirm-1", "targets": targets, "hints": confirmation_hints(one, two, targets),
                      "report": three, "reconcile": parse_reconcile(second or h.agree_all())})


class TargetTests(unittest.TestCase):
    def test_only_fields_found_by_exactly_one_side_are_targets(self):
        targets = confirmation_targets(without("session"), without("organizer", identity=False))
        self.assertEqual(targets, {"identity": True, "fields": ["organizer", "session"]})
        self.assertEqual(confirmation_targets(h.observations(), h.observations()), {"identity": False, "fields": []})

    def test_hints_give_places_but_never_the_value(self):
        primary = h.observations()
        primary["fields"]["session"]["evidence"][0]["locator"] = "row under B2: probing methods, page 3"
        review = without("session")
        hints = confirmation_hints(primary, review, confirmation_targets(primary, review))
        self.assertEqual(hints, [{"target": "session", "url": h.PROGRAM_URL, "scope": "official_program",
                                  "locator": "row under [값 생략], page 3"}])

    def test_composite_takes_the_side_that_found_the_value(self):
        primary, review = without("session", identity=False), without("organizer")
        composite = one_sided_composite(primary, review, confirmation_targets(primary, review), year="2026")
        self.assertEqual(composite["identity"]["value"], "same_paper")
        self.assertEqual(composite["fields"]["session"]["value"], "B2: Probing Methods")
        self.assertEqual(composite["fields"]["organizer"]["value"], "Imaginary Results Society")


class VerdictTests(unittest.TestCase):
    def test_confirmed_value_is_adopted_from_the_side_that_found_it(self):
        for primary, review in ((without("session"), h.observations()), (h.observations(), without("session"))):
            verdict = judge(confirmed_bundle(primary, review, h.observations()))
            self.assertEqual(verdict["policy"], CONFIRM_POLICY)
            self.assertEqual(verdict["accepted"]["session"], "B2: Probing Methods")
            self.assertEqual(verdict["fields"]["session"]["rule"], "confirmation_agree")
            self.assertEqual(verdict["confirmation"]["adopted"], ["session"])

    def test_other_fields_keep_their_first_verdict(self):
        bundle = confirmed_bundle(without("session"), h.observations(), h.observations(),
                                  first=h.agree_all(disagree=("organizer",)))
        verdict = judge(bundle)
        self.assertEqual(verdict["fields"]["organizer"]["rule"], "reconcile_disagree")
        before = judge({**bundle, "confirmation": {**bundle["confirmation"], "reconcile": None}})
        self.assertEqual(before["policy"], RECONCILE_POLICY)
        self.assertEqual(before["fields"]["session"]["rule"], "one_sided")
        self.assertEqual({k: v for k, v in before["fields"].items() if k != "session"},
                         {k: v for k, v in verdict["fields"].items() if k != "session"})

    def test_missing_or_different_confirmation_is_not_adopted(self):
        missing = judge(confirmed_bundle(without("session"), h.observations(), without("session")))
        self.assertEqual(missing["fields"]["session"]["rule"], "confirmation_unconfirmed")
        different = judge(confirmed_bundle(without("session"), h.observations(), changed("session", value="C9: Other"),
                                           second=h.agree_all(disagree=("session",))))
        self.assertEqual(different["fields"]["session"]["rule"], "confirmation_reconcile_disagree")
        self.assertEqual(len(different["conflicts"]["session"]), 2)
        for verdict in (missing, different):
            self.assertNotIn("session", verdict["accepted"])

    def test_country_still_needs_direct_captured_quotes(self):
        primary = without("host_country")
        self.assertEqual(judge(confirmed_bundle(primary, h.observations(), h.observations()))
                         ["fields"]["host_country"]["country_code"], "KR")
        verdict = judge(confirmed_bundle(primary, h.observations(), h.observations(), captures={}))
        self.assertEqual(verdict["fields"]["host_country"]["rule"], "confirmation_capture_unverified")

    def test_dates_must_fall_in_the_event_year(self):
        primary, other = without("presentation_date"), changed("presentation_date", value="2025-06-10")
        verdict = judge(confirmed_bundle(primary, other, other))
        self.assertEqual(verdict["fields"]["presentation_date"]["rule"], "confirmation_year_mismatch")
        # 입력 연도가 없으면 두 보고가 합의한 행사연도와 비교한다.
        verdict = judge(confirmed_bundle(primary, h.observations(), h.observations(), year=""))
        self.assertEqual(verdict["accepted"]["presentation_date"], "2026-06-10")

    def test_identity_found_by_one_side_can_be_confirmed(self):
        primary = without(identity=False)
        first = h.agree_all(identity="review_only")
        verdict = judge(confirmed_bundle(primary, h.observations(), h.observations(), first=first))
        self.assertTrue(verdict["identity_agreed"] and verdict["confirmation"]["identity"] and verdict["core_verified"])
        self.assertEqual(verdict["fields"]["title_en"]["rule"], "confirmation_identity")
        for confirm, second in ((without(identity=False), h.agree_all()),
                                (h.observations(), h.agree_all(identity="primary_only"))):
            verdict = judge(confirmed_bundle(primary, h.observations(), confirm, first=first, second=second))
            self.assertFalse(verdict["identity_agreed"])
            self.assertEqual(verdict["fields"]["title_en"]["rule"], "identity_not_agreed")

    def test_tampered_confirmation_is_rejected(self):
        good = confirmed_bundle(without("session"), h.observations(), h.observations())
        for change in (lambda c: c["targets"]["fields"].append("organizer"), lambda c: c["hints"].clear(),
                       lambda c: c["report"].update(session_id="session-a"), lambda c: c.update(run_id="")):
            bundle = copy.deepcopy(good)
            change(bundle["confirmation"])
            self.assertEqual(judge(bundle)["policy"], "invalid")

    def test_result_shows_what_the_confirmation_did(self):
        query = h.make_test_query()
        bundle = confirmed_bundle(without("session"), h.observations(), h.observations())
        result = build_result(query, bundle=bundle, verdict=judge(bundle), run={}, captures=[], warnings=[])
        self.assertEqual(result["fields"]["session"]["adopted_by"], "confirmation")
        self.assertEqual(result["fields"]["session"]["candidates"]["confirm"]["value"], "B2: Probing Methods")
        self.assertNotIn("confirm", result["fields"]["organizer"]["candidates"])
        self.assertIn("한 번 더 확인해 일치", render_text(result))
        self.assertTrue(verify_result(result))


class MissingMemoTests(unittest.TestCase):
    def test_missing_memo_keys_do_not_discard_the_whole_report(self):
        raw = {"schema_version": CONFIRM_SCHEMA, "run_id": "r", "confirmation_run_id": "c", **h.observations()}
        evidence = raw["fields"]["venue_name"]["evidence"][0]
        del evidence["observation"], raw["event"]["evidence"][0]["locator"]
        parsed = parse_confirmation_result(json.dumps(raw).encode(), run_id="r", confirmation_run_id="c")
        self.assertEqual(parsed["observations"]["fields"]["venue_name"]["evidence"][0]["observation"], "")
        for key in ("quote", "url", "scope", "tool"):
            broken = copy.deepcopy(raw)
            del broken["fields"]["venue_name"]["evidence"][0][key]
            with self.assertRaises(ResultError):
                parse_confirmation_result(json.dumps(broken).encode(), run_id="r", confirmation_run_id="c")


class FlowTests(unittest.TestCase):
    def play(self, change=None, **options):
        scene = scenes.default_scene()
        scene["exec"]["review"]["result"] = scenes.review_result(without("session", "organizer"))
        scene["exec"]["confirm"] = {"result": scenes.confirm_result(h.observations())}
        scene["exec"]["reconcile-confirm"] = {"final_text": h.agree_all()}
        if change:
            change(scene)
        with scenes.fake_aside(scene) as (settings, root, calls):
            result = Run(h.make_test_query(), settings, RunOptions(out_dir=root / "runs", **options),
                         resolve=scenes.fake_resolve).execute()
            folder = Path(result["run"]["out_dir"])
            sent = folder / "exec-confirm" / "instructions.txt"
            return (result, len([c for c in calls() if c[:1] == ["exec"]]),
                    sent.read_text(encoding="utf-8") if sent.is_file() else "")

    def test_one_sided_fields_are_confirmed_by_a_third_session(self):
        result, sessions, sent = self.play()
        self.assertEqual((sessions, result["summary"]["policy"]), (5, CONFIRM_POLICY))
        self.assertEqual(result["summary"]["adopted_by_confirmation"], ["organizer", "session"])
        self.assertEqual(result["run"]["confirmation"]["status"], "completed")
        self.assertTrue(verify_result(result))
        self.assertIn(h.PROGRAM_URL, sent)
        self.assertIn("늘 판단: identity, event\n확인할 fields 항목: organizer, session\n", sent)
        for value in ("B2: Probing Methods", "Imaginary Results Society"):
            self.assertNotIn(value, sent, "앞 조사의 값을 알려 주면 안 된다")

    def test_no_third_session_when_off_or_not_needed(self):
        result, sessions, _ = self.play(confirmation=False)
        self.assertEqual((sessions, result["run"]["confirmation"]["status"]), (3, "disabled"))
        self.assertEqual(result["fields"]["session"]["reason"], "one_sided")

        def same(scene):
            scene["exec"]["review"]["result"] = scenes.review_result(h.observations())

        result, sessions, _ = self.play(same)
        self.assertEqual((sessions, result["run"]["confirmation"]["status"]), (3, "not_needed"))

    def test_failed_confirmation_leaves_the_two_session_result(self):
        result, sessions, _ = self.play(lambda scene: scene["exec"].update(confirm={}))
        self.assertEqual((sessions, result["status"], result["summary"]["policy"]), (4, "verified", RECONCILE_POLICY))
        self.assertEqual(result["run"]["confirmation"]["status"], "result_missing")
        self.assertTrue(any("확인 조사를 끝내지 못해" in note for note in result["warnings"]))

    def test_string_policy_does_not_use_the_confirmation(self):
        def broken(scene):
            scene["exec"]["reconcile"]["final_text"] = "no json"

        result, _, _ = self.play(broken)
        self.assertEqual(result["summary"]["policy"], STRING_POLICY)
        self.assertNotIn("session", result["summary"]["adopted"])
        self.assertTrue(verify_result(json.loads(json.dumps(result))))


if __name__ == "__main__":
    unittest.main()
