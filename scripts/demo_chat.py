"""End-to-end chat against the real SQLite service.

Uses a temporary database and a fixed clock (Wed 9 Dec 2026 08:00), then
re-opens the same file with a new service object to simulate a restart.

Run from the project root:
    python3 scripts/demo_chat.py          (rules + templates, deterministic)
    python3 scripts/demo_chat.py --llm    (uses Ollama if CLINICDESK_LLM_MODEL
                                           is set and the model is running)
"""
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from clinicdesk.dialogue import handle_message  # noqa: E402
from clinicdesk.response_generator import generate_reply  # noqa: E402
from clinicdesk.service import SqliteAppointmentService  # noqa: E402

USE_LLM = "--llm" in sys.argv
NOW = datetime(2026, 12, 9, 8, 0)
DB = Path(tempfile.mkdtemp()) / "clinicdesk.sqlite3"


def clock():
    return NOW


def chat(service, patient, messages):
    print(f"\n######## new chat as {patient} ########")
    state = None
    for message in messages:
        out = handle_message(message, patient, state, service,
                             use_llm=USE_LLM, today=NOW.date(),
                             use_llm_for_confirmation=False)
        state = out["state"]
        print(f"\n{patient}: {message}")
        print("Mira: " + out["reply"].replace("\n", "\n      "))


service = SqliteAppointmentService(DB, clock=clock)
chat(service, "P100", ["Is Dr. Rao free?", "tomorrow morning",
                       "Book the second one.", "yes",
                       "Move it to Friday with the same doctor.",
                       "the first one", "yes"])

print("\n######## app restarted: new service on the same file ########")
service = SqliteAppointmentService(DB, clock=clock)
chat(service, "P100", ["What's my next appointment?"])
chat(service, "P200", ["Cancel booking A001."])
chat(service, "P100", ["Cancel booking A001.", "yes",
                       "Show my upcoming appointments"])
chat(service, "P100", ["Cancel booking A999."])

print("\n######## response generator fallback ########")
act = {"act": "SHOW", "mode": "next", "bookings": [{
    "booking_id": "A001", "doctor_name": "Dr. Rao",
    "start": "2026-12-10T11:00:00"}]}


def good_llm(opening, act_name, timeout):
    return "Here's your upcoming visit."


def lying_llm(opening, act_name, timeout):
    return "Your next appointment is A002 at 9:00 AM."   # invents facts


def slow_llm(opening, act_name, timeout):
    raise TimeoutError("model timed out")


for name, fake in [("good", good_llm), ("lying", lying_llm),
                   ("slow", slow_llm)]:
    reply, source = generate_reply(act, llm=fake)
    print(f"{name:6} -> [{source}] {reply.splitlines()[0]}")
