"""Streamlit front desk for the fictional ClinicDesk demo."""

import logging
import sqlite3
from _thread import LockType
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from textwrap import shorten
from threading import Lock

import streamlit as st

from clinicdesk.database import DEMO_PATIENTS
from clinicdesk.dialogue import handle_message
from clinicdesk.ollama import configured_model
from clinicdesk.service import SqliteAppointmentService


AGENT_NAME = "Mira"
PATIENT_IDS = tuple(patient_id for patient_id, _ in DEMO_PATIENTS)
AGENT_IDENTITY = f"""
<header class="agent-identity">
  <span class="clinic-mark" aria-hidden="true">+</span>
  <div>
    <h1>{AGENT_NAME}</h1>
    <p>ClinicDesk</p>
  </div>
</header>
"""

Turn = tuple[str, str, dict]


@dataclass
class QueuedTurn:
    message: str
    display_message: str
    use_model: bool
    index: int
    result: dict | None = field(default=None, init=False)
    lock: LockType = field(default_factory=Lock, init=False, repr=False)


@dataclass(frozen=True)
class ArchivedChat:
    saved_at: datetime
    turns: tuple[Turn, ...]

    @property
    def label(self) -> str:
        title = shorten(self.turns[0][0], width=40, placeholder="…")
        return f"{self.saved_at:%d %b, %H:%M} · {title}"


def end_chat() -> None:
    session = st.session_state
    if session.chat_ended or session.get("queued_turn") is not None:
        return
    if session.get("turns"):
        session.chat_history[session.chat_owner].append(
            ArchivedChat(datetime.now(), tuple(session.turns))
        )
    session.chat_ended = True
    session.dialogue_state = None


def new_conversation() -> None:
    session = st.session_state
    if session.get("queued_turn") is not None:
        session.patient_id = session.chat_owner
        return
    end_chat()
    session.chat_owner = session.get("patient_id", session.chat_owner)
    session.chat_ended = False
    session.turns = []
    session.chat_number = session.get("chat_number", 0) + 1
    return_to_chat()


def open_history(patient_id: str) -> None:
    session = st.session_state
    index = session.history_picker
    session.history_picker = None
    if (
        patient_id == session.patient_id == session.chat_owner
        and session.get("queued_turn") is None
        and type(index) is int
        and 0 <= index < len(session.chat_history[patient_id])
    ):
        session.history_view = index


def return_to_chat() -> None:
    st.session_state.history_view = None


def submit(message: str, display_message: str | None = None, *, use_model: bool = True) -> None:
    message = message.strip()
    session = st.session_state
    if (
        not message or session.chat_ended or session.history_view is not None
        or session.get("queued_turn") is not None
    ):
        return
    session.queued_turn = QueuedTurn(
        message, display_message or message, use_model, len(session.turns)
    )


def answer_turn(turn: QueuedTurn) -> None:
    session = st.session_state
    # A rerun can supersede the script during a slow reply. Keep its result
    # on the queued turn so completing it never repeats a booking action.
    with turn.lock:
        if session.get("queued_turn") is not turn:
            return
        if turn.result is None:
            try:
                turn.result = handle_message(
                    turn.message,
                    session.chat_owner,
                    session.dialogue_state,
                    session.appointments,
                    use_llm=turn.use_model and configured_model() is not None,
                    today=session.appointments.now.date(),
                    use_llm_for_confirmation=False,
                )
            except Exception as error:
                logging.getLogger(__name__).error("Chat turn failed (%s).", type(error).__name__)
                turn.result = {
                    "state": None,
                    "reply": "I couldn't complete that request. Please tell me what you'd like to do next.",
                    "details": {"act": "ERROR"},
                }
        session.dialogue_state = turn.result["state"]
        turns = session.turns
        if len(turns) == turn.index:
            turns.append((turn.display_message, turn.result["reply"], turn.result["details"]))
        session.queued_turn = None
    st.rerun()


def submit_composer(key: str) -> None:
    message = st.session_state.get(key)
    if message:
        submit(message)


def time_label(start: datetime) -> str:
    return start.strftime("%I:%M %p").lstrip("0")


def render_header(busy: bool) -> None:
    with st.container(
        key="agent_header",
        horizontal=True,
        horizontal_alignment="distribute",
        vertical_alignment="center",
        wrap=False,
    ):
        st.html(AGENT_IDENTITY, width="content")
        with st.popover("Options", icon=":material/more_horiz:", key="chat_options",
                        disabled=busy):
            st.selectbox(
                "Demo patient", PATIENT_IDS, key="patient_id", on_change=new_conversation,
                disabled=busy,
            )
            patient_id = st.session_state.chat_owner
            history = st.session_state.chat_history[patient_id]
            if history:
                st.selectbox(
                    "Chat history",
                    range(len(history) - 1, -1, -1),
                    index=None,
                    format_func=lambda index: f"Chat {index + 1} · {history[index].label}",
                    placeholder="Open a past conversation",
                    key="history_picker",
                    on_change=open_history,
                    args=(patient_id,),
                    disabled=busy,
                )
            else:
                st.markdown("**Chat history**")
                st.caption("No past conversations for this patient.")
            st.caption("Chat history lasts for this browser session.")


