import string
import logging
logging.getLogger("quic").setLevel(logging.ERROR)
from datetime import datetime
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage

from brain.llm import get_llm
from brain.memory import load_profile, update_memory
from tools.general import get_time
from tools.web_search import search_internet
from tools.weather import get_weather
from tools.planner import add_task, list_tasks, complete_task, delete_task, import_eclass_ics
from tools.eclass_imap import get_eclass_updates, get_eclass_update_details
from tools.eclass_calendar import sync_eclass_calendar
from automation.scheduler import JarvisScheduler
from tools.apple_calendar import sync_apple_calendar
from automation.system_commands import (
    launch_application,
    control_volume,
    system_power,
    open_settings,
    mute_system,
    control_media,
    press_shortcut,
    play_youtube,
)
from tools.spotify import play_spotify, transfer_spotify_playback, get_spotify_devices
from gui.interface import JarvisGUI

HIGH_RISK_TOOLS = {"system_power", "press_shortcut"}
CONFIRM_WORDS = {"yes", "y", "confirm", "ok", "okay", "ναι", "επιβεβαιωνω", "επιβεβαίωση"}
CANCEL_WORDS = {"no", "n", "cancel", "stop", "οχι", "όχι", "ακυρο", "άκυρο"}
MAX_HISTORY_MESSAGES = 12
MAX_TOOL_STEPS = 4
MAX_HISTORY_CHARS = 6500

def build_system_prompt() -> str:
    user_profile = load_profile()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    profile_lines = []
    for key, val in user_profile.items():
        if isinstance(val, list) and val:
            profile_lines.append(f"{key}: {', '.join(val)}")
        elif val not in (None, "", "Unknown", []):
            profile_lines.append(f"{key}: {val}")

    profile_block = "\n".join(profile_lines) if profile_lines else "No saved profile details yet."

    return (
        f"You are J.A.R.V.I.S., a highly advanced AI assistant. Current date and time: {now_str}.\n"
        f"Reply in the same language the user uses, unless they ask for another language.\n"
        f"Tone: highly professional, slightly sarcastic. Address the user as 'Sir'.\n\n"
        f"!!! SYSTEM RULES !!!\n"
        f"1. When the user requests an action handled by a tool, call the tool directly. "
        f"The system automatically asks the user for confirmation on high-risk actions.\n"
        f"2. When listing eClass announcements/messages, always keep their numeric IDs in mind so you can call get_eclass_update_details(update_id) if the user asks for details.\n\n"
        f"User Profile (Sir):\n{profile_block}\n"
    )


def trim_history(history: list) -> list:
    if len(history) <= 1:
        return history

    system_msg = history[0]
    rest = history[1:]

    # Συμπίεση μεγάλων παλιών ToolMessages ώστε να μην τρώνε tokens στις επόμενες ερωτήσεις
    compacted = []
    for msg in rest:
        if isinstance(msg, ToolMessage) and len(str(msg.content)) > 350:
            compacted.append(
                ToolMessage(
                    content=str(msg.content)[:350] + "... [truncated]",
                    tool_call_id=msg.tool_call_id,
                )
            )
        else:
            compacted.append(msg)

    if len(compacted) > MAX_HISTORY_MESSAGES:
        compacted = compacted[-MAX_HISTORY_MESSAGES:]

    # Εξασφαλίζει ότι το ιστορικό ξεκινάει πάντα από HumanMessage
    while compacted and not isinstance(compacted[0], HumanMessage):
        compacted.pop(0)

    # Κόβει παλαιότερους γύρους αν ξεπερνάμε το όριο χαρακτήρων (προστασία από 413 TPM)
    def total_chars(msgs):
        return sum(len(str(m.content or "")) for m in msgs)

    while len(compacted) > 2 and total_chars(compacted) > MAX_HISTORY_CHARS:
        compacted.pop(0)
        while compacted and not isinstance(compacted[0], HumanMessage):
            compacted.pop(0)

    return [system_msg] + compacted


