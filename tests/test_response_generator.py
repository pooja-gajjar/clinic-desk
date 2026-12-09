"""Response generator checks (Member 1).

Run from the project root:
    python3 -m unittest discover -s tests -v

Fake model functions stand in for Ollama, so no model is needed.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from clinicdesk.response_generator import (  # noqa: E402
    generate_reply, is_safe_rewording, render_template)

RAO_10AM = "2026-12-10T10:00:00"
BOOKING = {"booking_id": "A001", "patient_id": "P100", "slot_id": "S1",
           "doctor_id": "D1", "doctor_name": "Dr. Rao", "start": RAO_10AM,
           "status": "CONFIRMED"}
SLOTS = [{"slot_id": f"S{i}", "doctor_id": "D1", "doctor_name": "Dr. Rao",
          "start": f"2026-12-10T{h}:00:00"} for i, h in enumerate(["09", "10"], 1)]

ACTS = {
    "ask": {"act": "ASK", "field": "date", "reason": "missing"},
    "offer": {"act": "OFFER_SLOTS", "slots": SLOTS, "doctor_name": "Dr. Rao",
              "date": "2026-12-10", "time_preference": "morning",
              "workflow": "FIND_AVAILABILITY"},
    "no_slots": {"act": "NO_SLOTS", "doctor_name": "Dr. Rao",
                 "date": "2026-12-10", "time_preference": None},
    "confirm_book": {"act": "CONFIRM",
                     "pending": {"type": "BOOK", "slot": SLOTS[1]}},
    "booked": {"act": "RESULT", "action": "BOOK", "outcome": "SUCCESS",
               "message": "", "booking": BOOKING},
    "not_found": {"act": "RESULT", "action": "LOOKUP", "outcome": "NOT_FOUND",
                  "message": "", "booking_id": "A999"},
    "failure": {"act": "RESULT", "action": "SEARCH",
                "outcome": "SERVICE_FAILURE", "message": ""},
    "show": {"act": "SHOW", "mode": "next", "bookings": [BOOKING]},
    "declined": {"act": "DECLINED", "pending": {}},
    "help": {"act": "HELP"},
}


def fake_llm(text):
    """Build a fake model that always answers `text`."""
    return lambda opening, act_name, timeout: text


def timeout_llm(opening, act_name, timeout):
    raise TimeoutError("model timed out")


class TestTemplates(unittest.TestCase):

    def test_every_act_has_a_reply(self):
        for name, act in ACTS.items():
            with self.subTest(act=name):
                reply, source = generate_reply(act, use_llm=False)
                self.assertTrue(reply.strip())
                self.assertEqual(source, "template")

    def test_offer_shows_numbered_slots_in_order(self):
        reply, _ = generate_reply(ACTS["offer"], use_llm=False)
        self.assertIn("1. 9:00 AM", reply)
        self.assertIn("2. 10:00 AM", reply)
        self.assertLess(reply.index("1. 9:00"), reply.index("2. 10:00"))

    def test_booking_reply_contains_backend_facts(self):
        reply, _ = generate_reply(ACTS["booked"], use_llm=False)
        for fact in ("A001", "Dr. Rao", "Thu 10 Dec", "10:00 AM"):
            self.assertIn(fact, reply)

    def test_confirmation_asks_yes_or_no(self):
        reply, _ = generate_reply(ACTS["confirm_book"], use_llm=False)
        self.assertIn("Dr. Rao", reply)
        self.assertIn("10:00 AM", reply)
        self.assertIn("yes", reply.lower())

    def test_failure_says_nothing_changed(self):
        reply, _ = generate_reply(ACTS["failure"], use_llm=False)
        self.assertIn("Nothing was changed", reply)


class TestModelWording(unittest.TestCase):

    def test_good_rewording_is_used(self):
        reply, source = generate_reply(
            ACTS["show"], llm=fake_llm("Here's your upcoming visit:"))
        self.assertEqual(source, "llm")
        self.assertTrue(reply.startswith("Here's your upcoming visit:"))
        self.assertIn("A001", reply)               # body still from template

    def test_invented_fact_falls_back(self):
        reply, source = generate_reply(
            ACTS["show"], llm=fake_llm("Your visit A002 is at 9:00 AM."))
        self.assertEqual(source, "template")
        self.assertNotIn("A002", reply)

    def test_dropped_fact_falls_back(self):
        # Template opening names Dr. Rao; the model drops it.
        _, source = generate_reply(ACTS["offer"],
                                   llm=fake_llm("Here are some slots."))
        self.assertEqual(source, "template")

    def test_timeout_falls_back(self):
        reply, source = generate_reply(ACTS["show"], llm=timeout_llm)
        self.assertEqual(source, "template")
        self.assertIn("A001", reply)

    def test_multiline_or_long_output_rejected(self):
        self.assertFalse(is_safe_rewording("Okay.", "Okay.\nAlso this."))
        self.assertFalse(is_safe_rewording("Okay.", "x" * 300))

    def test_confirmation_is_never_reworded(self):
        reply, source = generate_reply(
            ACTS["confirm_book"], llm=fake_llm("Shall I go ahead?"))
        self.assertEqual(source, "template")
        self.assertEqual(reply, render_template(ACTS["confirm_book"])[0]
                         + "\n" + render_template(ACTS["confirm_book"])[1])


if __name__ == "__main__":
    unittest.main()
