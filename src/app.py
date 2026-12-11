"""Streamlit front desk for the fictional ClinicDesk demo."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from textwrap import shorten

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
    if session.chat_ended:
        return
    if session.get("turns"):
        session.chat_history[session.chat_owner].append(
            ArchivedChat(datetime.now(), tuple(session.turns))
        )
    session.chat_ended = True
    session.dialogue_state = None


def new_conversation() -> None:
    session = st.session_state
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
        and type(index) is int
        and 0 <= index < len(session.chat_history[patient_id])
    ):
        session.history_view = index


def return_to_chat() -> None:
    st.session_state.history_view = None


def submit(message: str, display_message: str | None = None, *, use_model: bool = True) -> None:
    message = message.strip()
    session = st.session_state
    if not message or session.chat_ended or session.history_view is not None:
        return

    result = handle_message(
        message,
        session.chat_owner,
        session.dialogue_state,
        session.appointments,
        use_llm=use_model and configured_model() is not None,
        today=session.appointments.now.date(),
        use_llm_for_confirmation=False,
    )
    session.dialogue_state = result["state"]
    session.turns.append((display_message or message, result["reply"], result["details"]))


def submit_composer(key: str) -> None:
    message = st.session_state.get(key)
    if message:
        submit(message)


def time_label(start: datetime) -> str:
    return start.strftime("%I:%M %p").lstrip("0")


def render_header() -> None:
    with st.container(
        key="agent_header",
        horizontal=True,
        horizontal_alignment="distribute",
        vertical_alignment="center",
        wrap=False,
    ):
        st.html(AGENT_IDENTITY, width="content")
        with st.popover("Options", icon=":material/more_horiz:", key="chat_options"):
            st.selectbox(
                "Demo patient", PATIENT_IDS, key="patient_id", on_change=new_conversation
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


def show_turn(index: int, turn: Turn, interactive: bool) -> None:
    message, reply, details = turn
    with st.container(key=f"user_{index}"):
        with st.chat_message("user"):
            st.text(message)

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


def render_conversation() -> None:
    session = st.session_state
    reviewing = session.history_view is not None
    active = not reviewing and not session.chat_ended

    with st.container(key="chat_controls", horizontal=True,
                      horizontal_alignment="right", vertical_alignment="center"):
        st.button("End Chat", icon=":material/stop_circle:", key="end_chat",
                  disabled=not active, on_click=end_chat)
        st.button("Start New Chat", icon=":material/add_comment:", key="start_new_chat",
                  type="secondary" if active else "primary", on_click=new_conversation)

    turns = session.turns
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
            show_turn(index, turn, interactive=active and index == len(turns) - 1)

    if active:
        composer_key = f"composer_{session.get('chat_number', 0)}"
        st.chat_input(
            f"Message {AGENT_NAME}…",
            key=composer_key,
            max_chars=500,
            on_submit=submit_composer,
            args=(composer_key,),
        )
    elif not reviewing:
        st.caption("Chat ended.")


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
    render_header()
    render_conversation()


if __name__ == "__main__":
    main()
