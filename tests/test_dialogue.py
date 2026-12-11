"""Dialogue engine checks (Member 1).

Run from the project root:
    python3 -m unittest discover -s tests -v

All tests run offline: rule-based and mocked model NLU, template replies,
the real SQLite appointment service on a temporary database, and a fixed clock
(Wed 9 Dec 2026, 08:00). Demo slots are 9:00, 11:00, 14:00 and 16:00.
"""
import json
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from clinicdesk.contracts import CANCELLED, CONFIRMED  # noqa: E402
from clinicdesk.database import database_session  # noqa: E402
from clinicdesk.dialogue import (  # noqa: E402
    handle_message, understand_confirmation, understand_with_fallback)
from clinicdesk.rule_nlu import (  # noqa: E402
    classify_confirmation, resolve_date, rule_understand)
from clinicdesk.service import SqliteAppointmentService  # noqa: E402

NOW = datetime(2026, 12, 9, 8, 0)          # a Wednesday
TODAY = NOW.date()
FIND_RAO = "Is Dr. Rao free tomorrow morning?"     # offers 9:00 and 11:00
BOOK_SECOND = "Book the second one."
RAO_THU_9 = "D001-202612100900"
RAO_THU_11 = "2026-12-10T11:00:00"


class ChatTestCase(unittest.TestCase):
    """Base class: one temporary SQLite database per test, plus helpers."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "clinic.sqlite3"
        self.service = SqliteAppointmentService(self.path, clock=lambda: NOW)
        self.states = {}

    def say(self, message, patient="P100", new_chat=False, **kwargs):
        state = None if new_chat else self.states.get(patient)
        out = handle_message(message, patient, state, self.service,
                             use_llm=False, **kwargs)
        self.states[patient] = out["state"]
        return out

    def booking_count(self):
        with database_session(self.path) as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM appointments").fetchone()[0]

    def booking(self, booking_id, patient="P100"):
        return self.service.get_booking(patient, booking_id).booking

    def book_rao_11am(self, patient="P100"):
        """Find -> choose 2nd (11:00) -> yes. Returns the booking ID."""
        self.say(FIND_RAO, patient)
        self.say(BOOK_SECOND, patient)
        out = self.say("yes", patient)
        return out["details"]["booking"]["booking_id"]


# ---------------------------------------------------------------------------
# Rule-based understanding and dates
# ---------------------------------------------------------------------------

class TestRuleUnderstanding(unittest.TestCase):

    def test_five_intents(self):
        cases = {
            FIND_RAO: "FIND_AVAILABILITY",
            "What's my next appointment?": "VIEW_APPOINTMENT",
            "Move that appointment to Friday": "RESCHEDULE_APPOINTMENT",
            "Cancel booking A001.": "CANCEL_APPOINTMENT",
            "Book Dr. Mehta tomorrow": "BOOK_APPOINTMENT",
            "hello": "UNKNOWN",
        }
        for message, intent in cases.items():
            with self.subTest(message=message):
                self.assertEqual(rule_understand(message)["intent"], intent)

    def test_entities_are_extracted(self):
        entities = rule_understand(FIND_RAO)["entities"]
        self.assertEqual(entities["doctor_name"], "Dr. Rao")
        self.assertEqual(entities["date"], "tomorrow")
        self.assertEqual(entities["time_preference"], "morning")
        self.assertEqual(
            rule_understand("cancel a001")["entities"]["booking_id"], "A001")

    def test_slot_choice_uses_context(self):
        ctx = {"workflow_intent": "FIND_AVAILABILITY", "offered_slots": [1, 2]}
        result = rule_understand("the second one", ctx)
        self.assertEqual(result["entities"]["slot_choice"], 2)
        self.assertEqual(result["intent"], "FIND_AVAILABILITY")

    def test_number_word_is_not_a_slot_choice(self):
        entities = rule_understand("I need one appointment")["entities"]
        self.assertIsNone(entities["slot_choice"])

    def test_resolve_date(self):
        cases = {
            "tomorrow": date(2026, 12, 10),
            "Friday": date(2026, 12, 11),
            "next Monday": date(2026, 12, 14),
            "wednesday": date(2026, 12, 16),     # same weekday -> next week
            "12/12": date(2026, 12, 12),
            "5/1": date(2027, 1, 5),             # already passed -> next year
            "nonsense": None,
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(resolve_date(phrase, TODAY), expected)

    def test_llm_failure_falls_back_to_rules(self):
        # Nothing is listening on the Ollama port in tests, or if it
        # is, use_llm=False forces the rules path.
        _, source = understand_with_fallback(FIND_RAO, {}, use_llm=False)
        self.assertEqual(source, "rules")


# ---------------------------------------------------------------------------
# Multi-turn memory
# ---------------------------------------------------------------------------

class TestMemoryAcrossTurns(ChatTestCase):

    def test_missing_date_is_asked_and_doctor_is_remembered(self):
        out = self.say("Is Dr. Rao free?")
        self.assertEqual(out["details"]["act"], "ASK")
        self.assertEqual(out["details"]["field"], "date")

        out = self.say("tomorrow morning")
        self.assertEqual(out["details"]["act"], "OFFER_SLOTS")
        self.assertEqual(out["details"]["doctor_name"], "Dr. Rao")

    def test_only_open_slots_in_time_order(self):
        self.service.create_booking("P200", RAO_THU_9)
        slots = self.say(FIND_RAO)["details"]["slots"]
        starts = [s["start"] for s in slots]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(starts, [RAO_THU_11])

    def test_book_the_second_one_picks_second_offered_slot(self):
        offered = self.say(FIND_RAO)["details"]["slots"]
        out = self.say(BOOK_SECOND)
        self.assertEqual(out["details"]["act"], "CONFIRM")
        self.assertEqual(out["details"]["pending"]["slot"], offered[1])

    def test_typed_time_selects_an_offered_slot_before_calling_ollama(self):
        self.say("I need to book an appointment")
        self.say("Dr. Rao")
        offered = self.say("Tomorrow")["details"]["slots"]
        state = self.states["P100"]

        for message in ("9 AM", "9:00 AM", "9:00 AM, please."):
            with self.subTest(message=message):
                with patch("clinicdesk.dialogue.ollama_chat", side_effect=OSError) as ollama:
                    out = handle_message(message, "P100", state, self.service,
                                         use_llm=True, use_llm_for_confirmation=False)
                self.assertEqual(out["details"]["act"], "CONFIRM")
                self.assertEqual(out["details"]["pending"]["slot"], offered[0])
                ollama.assert_not_called()
                self.assertEqual(self.booking_count(), 0)

        self.states["P100"] = out["state"]
        self.assertEqual(self.say("yes")["details"]["outcome"], "SUCCESS")
        self.assertEqual(self.booking_count(), 1)

    def test_typed_time_after_an_availability_search_starts_booking_confirmation(self):
        offered = self.say(FIND_RAO)["details"]["slots"]
        out = self.say("11 AM")
        self.assertEqual(out["details"]["act"], "CONFIRM")
        self.assertEqual(out["details"]["pending"]["type"], "BOOK")
        self.assertEqual(out["details"]["pending"]["slot"], offered[1])

    def test_time_with_a_new_date_searches_that_date(self):
        self.say(FIND_RAO)
        out = self.say("Friday at 9 AM")
        self.assertEqual(out["details"]["act"], "OFFER_SLOTS")
        self.assertEqual([slot["start"] for slot in out["details"]["slots"]],
                         ["2026-12-11T09:00:00"])
        self.assertEqual(self.booking_count(), 0)

    def test_retry_after_an_unavailable_time_uses_the_new_request(self):
        self.say("Book an appointment with Dr. Rao")
        unavailable = self.say("Tomorrow 3 PM")
        self.assertEqual(unavailable["details"]["act"], "NO_SLOTS")
        self.assertIn("at 3 PM", unavailable["reply"])

        def echo_known_time(message, context):
            result = rule_understand(message, context)
            if result["entities"]["time_preference"] is None:
                result["entities"]["time_preference"] = context["known_entities"]["time_preference"]
            return result

        all_times = ("09:00:00", "11:00:00", "14:00:00", "16:00:00")
        cases = (
            ("What slots are available?", "2026-12-10", all_times, "llm"),
            ("Okay today", "2026-12-09", all_times, "rules"),
            ("Today", "2026-12-09", all_times, "rules"),
            ("Tomorrow 4 PM", "2026-12-10", ("16:00:00",), "llm"),
        )
        for use_llm in (False, True):
            for message, day, times, source in cases:
                with self.subTest(message=message, use_llm=use_llm):
                    with patch("clinicdesk.dialogue.understand_message",
                               side_effect=echo_known_time), patch(
                                   "clinicdesk.response_generator.ollama_chat", side_effect=OSError):
                        out = handle_message(message, "P100", unavailable["state"],
                                             self.service, use_llm=use_llm)
                    self.assertEqual(out["nlu_source"], source if use_llm else "rules")
                    self.assertEqual(out["details"]["act"], "OFFER_SLOTS")
                    self.assertEqual(out["details"]["workflow"], "BOOK_APPOINTMENT")
                    self.assertEqual([slot["start"] for slot in out["details"]["slots"]],
                                     [f"{day}T{time}" for time in times])
        self.assertEqual(self.booking_count(), 0)

    def test_yes_after_no_slots_asks_for_a_day_without_confirming(self):
        self.say("Book Dr. Rao tomorrow at 3 PM")
        with patch("clinicdesk.dialogue.understand_message") as understand:
            out = handle_message("Yes", "P100", self.states["P100"], self.service)
        understand.assert_not_called()
        self.assertEqual(out["details"]["act"], "ASK")
        self.assertEqual(out["details"]["field"], "date")
        self.assertIsNone(out["state"]["pending_action"])
        self.assertEqual(self.booking_count(), 0)

        self.states["P100"] = out["state"]
        offered = self.say("Today")["details"]
        self.assertEqual(offered["act"], "OFFER_SLOTS")
        self.assertEqual(offered["date"], "2026-12-09")

    def test_retry_after_an_unavailable_reschedule_time_keeps_the_booking(self):
        booking_id = self.book_rao_11am()
        self.assertEqual(self.say("Move it to tomorrow at 3 PM")["details"]["act"], "NO_SLOTS")

        offered = self.say("What slots are available?")["details"]
        self.assertEqual(offered["workflow"], "RESCHEDULE_APPOINTMENT")
        self.assertEqual(offered["booking"]["booking_id"], booking_id)
        self.assertNotIn(RAO_THU_11, [slot["start"] for slot in offered["slots"]])
        pending = self.say("The first one")["details"]["pending"]
        self.assertEqual(pending["type"], "RESCHEDULE")
        self.assertEqual(pending["booking"]["booking_id"], booking_id)
        self.assertEqual(self.booking(booking_id).start.isoformat(), RAO_THU_11)

    def test_unknown_doctor_lists_valid_doctors(self):
        out = self.say("Is Dr. Sharma free tomorrow?")
        self.assertEqual(out["details"]["reason"], "unknown")
        self.assertIn("Dr. Rao", out["details"]["options"])

    def test_choice_outside_list_is_rejected(self):
        self.say(FIND_RAO)
        out = self.say("option 9")
        self.assertEqual(out["details"]["act"], "ASK")
        self.assertEqual(out["details"]["reason"], "invalid")

    def test_bare_choice_after_search_means_book(self):
        offered = self.say("Is Dr. Rao free tomorrow?")["details"]["slots"]
        out = self.say("the third one")
        self.assertEqual(out["details"]["act"], "CONFIRM")
        self.assertEqual(out["details"]["pending"]["type"], "BOOK")
        self.assertEqual(out["details"]["pending"]["slot"], offered[2])

    def test_input_state_is_not_modified(self):
        first = handle_message(FIND_RAO, "P100", None, self.service,
                               use_llm=False)
        before = repr(first["state"])
        handle_message(BOOK_SECOND, "P100", first["state"], self.service,
                       use_llm=False)
        self.assertEqual(repr(first["state"]), before)


# ---------------------------------------------------------------------------
# Confirmation before every change
# ---------------------------------------------------------------------------

class TestConfirmation(ChatTestCase):

    def test_nothing_is_written_before_yes(self):
        self.say(FIND_RAO)
        self.say(BOOK_SECOND)
        self.assertEqual(self.booking_count(), 0)

        out = self.say("yes")
        self.assertEqual(out["details"]["outcome"], "SUCCESS")
        self.assertEqual(out["details"]["booking"]["booking_id"], "A001")
        self.assertIn("A001", out["reply"])

    def test_no_keeps_everything_unchanged(self):
        self.say(FIND_RAO)
        self.say(BOOK_SECOND)
        out = self.say("no")
        self.assertEqual(out["details"]["act"], "DECLINED")
        self.assertEqual(self.booking_count(), 0)

    def test_unclear_reply_asks_again_offline(self):
        self.say(FIND_RAO)
        self.say(BOOK_SECOND)
        out = self.say("book it")                    # no LLM available
        self.assertTrue(out["details"].get("reask"))
        self.assertTrue(out["state"]["awaiting_confirmation"])
        self.assertEqual(self.booking_count(), 0)

    def test_change_during_confirmation_starts_new_search(self):
        self.say(FIND_RAO)
        self.say(BOOK_SECOND)
        out = self.say("yes but at 11 AM")
        self.assertEqual(out["details"]["act"], "OFFER_SLOTS")
        self.assertEqual([s["start"] for s in out["details"]["slots"]],
                         ["2026-12-10T11:00:00"])
        self.assertEqual(self.booking_count(), 0)

    def test_cancel_needs_confirmation(self):
        booking_id = self.book_rao_11am()
        out = self.say(f"Cancel booking {booking_id}", new_chat=True)
        self.assertEqual(out["details"]["act"], "CONFIRM")
        self.assertEqual(self.booking(booking_id).status, CONFIRMED)
        self.say("yes")
        self.assertEqual(self.booking(booking_id).status, CANCELLED)


class TestConfirmationClassifier(unittest.TestCase):
    PENDING = {"type": "BOOK", "slot": {"slot_id": "S", "doctor_name": "Dr. Rao",
                                        "start": "2026-12-10T10:00:00"}}

    def classify(self, message, label=None, confidence=0.9, fail=False):
        def fake_llm(msg, pending_text):
            if fail:
                raise OSError("Ollama down")
            return {"label": label, "confidence": confidence}
        return understand_confirmation(message, self.PENDING, llm=fake_llm)

    def test_clear_words_use_rules(self):
        self.assertTrue(classify_confirmation("Yes please"))
        self.assertFalse(classify_confirmation("no thanks"))
        self.assertIsNone(classify_confirmation("yes but at 11"))
        self.assertEqual(self.classify("yes", "DECLINE"), ("CONFIRM", "rules"))

    def test_llm_confirm_needs_high_confidence(self):
        self.assertEqual(self.classify("sounds good", "CONFIRM", 0.95),
                         ("CONFIRM", "llm"))
        self.assertEqual(self.classify("i guess", "CONFIRM", 0.5),
                         ("UNCLEAR", "llm"))

    def test_llm_change_and_decline(self):
        self.assertEqual(self.classify("yes but at 11", "CHANGE")[0], "CHANGE")
        self.assertEqual(self.classify("leave it", "DECLINE")[0], "DECLINE")

    def test_invalid_llm_label_falls_back(self):
        self.assertEqual(self.classify("sounds good", "MAYBE"),
                         ("UNCLEAR", "rules-offline"))

    def test_ollama_down_never_confirms(self):
        self.assertEqual(self.classify("sounds good", fail=True),
                         ("UNCLEAR", "rules-offline"))
        self.assertEqual(self.classify("make it Friday instead", fail=True),
                         ("CHANGE", "rules-offline"))


# ---------------------------------------------------------------------------
# View, reschedule, cancel, and edge cases
# ---------------------------------------------------------------------------

class TestModelBookingIDs(ChatTestCase):

    def model_cancel(self, message, model_booking_id):
        result = {
            "intent": "CANCEL_APPOINTMENT",
            "entities": {"booking_id": model_booking_id},
            "confidence": 0.95,
        }
        with patch("clinicdesk.dialogue.ollama_chat", return_value=json.dumps(result)):
            out = handle_message(message, "P100", None, self.service,
                                 use_llm=True, use_llm_for_confirmation=False)
        self.assertEqual(out["nlu_source"], "llm")
        self.states["P100"] = out["state"]
        return out

    def test_cancellation_without_an_id_resolves_the_only_booking(self):
        booking_id = self.book_rao_11am()
        message = "I want to cancel my appointment"
        out = self.model_cancel(message, message)
        self.assertEqual(out["details"]["act"], "CONFIRM")
        self.assertEqual(out["details"]["pending"]["booking"]["booking_id"], booking_id)
        self.assertEqual(self.booking(booking_id).status, CONFIRMED)

        self.say("yes")
        self.assertEqual(self.booking(booking_id).status, CANCELLED)

    def test_explicit_unknown_id_is_preserved(self):
        booking_id = self.book_rao_11am()
        out = self.model_cancel("Cancel booking b999", booking_id)
        self.assertEqual(out["details"]["outcome"], "NOT_FOUND")
        self.assertIn("B999", out["reply"])
        self.assertEqual(self.booking(booking_id).status, CONFIRMED)

    def test_model_cannot_pick_one_of_multiple_bookings(self):
        booking_id = self.book_rao_11am()
        other = self.service.create_booking("P100", RAO_THU_9).booking
        out = self.model_cancel("Cancel my appointment", booking_id)
        self.assertEqual(out["details"]["act"], "ASK")
        self.assertEqual(out["details"]["field"], "booking_id")
        self.assertEqual(self.booking(booking_id).status, CONFIRMED)
        self.assertEqual(self.booking(other.booking_id).status, CONFIRMED)


class TestAppointmentWorkflows(ChatTestCase):

    def test_new_chat_finds_earlier_booking(self):
        booking_id = self.book_rao_11am()
        out = self.say("What's my next appointment?", new_chat=True)
        self.assertEqual(out["details"]["act"], "SHOW")
        booking = out["details"]["bookings"][0]
        self.assertEqual(booking["booking_id"], booking_id)
        self.assertEqual(booking["doctor_name"], "Dr. Rao")
        self.assertEqual(booking["start"], RAO_THU_11)

    def test_upcoming_list(self):
        self.book_rao_11am()
        out = self.say("Show my upcoming appointments", new_chat=True)
        self.assertEqual(out["details"]["mode"], "list")

    def test_reschedule_same_doctor_keeps_booking_id(self):
        booking_id = self.book_rao_11am()
        out = self.say("Move it to Friday with the same doctor.")
        self.assertEqual(out["details"]["act"], "OFFER_SLOTS")
        self.assertEqual(out["details"]["doctor_name"], "Dr. Rao")
        self.assertEqual(out["details"]["date"], "2026-12-11")

        self.say("the first one")
        out = self.say("yes")
        self.assertEqual(out["details"]["outcome"], "SUCCESS")
        moved = self.booking(booking_id)
        self.assertEqual(moved.booking_id, booking_id)
        self.assertEqual(moved.start, datetime(2026, 12, 11, 9, 0))

    def test_typed_time_selects_an_offered_reschedule_slot(self):
        booking_id = self.book_rao_11am()
        offered = self.say("Move it to Friday")["details"]["slots"]
        out = self.say("9:00 AM")
        self.assertEqual(out["details"]["act"], "CONFIRM")
        pending = out["details"]["pending"]
        self.assertEqual(pending["type"], "RESCHEDULE")
        self.assertEqual(pending["booking"]["booking_id"], booking_id)
        self.assertEqual(pending["slot"], offered[0])
        self.assertEqual(self.booking(booking_id).start.isoformat(), RAO_THU_11)

    def test_other_patient_cannot_see_or_cancel(self):
        booking_id = self.book_rao_11am("P100")
        out = self.say(f"Cancel booking {booking_id}", patient="P200")
        self.assertEqual(out["details"]["outcome"], "NOT_FOUND")
        out = self.say("What's my next appointment?", patient="P200",
                       new_chat=True)
        self.assertEqual(out["details"]["outcome"], "NOT_FOUND")
        self.assertEqual(self.booking(booking_id).status, CONFIRMED)

    def test_unknown_booking_id(self):
        out = self.say("Cancel booking A999")
        self.assertEqual(out["details"]["outcome"], "NOT_FOUND")
        self.assertIn("A999", out["reply"])

    def test_slot_taken_before_confirmation_offers_alternatives(self):
        self.say(FIND_RAO)
        self.say(BOOK_SECOND)
        slot_id = self.states["P100"]["pending_action"]["slot"]["slot_id"]
        self.service.create_booking("P200", slot_id)     # P200 wins the race

        out = self.say("yes")
        self.assertEqual(out["details"]["outcome"], "SLOT_TAKEN")
        alternatives = out["details"]["alternatives"]
        self.assertTrue(alternatives)
        self.assertNotIn(slot_id, [s["slot_id"] for s in alternatives])

    def test_failed_reschedule_keeps_original(self):
        booking_id = self.book_rao_11am()
        self.say("Move it to Friday with the same doctor.")
        self.say("the first one")
        target = self.states["P100"]["pending_action"]["slot"]["slot_id"]
        self.service.create_booking("P200", target)

        out = self.say("yes")
        self.assertEqual(out["details"]["outcome"], "SLOT_TAKEN")
        self.assertEqual(out["details"]["original_booking"]["booking_id"],
                         booking_id)
        original = self.booking(booking_id)
        self.assertEqual(original.start, datetime(2026, 12, 10, 11, 0))
        self.assertIn("unchanged", out["reply"])

    def test_service_failure_is_reported(self):
        self.path.write_bytes(b"not a database" * 100)   # unreadable file
        out = self.say(FIND_RAO)
        self.assertEqual(out["details"]["outcome"], "SERVICE_FAILURE")
        self.assertIn("Nothing was changed", out["reply"])


if __name__ == "__main__":
    unittest.main()