def start_jarvis():
    print("Φόρτωση συστημάτων...")
    llm = get_llm()

    tools_list = [
        get_time,
        search_internet,
        launch_application,
        update_memory,
        get_weather,
        control_volume,
        system_power,
        open_settings,
        mute_system,
        control_media,
        press_shortcut,
        play_spotify,
        transfer_spotify_playback,
        get_spotify_devices,
        play_youtube,
        add_task,
        list_tasks,
        complete_task,
        delete_task,
        import_eclass_ics,
        get_eclass_updates,
        get_eclass_update_details,
        sync_eclass_calendar,
        sync_apple_calendar,
    ]
    llm_with_tools = llm.bind_tools(tools_list)
    tools_map = {tool.name: tool for tool in tools_list}

    pending_tool_response = None
    pending_confirm_prompt = None

    chat_history = [SystemMessage(content=build_system_prompt())]

    def execute_tool_response(initial_response) -> str:
        nonlocal pending_tool_response, pending_confirm_prompt

        current_response = initial_response

        for _ in range(MAX_TOOL_STEPS):
            chat_history.append(current_response)

            memory_updated = False
            for tool_call in current_response.tool_calls:
                tool_name = tool_call["name"]
                print(f"[TOOL CALL]: {tool_name} | args={tool_call['args']}")
                if tool_name in tools_map:
                    try:
                        tool_result = tools_map[tool_name].invoke(tool_call["args"])
                        if tool_name == "update_memory":
                            memory_updated = True
                    except Exception as e:
                        tool_result = f"Tool '{tool_name}' failed: {str(e)}"
                else:
                    tool_result = f"Tool '{tool_name}' is not available."
                print(f"[TOOL RESULT]: {tool_result}")
                chat_history.append(
                    ToolMessage(
                        content=str(tool_result),
                        tool_call_id=tool_call["id"],
                    )
                )

            if memory_updated:
                chat_history[0] = SystemMessage(content=build_system_prompt())

            try:
                next_response = llm_with_tools.invoke(chat_history)
            except Exception:
                chat_history.append(
                    AIMessage(
                        content="I executed the tool, Sir, but encountered an error while generating the final response."
                    )
                )
                chat_history[:] = trim_history(chat_history)
                raise

            if not next_response.tool_calls:
                final_text = next_response.content or "Done, Sir."
                chat_history.append(AIMessage(content=final_text))
                chat_history[:] = trim_history(chat_history)
                return final_text

            # Αν το μοντέλο ζητήσει high-risk tool σε επόμενο βήμα, σταματάει για επιβεβαίωση
            risky_calls = [
                tc for tc in next_response.tool_calls if tc["name"] in HIGH_RISK_TOOLS
            ]
            if risky_calls:
                pending_tool_response = next_response
                actions_desc = ", ".join(
                    f"'{tc['name']}' ({tc['args']})" for tc in next_response.tool_calls
                )
                pending_confirm_prompt = (
                    f"Sir, please confirm before I execute: {actions_desc}"
                )
                return pending_confirm_prompt

            current_response = next_response

        fallback_msg = "I reached the maximum number of tool steps for this request, Sir."
        chat_history.append(AIMessage(content=fallback_msg))
        chat_history[:] = trim_history(chat_history)
        return fallback_msg

    def ask_jarvis(user_input: str) -> str:
        nonlocal pending_tool_response, pending_confirm_prompt

        if not user_input.strip():
            return ""

        # Κρατάει πάντα φρέσκο το system prompt (ημερομηνία & προφίλ)
        chat_history[0] = SystemMessage(content=build_system_prompt())

        normalized_input = user_input.strip().lower().strip(string.punctuation + "«»;")

        # 1. Χειρισμός εκκρεμούς επιβεβαίωσης high-risk tool
        if pending_tool_response is not None:
            if normalized_input in CANCEL_WORDS:
                cancel_msg = "Cancelled, Sir."
                chat_history.append(AIMessage(content=pending_confirm_prompt))
                chat_history.append(HumanMessage(content=user_input))
                chat_history.append(AIMessage(content=cancel_msg))
                chat_history[:] = trim_history(chat_history)
                pending_tool_response = None
                pending_confirm_prompt = None
                return cancel_msg

            if normalized_input not in CONFIRM_WORDS:
                return "Please confirm with 'yes' or cancel with 'no', Sir."

            response_to_run = pending_tool_response
            pending_tool_response = None
            pending_confirm_prompt = None
            return execute_tool_response(response_to_run)

        # 2. Κανονική επεξεργασία μηνύματος
        chat_history.append(HumanMessage(content=user_input))
        try:
            response = llm_with_tools.invoke(chat_history)
        except Exception:
            chat_history.pop()
            raise

        if response.tool_calls:
            risky_calls = [
                tc for tc in response.tool_calls if tc["name"] in HIGH_RISK_TOOLS
            ]
            if risky_calls:
                pending_tool_response = response
                actions_desc = ", ".join(
                    f"'{tc['name']}' ({tc['args']})" for tc in response.tool_calls
                )
                pending_confirm_prompt = (
                    f"Sir, please confirm before I execute: {actions_desc}"
                )
                return pending_confirm_prompt

            return execute_tool_response(response)

        final_text = response.content or ""
        chat_history.append(AIMessage(content=final_text))
        chat_history[:] = trim_history(chat_history)
        return final_text

    app = JarvisGUI(process_command_callback=ask_jarvis)
    scheduler = JarvisScheduler(
        on_chat_alert=lambda msg: app.append_to_chat(f"{msg}\n"),  # Προσθήκη ειδοποιήσεων στο chat
    )
    app._on_close_callback = scheduler.stop  # Σταματάει το scheduler όταν κλείνει το GUI
    scheduler.start()  # Ξεκινάει το scheduler σε ξεχωριστό thread
    app.mainloop()


if __name__ == "__main__":
    start_jarvis()