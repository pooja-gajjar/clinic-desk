
import copy
import json
import urllib.error

from clinicdesk.ollama import chat as ollama_chat
from clinicdesk.rule_nlu import (
    classify_confirmation, extract_booking_id, extract_date_reply, has_new_request,
    offered_time_choice, rule_understand)


# Allowed intents for ClinicDesk
ALLOWED_INTENTS = [
    "FIND_AVAILABILITY",
    "BOOK_APPOINTMENT",
    "VIEW_APPOINTMENT",
    "RESCHEDULE_APPOINTMENT",
    "CANCEL_APPOINTMENT",
    "UNKNOWN"
]


# Expected structure of the LLM response
UNDERSTANDING_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": ALLOWED_INTENTS
        },
        "entities": {
            "type": "object",
            "properties": {
                "doctor_name": {"type": ["string", "null"]},
                "date": {"type": ["string", "null"]},
                "time_preference": {"type": ["string", "null"]},
                "booking_id": {"type": ["string", "null"]},
                "slot_choice": {"type": ["integer", "null"]}
            },
            "required": [
                "doctor_name",
                "date",
                "time_preference",
                "booking_id",
                "slot_choice"
            ],
            "additionalProperties": False
        },
        "confidence": {
            "type": "number"
        }
    },
    "required": ["intent", "entities", "confidence"],
    "additionalProperties": False
}


def understand_message(message: str, conversation_context: dict = None) -> dict:
    """
    Uses Ollama to identify the user's intent and extract entities.

    Returns structured information that the dialogue manager
    can validate and process.
    """

    conversation_context = conversation_context or {}

    
    system_prompt = """
    You are the language understanding component of ClinicDesk,
    a fictional clinic appointment assistant.

    Your task is to understand the user's latest message and
    extract the relevant information.

    Supported intents:
    - FIND_AVAILABILITY: ask whether a doctor or time is available.
    - BOOK_APPOINTMENT: ask to arrange a new appointment or clinic visit.
    - VIEW_APPOINTMENT: ask about a booking that already exists.
    - RESCHEDULE_APPOINTMENT: ask to move an existing booking.
    - CANCEL_APPOINTMENT: ask to cancel an existing booking.
    - UNKNOWN: a greeting or an unrelated or unclear message.

    Missing details do not make the intent UNKNOWN. For example,
    "I'd like to arrange a clinic visit" is BOOK_APPOINTMENT with null
    entities. The assistant will ask for the doctor and date.

    Extract these entities:
    - doctor_name
    - date
    - time_preference
    - booking_id
    - slot_choice

    IMPORTANT ENTITY EXTRACTION RULES:

    1. Keep date and time preference separate. Preserve relative date phrases
       such as "tomorrow" instead of calculating a calendar date.

    Examples:
    - "tomorrow morning":
      date = "tomorrow"
      time_preference = "morning"

    - "Friday afternoon":
      date = "Friday"
      time_preference = "afternoon"

    - "tomorrow at 3 PM":
      date = "tomorrow"
      time_preference = "3 PM"

    - "next Monday":
      date = "next Monday"
      time_preference = null

    2. Extract doctor names exactly as mentioned.
    3. Extract a booking ID only if it appears in the latest user message.
       Use null for references such as "my appointment" or "cancel it".
    4. For "the second one", use slot_choice = 2,
       if the context indicates that slots were offered.
    5. Use null for entities not provided or inferable.
    6. Never invent a date, doctor, booking ID or slot choice.

    INTENT RULES:

    1. Identify the primary action requested by the user.
    2. Use UNKNOWN for unrelated or unclear messages.
    3. Interpret short follow-ups using supplied conversation context.
    4. "Yes" or "confirm" is not a new appointment intent.
       Return UNKNOWN; Python handles pending confirmations.
    5. Do not confuse viewing an appointment with booking one.

    Return only the requested structured JSON output.
    """


    user_prompt = {
        "conversation_context": conversation_context,
        "latest_user_message": message
    }

    try:
        model_output = ollama_chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_prompt)},
            ],
            schema=UNDERSTANDING_SCHEMA,
            timeout=20,
        )
        understanding = json.loads(model_output)

        validate_understanding(understanding)

        # Resolve references from dialogue state and patient bookings, not model guesses.
        understanding["entities"]["booking_id"] = extract_booking_id(message)
        return understanding

    except urllib.error.URLError as error:
        raise RuntimeError(
            f"Could not connect to Ollama: {error}"
        ) from error

    except (KeyError, json.JSONDecodeError) as error:
        raise RuntimeError(
            "Ollama returned an invalid response."
        ) from error


