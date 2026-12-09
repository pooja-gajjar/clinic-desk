"""Streamlit front desk for the fictional ClinicDesk demo."""

from datetime import datetime
from pathlib import Path

import streamlit as st

from clinicdesk.dialogue import handle_message
from clinicdesk.fake_service import DEMO_PATIENTS, FakeAppointmentService, Outcome


QUICK_ACTIONS = (
    ("Find a time", "Is Dr. Rao free tomorrow morning?", ":material/search:"),
    ("Next visit", "What's my next appointment?", ":material/calendar_today:"),
    ("Upcoming", "Show my upcoming appointments.", ":material/event_upcoming:"),
)

BANNER = """
<header class="clinic-brand">
  <div class="clinic-brand-name">
    <span class="clinic-mark" aria-hidden="true">+</span>
    <span>ClinicDesk</span>
  </div>
  <span class="clinic-demo">Demo clinic</span>
</header>
<section class="clinic-hero" aria-labelledby="front-desk-heading">
  <h1 id="front-desk-heading">Clinic front desk</h1>
  <p>Find a time, book a visit, or manage an existing appointment.</p>
</section>
"""


def new_conversation() -> None:
    st.session_state.dialogue_state = None
    st.session_state.turns = []


def submit(message: str) -> None:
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
    session.turns.append((message, result["reply"], result["details"]))


def submit_composer() -> None:
    message = st.session_state.get("composer")
    if message:
        submit(message)


def time_label(start: datetime) -> str:
    return start.strftime("%I:%M %p").lstrip("0")


def show_assistant_reply(reply: str, details: dict) -> None:
    with st.chat_message("assistant", avatar=":material/support_agent:"):
        paragraphs = "\n\n".join(reply.splitlines())
        if details.get("act") == "CONFIRM":
            st.warning(paragraphs, icon=":material/pending_actions:")
        elif details.get("act") == "RESULT":
            if details.get("outcome") == "SUCCESS":
                st.success(paragraphs, icon=":material/check_circle:")
            elif details.get("outcome") == "SERVICE_FAILURE":
                st.error(paragraphs, icon=":material/error:")
            else:
                st.info(paragraphs, icon=":material/info:")
        else:
            st.text(reply)


def show_chat_actions(details: dict) -> None:
    act = details.get("act")
    with st.container(key="chat_actions", horizontal=True, vertical_alignment="center"):
        if act == "CONFIRM":
            st.button("Confirm", type="primary", icon=":material/check:",
                      key="confirm_action", on_click=submit, args=("yes",))
            st.button("Decline", key="decline_action", on_click=submit, args=("no",))
        elif act == "OFFER_SLOTS":
            for number, slot in enumerate(details["slots"], start=1):
                time = time_label(datetime.fromisoformat(slot["start"]))
                st.button(time, key=f"choose_{slot['slot_id']}", icon=":material/schedule:",
                          on_click=submit, args=(f"Option {number}",))
        else:
            for label, message, icon in QUICK_ACTIONS:
                st.button(label, icon=icon, key=f"quick_{label}",
                          on_click=submit, args=(message,))


def show_turn(message: str, reply: str, details: dict) -> None:
    with st.chat_message("user", avatar=":material/person:"):
        st.text(message)
    show_assistant_reply(reply, details)


def render_conversation() -> None:
    turns = st.session_state.turns
    with st.container(border=True, key="conversation"):
        st.header("Conversation")
        if len(turns) > 1:
            with st.expander("Earlier messages"):
                with st.container(height=220, border=False, autoscroll=True):
                    for turn in turns[:-1]:
                        show_turn(*turn)
        with st.container(key="transcript"):
            if turns:
                show_turn(*turns[-1])
            else:
                show_assistant_reply(
                    "Hello! I can help you find, book, reschedule, or cancel a clinic visit.", {}
                )

        show_chat_actions(turns[-1][2] if turns else {})
        st.chat_input(
            "Type a message about your appointment",
            key="composer",
            max_chars=500,
            on_submit=submit_composer,
        )


def render_patient_controls() -> None:
    with st.container(
        border=True,
        key="patient_panel",
        horizontal=True,
        vertical_alignment="center",
    ):
        st.markdown("**Demo patient**", width="content")
        st.selectbox(
            "Select a demo patient",
            DEMO_PATIENTS,
            key="patient_id",
            label_visibility="collapsed",
            on_change=new_conversation,
            width=106,
        )
        st.button("New conversation", icon=":material/add_comment:", on_click=new_conversation)


def render_appointments() -> None:
    session = st.session_state
    result = session.appointments.upcoming_appointments(session.patient_id)
    with st.container(border=True, key="appointments"):
        st.header("Upcoming visits")
        if result.outcome == Outcome.NOT_FOUND or (result.ok and not result.bookings):
            with st.container(key="empty_visits"):
                st.markdown("**No upcoming visits**")
                st.caption("Your confirmed appointments will appear here.")
        elif not result.ok:
            st.info("Upcoming visits are currently unavailable.")
        else:
            for booking in result.bookings:
                with st.container(border=True, key=f"visit_{booking.booking_id}"):
                    st.markdown(f"**{booking.doctor_name}**")
                    st.text(f"{booking.start:%a, %d %b} · {time_label(booking.start)}")
                    st.caption(f"Booking {booking.booking_id}")

        st.caption("Sample bookings last for this browser session.")


def main() -> None:
    st.set_page_config(
        page_title="ClinicDesk",
        page_icon=":material/local_hospital:",
        layout="wide",
    )
    if "appointments" not in st.session_state:
        st.session_state.appointments = FakeAppointmentService()
        new_conversation()

    st.html(Path(__file__).with_name("ui.css"))
    st.html(BANNER)
    render_patient_controls()
    chat, patient = st.columns([2, 1], gap="medium")
    with chat:
        render_conversation()
    with patient:
        render_appointments()


if __name__ == "__main__":
    main()
