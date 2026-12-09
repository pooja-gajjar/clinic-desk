"""Streamlit front desk for the fictional ClinicDesk demo."""

from datetime import datetime
from pathlib import Path

import streamlit as st

from clinicdesk.dialogue import handle_message
from clinicdesk.fake_service import DEMO_PATIENTS, FakeAppointmentService


QUICK_ACTIONS = (
    ("Find a time", "Is Dr. Rao free tomorrow morning?", ":material/search:"),
    ("Next appointment", "What's my next appointment?", ":material/calendar_today:"),
    ("Upcoming visits", "Show my upcoming appointments.", ":material/event_upcoming:"),
)

AGENT_IDENTITY = """
<header class="agent-identity">
  <span class="clinic-mark" aria-hidden="true">+</span>
  <div>
    <h1>ClinicDesk</h1>
    <p>Appointment agent · Demo</p>
  </div>
</header>
"""


def new_conversation() -> None:
    st.session_state.dialogue_state = None
    st.session_state.turns = []


def submit(message: str, display_message: str | None = None) -> None:
    message = message.strip()
    if not message:
        return

    session = st.session_state
    result = handle_message(
        message,
        session.patient_id,
        session.dialogue_state,
        session.appointments,
        use_llm=False,
        today=session.appointments.now.date(),
    )
    session.dialogue_state = result["state"]
    session.turns.append((display_message or message, result["reply"], result["details"]))


def submit_composer() -> None:
    message = st.session_state.get("composer")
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
                "Demo patient", DEMO_PATIENTS, key="patient_id", on_change=new_conversation
            )
            st.button("New conversation", icon=":material/add_comment:",
                      on_click=new_conversation, width="stretch")
            st.caption("Demo bookings last for this browser session.")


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
                          on_click=submit, args=(f"Option {number}", f"{time}, please."))


def show_welcome(interactive: bool) -> None:
    with st.chat_message("assistant", avatar=":material/support_agent:"):
        st.text(
            "Hi, I’m the ClinicDesk assistant. I can help you find a time, "
            "book a visit, or change an appointment. What can I do for you?"
        )
        if interactive:
            with st.container(horizontal=True):
                for label, message, icon in QUICK_ACTIONS:
                    st.button(label, icon=icon, key=f"quick_{label}", on_click=submit, args=(message,))


def show_turn(index: int, turn: tuple, interactive: bool) -> None:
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
    turns = st.session_state.turns
    with st.container(height=480, border=False, autoscroll=True, key="chat_thread"):
        show_welcome(interactive=not turns)
        for index, turn in enumerate(turns):
            show_turn(index, turn, interactive=index == len(turns) - 1)

    st.chat_input(
        "Message ClinicDesk…",
        key="composer",
        max_chars=500,
        on_submit=submit_composer,
    )


def main() -> None:
    st.set_page_config(
        page_title="ClinicDesk",
        page_icon=":material/local_hospital:",
        layout="centered",
    )
    if "appointments" not in st.session_state:
        st.session_state.appointments = FakeAppointmentService()
        new_conversation()

    st.html(Path(__file__).with_name("ui.css"))
    render_header()
    render_conversation()


if __name__ == "__main__":
    main()