def validate_understanding(result: dict) -> None:
    """
    Performs basic validation of the LLM output.
    """

    if not isinstance(result, dict):
        raise ValueError("LLM output must be a dictionary.")

    if result.get("intent") not in ALLOWED_INTENTS:
        raise ValueError("LLM returned an unsupported intent.")

    entities = result.get("entities")

    if not isinstance(entities, dict):
        raise ValueError("LLM entities must be a dictionary.")

    for field in ("doctor_name", "date", "time_preference", "booking_id"):
        if entities.get(field) is not None and not isinstance(entities[field], str):
            raise ValueError(f"LLM entity {field} must be text or null.")
    slot_choice = entities.get("slot_choice")
    if slot_choice is not None and type(slot_choice) is not int:
        raise ValueError("LLM entity slot_choice must be an integer or null.")

    confidence = result.get("confidence")

    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not 0 <= confidence <= 1
    ):
        raise ValueError("Invalid confidence value.")


def understand_with_fallback(
    message: str,
    conversation_context: dict = None,
    use_llm: bool = True
) -> tuple[dict, str]:
    """
    Resolves exact replies to a slot offer before trying Ollama.
    Uses rules if Ollama fails or misses a known intent.

    Returns (understanding, source) where source is "llm" or "rules",
    so the UI/evidence can show which path was used.
    """

    if (choice := offered_time_choice(message, conversation_context)) is not None:
        return rule_understand(message, conversation_context, slot_choice=choice), "rules"

    if use_llm:
        try:
            understanding = understand_message(message, conversation_context)
            if understanding["intent"] != "UNKNOWN":
                return understanding, "llm"
            fallback = rule_understand(message, conversation_context)
            if fallback["intent"] != "UNKNOWN":
                return fallback, "rules"
            return understanding, "llm"
        except (RuntimeError, ValueError, OSError):
            # OSError also covers socket timeouts.
            pass

    return rule_understand(message, conversation_context), "rules"


# ---------------------------------------------------------------------------
# Confirmation understanding (rules first, LLM for unclear replies)
# ---------------------------------------------------------------------------

CONFIRMATION_LABELS = ["CONFIRM", "DECLINE", "CHANGE", "UNCLEAR"]

# A write only happens on an LLM "CONFIRM" at or above this confidence.
CONFIRM_THRESHOLD = 0.8

PENDING_TO_INTENT = {
    "BOOK": "BOOK_APPOINTMENT",
    "RESCHEDULE": "RESCHEDULE_APPOINTMENT",
    "CANCEL": "CANCEL_APPOINTMENT",
}

CONFIRMATION_SCHEMA = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": CONFIRMATION_LABELS},
        "confidence": {"type": "number"}
    },
    "required": ["label", "confidence"],
    "additionalProperties": False
}

CONFIRMATION_PROMPT = """
You classify a patient's reply to a yes/no confirmation question
from ClinicDesk, a clinic appointment assistant.

Labels:
- CONFIRM: clearly agrees to the exact action, with no changes.
  e.g. "sounds good", "book it", "perfect, go for it", "that works".
- DECLINE: clearly refuses and asks for nothing else.
  e.g. "actually no", "leave it", "don't do that".
- CHANGE: asks for something different, even if it also says yes or no.
  e.g. "yes but at 11", "make it Friday instead", "no, the third one",
  "what about Dr. Mehta?".
- UNCLEAR: anything else, or if you are not sure.

When in doubt, choose UNCLEAR. Never choose CONFIRM if the reply
mentions a different time, date, doctor, option or booking.
Return only the requested JSON.
"""


