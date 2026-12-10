# ClinicDesk Phase I

ClinicDesk is a conversational front desk for a fictional outpatient clinic. The team will build a working application that finds, books, views, reschedules, and cancels appointments. A returning patient should be able to start a new chat and retrieve an earlier booking by choosing the same demo patient.

## Run the Streamlit front desk

From the repository root, use Python 3.11 or later.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run src/app.py
```

Tell ClinicDesk what you need. The agent asks for missing details, offers available times, and asks you to confirm before it changes a booking. Open **Options** to start a new conversation or switch between demo patients P100 and P200.

Open **Options → Chat history** to revisit conversations saved when you started a new chat or switched patients. History shows read-only transcripts for the selected patient. **Back to chat** returns to the active conversation.

Chat history lasts for the browser session. Booking records are stored in SQLite, so the same demo patient can retrieve them after restarting the app with the same database path.

### Enable local Ollama

Start Ollama on the same machine and make the model available with `ollama pull qwen2.5:3b`. Launch the UI with the model selected:

```sh
CLINICDESK_LLM_MODEL=qwen2.5:3b .venv/bin/python -m streamlit run src/app.py
```

Ollama interprets requests and can rephrase the opening of an availability or appointment summary. Follow-up questions and booking outcomes use fixed wording, and the chat requires a clear confirmation before writing. A missing or unresponsive model falls back to rules and templates. Leave `CLINICDESK_LLM_MODEL` unset for the offline demo. To override the per-request timeout, set `CLINICDESK_LLM_TIMEOUT` in seconds.

## Module 2 database setup

Run from the repository root with Python 3.9 or later. The database setup uses the standard library.

```sh
export CLINICDESK_DB_PATH="$PWD/data/clinicdesk.sqlite3"
PYTHONPATH=src python3 -c 'from clinicdesk.database import initialize_database; print(initialize_database())'
PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_database.py' -v
```

The initialization command creates the parent directory and prints the database path. The default path is `data/clinicdesk.sqlite3`. In Prayogshala, set `CLINICDESK_DB_PATH` to a writable location that survives restarts and reuse that value on each launch.

The seed creates demo patients `P100` and `P200`, plus Dr. Rao (`D001`), Dr. Shah (`D002`), and Dr. Mehta (`D003`). It adds future slots at 09:00, 11:00, 14:00, and 16:00 from today through the next six days using the machine's local time. Rerunning setup adds missing slots and preserves existing appointment records. The schema enforces one confirmed appointment per slot and preserves cancelled records.

Streamlit initializes this database at startup. The [terminal chat demo](scripts/demo_chat.py) uses the fake appointment service and its own demo schedule.

## Start here

1. Register the four members, choose the coordinator, and submit the project title, target users, problem statement, architecture, five scenarios, and planned Phase II extension for faculty approval.
2. Create a shared GitHub repository from this scaffold. Fill in the names and registration numbers in [CONTRIBUTIONS.md](CONTRIBUTIONS.md). Each member should use their own branch and commit the work and checks they perform.
3. Check the Python version and Streamlit access in BITS Prayogshala. Use Python, SQLite, Streamlit, and the Python standard library for automated checks. Record the tested versions and installation steps here once the team has verified them.
4. Agree on the interfaces and demo records below before building. Use three fictional doctors, two fictional patients such as P100 and P200, and seven days of appointment slots.
5. Pick a persistent lab location for the SQLite file. Put its location in the runtime setting shown in [.env.example](.env.example). Each developer can work with a separate local database. Use one shared database file across the two launches in the restart demo.

## Architecture and interfaces

The Streamlit chat sends each message to the dialogue engine with the selected demo patient and current conversation state. The dialogue engine calls Python appointment tools that read or write SQLite. The response generator phrases eligible replies from structured results. When a local Ollama model is configured, it can generate the opening wording. Appointment times, identifiers, and action results come directly from the appointment tools. Use a template if the model times out or produces unsuitable wording.

Keep the offered slots, current booking, and pending confirmation in the chat session. Keep appointment records in SQLite so a new chat can look them up. A new conversation clears the chat state and retains the booking data.

Agree on these contracts in the first team meeting:

| Boundary | Agree on |
| --- | --- |
| Chat to dialogue | One message, selected patient, and conversation state in. A reply, verified details, and updated state out. |
| Dialogue to appointment tools | Operations for finding slots, creating a booking, viewing the next or upcoming appointments, rescheduling, and cancelling. Use the selected patient ID for every booking lookup or change. |
| Appointment tools to dialogue | Stable doctor, slot, patient, and booking identifiers. Expected outcomes include success, slot taken, appointment not found, and service failure. |
| Data and initialization | Seed fictional records only. Repeated startup preserves existing bookings. SQLite allows one confirmed booking per slot and preserves the original appointment if a reschedule fails. |

Save the agreed architecture diagram, interfaces, and data model in `docs/`. Agree on sample IDs, dates, how a confirmation is phrased, and what the UI displays for a pending or failed action.

## Individual work for four members

### Member 1 — Dialogue and response generation

1. Implement the dialogue engine in `src/clinicdesk/dialogue.py`. Recognize the five intents and extract the doctor, date, slot choice, or booking ID. Ask a focused question when a detail is missing.
2. Track numbered slot options and the active booking across messages. Handle “Book the second one” and “Move it to Friday with the same doctor.” Ask for separate confirmation before booking, rescheduling, or cancelling.
3. Implement the response generator in `src/clinicdesk/response_generator.py`. Use a local Ollama model for eligible wording, keep the facts from the backend intact, and implement a template fallback.
4. Start with a fake appointment service so you can build before SQLite is ready. Write dialogue and response checks in `tests/`. In the recording, show memory across turns, confirmation before a change, and the model fallback.

### Member 2 — SQLite, availability, and booking

1. Create the database, seed records, and runtime settings in `src/clinicdesk/database.py`, `schema.sql`, and `config.py`. Share the schema and demo IDs with Member 3 early.
2. Implement available slot search and booking creation in `src/clinicdesk/booking.py`. Return only future open slots and enforce one confirmed booking per slot in SQLite. Return the booking ID after the write succeeds.
3. Configure a stable SQLite path in Prayogshala. Verify that restarting the app or rerunning the seed preserves bookings. Use an injectable clock or a fixed test date for repeatable checks.
4. Work directly with a local SQLite file while the dialogue and UI are in progress. Own the storage and booking checks. In the recording, show that booking reserves a slot and that a second patient cannot book the same slot.

### Member 3 — Appointment retrieval and changes

1. Write the shared appointment types and method signatures in `src/clinicdesk/contracts.py` with input from the other members. Implement the service in `src/clinicdesk/service.py` and booking lookup and changes in `src/clinicdesk/appointment_management.py`.
2. Implement lookup by booking ID, the next confirmed appointment, and a list of up to five upcoming confirmed appointments sorted by time. Scope every lookup and change to the selected patient.
3. Implement rescheduling in one transaction that keeps the booking ID. Preserve the original slot if the new slot becomes unavailable. Cancel by updating the booking status so the record remains and its slot becomes available.
4. Start with the agreed schema and your own temporary fixture database. Cover unknown IDs, the other demo patient, and a slot conflict in your checks. In the recording, show a returning-patient lookup, a reschedule, and a cancellation.

### Member 4 — Chat interface, integration, and evaluation

1. Build the Streamlit entry point in `src/app.py`. Add demo patient selection, chat history, a new conversation control, and clear confirmation, success, and failure messages.
2. Build the UI against a fake dialogue function while Member 1 builds the real engine. Wire the read-only availability flow through the whole app first. Then integrate the confirmed writes and appointment lookups.
3. Write the integrated scenario checks in `tests/test_scenarios.py`. Run the five workflows, two negative cases, and the restart demonstration using actual results from Prayogshala.
4. Organize screenshots, transcripts, and the expected versus actual test table in `evidence/`. In the recording, demonstrate app startup, the restart sequence, and graceful handling of a failed operation.

## Five use cases and expected results

| Scenario | Example message | What to verify |
| --- | --- | --- |
| Find availability | “Is Dr. Rao free tomorrow morning?” | Only open slots are shown in time order. If the date is missing, the bot asks for it and remembers the doctor. |
| Book | “Book the second one.” | The bot selects the second option it showed, waits for confirmation, then saves the booking and returns its ID. |
| View | “What’s my next appointment?” | In a fresh chat after restarting, the same patient gets the earlier booking ID and the correct doctor, date, and time. |
| Reschedule | “Move that appointment to Friday with the same doctor.” | The bot retains the booking and doctor, offers Friday slots, and updates the booking after confirmation while keeping its ID. |
| Cancel | “Cancel booking A001.” | The bot confirms which booking will be cancelled, then frees the slot and retains the cancellation record. Use the ID from your demo. |

**Edge cases.** Try an unknown booking ID and a slot that another demo patient takes before confirmation. For the conflict, show an alternative and verify that the original booking still exists if the operation was a reschedule. Record actual outputs and whether each scenario passed.

**Persistence demo.** Book as P100, record the booking ID, close the app, and restart it using the same SQLite file. Select P100 and retrieve the same booking. Then select P200 and verify that P100’s booking stays out of the result. Run “Show my upcoming appointments” as another check within the view scenario.

## Integration and submission

| Date | Team checkpoint |
| --- | --- |
| **7 December** | Confirm scope, lab access, module interfaces, schema, and demo data. |
| **8 December** | Build in parallel. Integrate one read path early, then connect booking and appointment changes. |
| **9 December** | Run the five demo cases, both edge cases, and the restart check. Collect evidence and record the team walkthrough. |
| **10 December** | Reproduce the setup from the README, verify access to the recording, and finalize the report and repository snapshot. |

Before submitting:

- Document the actual installation, run, and test commands in this README. Add the tested dependencies to `requirements.txt`. Record the exact model identifier and settings if you use Ollama.
- Add the technical report PDF under `report/` with the filename `Group_[ID]_A1_PhaseI_Report.pdf`. Include the approved scope, labeled architecture diagrams, design choices, five transcripts, test results, limitations, references, and meaningful AI assistance.
- Keep the GitHub snapshot identifiable with the `assignment-1` tag. Include the repository and Microsoft Stream links in the report.
- Record a **12–20 minute** Stream walkthrough. Each member should explain and run their own component, name one challenge and its resolution, and add their files, commit, and timestamp to [CONTRIBUTIONS.md](CONTRIBUTIONS.md). Put the verified institutional link in `STREAM_LINK.txt`.

**Phase II extension.** Add retrieval over fictional clinic policies for questions about opening hours, check-in, and cancellations. A waitlist or simulated reminders can build on the same appointment service.