def show_actions(details: dict) -> None:
    if details["act"] == "CONFIRM":
        with st.container(horizontal=True):
            st.button("Confirm", type="primary", key="confirm_action",
                      on_click=submit, args=("yes",))
            st.button("Decline", key="decline_action", on_click=submit, args=("no",))
        return

    slots = details.get("slots") or details.get("alternatives")
    if slots:
        with st.container(horizontal=True):
            for number, slot in enumerate(slots, start=1):
                time = time_label(datetime.fromisoformat(slot["start"]))
                st.button(time, key=f"choose_{slot['slot_id']}", icon=":material/schedule:",
                          on_click=submit, args=(f"Option {number}", f"{time}, please."),
                          kwargs={"use_model": False})


def show_welcome() -> None:
    with st.chat_message("assistant", avatar=":material/support_agent:"):
        st.text(f"Hi, I’m {AGENT_NAME}, your ClinicDesk assistant. How can I help with your appointment today?")


def show_user_message(index: int, message: str) -> None:
    with st.container(key=f"user_{index}"):
        with st.chat_message("user"):
            st.text(message)


def show_turn(index: int, turn: Turn, interactive: bool) -> None:
    message, reply, details = turn
    show_user_message(index, message)

    with st.chat_message("assistant", avatar=":material/support_agent:"):
        if details["act"] == "OFFER_SLOTS":
            if interactive:
                st.text(reply.splitlines()[0] + "\nWhich time works for you?")
            else:
                st.text(reply.rsplit("\n", 1)[0])
        else:
            st.text(reply)
        if interactive:
            show_actions(details)


def render_conversation(queued: QueuedTurn | None) -> None:
    session = st.session_state
    reviewing = session.history_view is not None
    active = not reviewing and not session.chat_ended
    busy = queued is not None

    with st.container(key="chat_controls", horizontal=True,
                      horizontal_alignment="right", vertical_alignment="center"):
        if session.chat_ended and not reviewing:
            st.caption("Chat ended", width="content")
        else:
            st.button("End Chat", icon=":material/stop_circle:", key="end_chat",
                      disabled=not active or busy, on_click=end_chat)
        st.button("Start New Chat", icon=":material/add_comment:", key="start_new_chat",
                  type="secondary" if active else "primary", disabled=busy,
                  on_click=new_conversation)

    turns = tuple(session.turns)
    if reviewing:
        archived = session.chat_history[session.chat_owner][session.history_view]
        turns = archived.turns
        with st.container(horizontal=True, horizontal_alignment="distribute",
                          vertical_alignment="center", key="history_header"):
            st.caption(f"Past conversation · {archived.saved_at:%d %b, %H:%M}")
            st.button("Back to chat", icon=":material/arrow_back:", on_click=return_to_chat)

    with st.container(height=480, border=False, autoscroll=True, key="chat_thread"):
        show_welcome()
        for index, turn in enumerate(turns):
            show_turn(index, turn, interactive=active and not busy and index == len(turns) - 1)
        if active and queued is not None and queued.index == len(turns):
            show_user_message(queued.index, queued.display_message)
            with st.chat_message("assistant", avatar=":material/support_agent:"):
                st.html(f'<span class="reply-status" role="status">{AGENT_NAME} is replying…</span>')

    if active:
        composer_key = f"composer_{session.get('chat_number', 0)}"
        st.chat_input(
            f"Message {AGENT_NAME}…",
            key=composer_key,
            max_chars=500,
            disabled=busy,
            on_submit=submit_composer,
            args=(composer_key,),
        )


def main() -> None:
    st.set_page_config(
        page_title=f"{AGENT_NAME} · ClinicDesk",
        page_icon=":material/local_hospital:",
        layout="centered",
    )
    session = st.session_state
    if "chat_history" not in session:
        session.chat_history = {patient: [] for patient in PATIENT_IDS}
        session.chat_owner = session.get("patient_id", PATIENT_IDS[0])
        session.history_view = None
    if "chat_ended" not in session:
        session.chat_ended = False
    if not isinstance(session.get("appointments"), SqliteAppointmentService):
        try:
            session.appointments = SqliteAppointmentService()
        except (sqlite3.Error, OSError):
            st.error("The appointment service is unavailable. Please try again.")
            st.stop()
        new_conversation()

    st.html(Path(__file__).with_name("ui.css"))
    queued = session.get("queued_turn")
    render_header(busy=queued is not None)
    render_conversation(queued)
    if queued is not None:
        answer_turn(queued)


if __name__ == "__main__":
    main()