def describe_pending(pending: dict) -> str:
    """Plain-text summary of the pending action for the LLM."""
    kind = pending["type"]
    slot = pending.get("slot") or {}
    booking = pending.get("booking") or {}
    if kind == "BOOK":
        return f"Book {slot.get('doctor_name')} at {slot.get('start')}."
    if kind == "RESCHEDULE":
        return (f"Move booking {booking.get('booking_id')} from "
                f"{booking.get('start')} to {slot.get('start')}.")
    return f"Cancel booking {booking.get('booking_id')} at {booking.get('start')}."


def _call_confirmation_llm(message: str, pending_text: str,
                           timeout: float = 20) -> dict:
    content = ollama_chat(
        [
            {"role": "system", "content": CONFIRMATION_PROMPT},
            {"role": "user", "content": json.dumps({
                "question_asked": f"Please confirm: {pending_text}",
                "patient_reply": message
            })}
        ],
        schema=CONFIRMATION_SCHEMA,
        timeout=timeout,
    )
    return json.loads(content)


def understand_confirmation(
    message: str,
    pending: dict,
    use_llm: bool = True,
    llm=None
) -> tuple[str, str]:
    """
    Classify a reply to a pending confirmation.

    Returns (label, source):
      label  CONFIRM | DECLINE | CHANGE | UNCLEAR
      source "rules" | "llm" | "rules-offline"

    Safety rules:
      1. Clear yes/no words are handled by rules (instant, exact).
      2. The LLM may only CONFIRM with confidence >= CONFIRM_THRESHOLD;
         a less confident CONFIRM becomes UNCLEAR (bot asks again).
      3. Without the LLM, an unclear reply is never treated as yes:
         it is CHANGE if it contains a new request, else UNCLEAR.

    `llm(message, pending_text) -> {"label", "confidence"}` can be
    injected by tests.
    """
    answer = classify_confirmation(message)
    if answer is not None:
        return ("CONFIRM" if answer else "DECLINE"), "rules"

    if use_llm:
        call = llm or _call_confirmation_llm
        try:
            result = call(message, describe_pending(pending))
            label = result.get("label")
            confidence = result.get("confidence")
            if label in CONFIRMATION_LABELS and \
                    isinstance(confidence, (int, float)):
                if label == "CONFIRM" and confidence < CONFIRM_THRESHOLD:
                    label = "UNCLEAR"
                return label, "llm"
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            pass   # Ollama off / slow / bad output -> offline rules

    pending_intent = PENDING_TO_INTENT.get(pending.get("type"))
    if has_new_request(message, pending_intent):
        return "CHANGE", "rules-offline"
    return "UNCLEAR", "rules-offline"
    

def create_initial_state() -> dict:
    return {
        "workflow_intent": None,
        "current_intent": None,
        "entities": {
            "doctor_name": None,
            "date": None,
            "time_preference": None,
            "booking_id": None,
            "slot_choice": None
        },
        "offered_slots": [],
        "active_booking_id": None,
        "pending_action": None,
        "awaiting_confirmation": False,
        "last_question": None
    }



def update_conversation_state(
    state: dict,
    understanding: dict
) -> dict:
    """
    Updates the conversation while preserving the user's
    overall goal across intermediate operations.
    """

    intent = understanding["intent"]
    new_entities = understanding["entities"]

    workflow_intent = state["workflow_intent"]

    # Finding availability can be an intermediate step
    # in a booking or rescheduling workflow.
    is_intermediate_availability = (
        intent == "FIND_AVAILABILITY"
        and workflow_intent in [
            "BOOK_APPOINTMENT",
            "RESCHEDULE_APPOINTMENT"
        ]
    )

    # "Is Dr. Rao free tomorrow?" -> "Book the second one":
    # the search turns into a booking; keep the offered slots.
    is_search_to_booking = (
        workflow_intent == "FIND_AVAILABILITY"
        and intent == "BOOK_APPOINTMENT"
    )

    # While rescheduling, "the first one" may be labelled BOOK by the
    # LLM; it is really a slot choice within the reschedule.
    is_choice_in_reschedule = (
        workflow_intent == "RESCHEDULE_APPOINTMENT"
        and intent == "BOOK_APPOINTMENT"
        and new_entities.get("slot_choice") is not None
        and bool(state["offered_slots"])
    )

    if intent != "UNKNOWN":
        if workflow_intent is None or is_search_to_booking:
            state["workflow_intent"] = intent

        elif is_choice_in_reschedule:
            intent = workflow_intent

        elif not is_intermediate_availability and intent != workflow_intent:
            # A genuinely different request starts a new workflow.
            # active_booking_id is kept so "move it" / "cancel it"
            # still refers to the booking just made or viewed.
            state["workflow_intent"] = intent
            state["entities"] = create_initial_state()["entities"]
            state["offered_slots"] = []
            state["pending_action"] = None
            state["awaiting_confirmation"] = False
            state["last_question"] = None

        # Record the latest detected operation separately.
        state["current_intent"] = intent

    # Merge new information without deleting existing information.
    for key, value in new_entities.items():
        if value is not None:
            state["entities"][key] = value

    return state



