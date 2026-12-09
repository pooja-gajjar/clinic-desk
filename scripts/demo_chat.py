"""End-to-end chat through handle_message (rules + templates, no Ollama).
Run: python3 scripts/demo_chat.py          (offline, deterministic)
     python3 scripts/demo_chat.py --llm    (uses Ollama if running)
"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from clinicdesk.dialogue import handle_message  # noqa: E402
from clinicdesk.fake_service import FakeAppointmentService  # noqa: E402
from clinicdesk.response_generator import generate_reply  # noqa: E402

USE_LLM = "--llm" in sys.argv
service = FakeAppointmentService(now=datetime(2026, 12, 9, 8, 0))


def chat(patient, messages, state=None):
    print(f"\n######## new chat as {patient} ########")
    for message in messages:
        out = handle_message(message, patient, state, service, use_llm=USE_LLM)
        state = out["state"]
        print(f"\nYou: {message}")
        print(f"Bot [{out['nlu_source']}/{out['reply_source']}]:")
        print("  " + out["reply"].replace("\n", "\n  "))
    return state


chat("P100", ["Is Dr. Rao free?", "tomorrow morning",
              "Book the second one.", "yes",
              "Move it to Friday with the same doctor.", "the first one", "yes"])
chat("P100", ["What's my next appointment?"])           # fresh chat
chat("P200", ["Cancel booking A001."])                  # other patient
chat("P100", ["Cancel booking A001.", "yes", "Show my upcoming appointments"])

print("\n######## response generator fallback ########")
act = {"act": "SHOW", "mode": "next", "bookings": [{
    "booking_id": "A001", "doctor_name": "Dr. Rao",
    "start": "2026-12-10T10:00:00"}]}


def good_llm(opening, act_name, timeout):
    return "Here's your upcoming visit."


def lying_llm(opening, act_name, timeout):
    return "Your next appointment is A002 at 9:00 AM."   # invents facts


def slow_llm(opening, act_name, timeout):
    raise TimeoutError("model timed out")


for name, fake in [("good", good_llm), ("lying", lying_llm), ("slow", slow_llm)]:
    reply, source = generate_reply(act, llm=fake)
    print(f"{name:6} -> [{source}] {reply.splitlines()[0]}")