def build_conversation_context(state: dict) -> dict:
    """
    Builds a compact context for the LLM.

    Only relevant information is sent to the understanding layer.
    """

    return {
        "workflow_intent": state["workflow_intent"],
        "current_intent": state["current_intent"],
        "known_entities": state["entities"],
        "offered_slots": state["offered_slots"],
        "active_booking_id": state["active_booking_id"],
        "last_question": state["last_question"],
        "awaiting_confirmation": state["awaiting_confirmation"]
    }


# ---------------------------------------------------------------------------
# Public entry point (contract with the Streamlit UI)
# ---------------------------------------------------------------------------

def handle_message(
    message: str,
    patient_id: str,
    state: dict,
    service,
    use_llm: bool = True,
    today=None,
    confirm_llm=None,
    *,
    use_llm_for_confirmation: bool = True,
) -> dict:
    """
    One chat turn.

    In:  the user's message, the selected demo patient, the current
         conversation state (or None for a new chat), and the service.
    Out: {
           "reply":   text to show,
           "details": the structured act (verified facts for the UI),
           "state":   the updated conversation state,
           "nlu_source":   "llm" | "rules" | "rules-offline",
           "reply_source": "llm" | "template"
         }

    `confirm_llm` lets tests inject a fake confirmation classifier.
    `use_llm_for_confirmation=False` keeps confirmations on the rules path.

    The input state is never modified; a copy is returned.
    """
    # Local imports avoid a circular import with dialogue_manager.
    from clinicdesk.dialogue_manager import (
        ALTERNATE_DATE, clear_pending, confirm_pending, next_step)
    from clinicdesk.response_generator import generate_reply

    state = copy.deepcopy(state) if state else create_initial_state()
    act = None
    nlu_source = None

    # 1. A pending action is answered before any other NLU.
    if state["awaiting_confirmation"] and state["pending_action"]:
        label, nlu_source = understand_confirmation(
            message,
            state["pending_action"],
            use_llm and use_llm_for_confirmation,
            llm=confirm_llm,
        )

        if label in ("CONFIRM", "DECLINE"):
            act = confirm_pending(state, label == "CONFIRM",
                                  patient_id, service)
        elif label == "UNCLEAR":
            # Ask again; nothing is written or dropped.
            act = {"act": "CONFIRM", "pending": state["pending_action"],
                   "reask": True}
        else:
            # CHANGE: drop the pending action and treat the message
            # as a new request in the same workflow.
            clear_pending(state)

    if act is None:
        question = state["last_question"]
        if question == ALTERNATE_DATE and classify_confirmation(message) is True:
            # The user agreed to try another day. Ask which one.
            state["entities"]["date"] = None
            nlu_source = "rules"
        elif question in ("date", ALTERNATE_DATE) and (day := extract_date_reply(message)):
            state["entities"]["date"] = day
            nlu_source = "rules"
        else:
            # 2. Understand, 3. update state, 4. decide.
            understanding, nlu_source = understand_with_fallback(
                message, build_conversation_context(state), use_llm)
            update_conversation_state(state, understanding)
        act = next_step(state, patient_id, service, today, message)

    # 5. Phrase the reply.
    reply, reply_source = generate_reply(act, use_llm=use_llm)

    return {
        "reply": reply,
        "details": act,
        "state": state,
        "nlu_source": nlu_source,
        "reply_source": reply_source,
    }

