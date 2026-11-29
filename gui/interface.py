import threading
import tkinter as tk
import customtkinter as ctk

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class JarvisGUI(ctk.CTk):
    def __init__(self, process_command_callback, on_close_callback=None):
        super().__init__()

        self.title("J.A.R.V.I.S.")
        self.geometry("700x500")

        self.process_command_callback = process_command_callback
        self.on_close_callback = on_close_callback
        self._is_closing = False
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Main Chat Area
        self.chat_box = ctk.CTkTextbox(self, font=("Consolas", 14))
        self.chat_box.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 0))
        self.chat_box.configure(state="disabled")

        # Input Frame
        self.input_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.input_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=10)
        self.input_frame.grid_columnconfigure(0, weight=1)

        self.entry = ctk.CTkEntry(
            self.input_frame,
            placeholder_text="Enter command...",
            font=("Consolas", 14),
            height=40,
        )
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.entry.bind("<Return>", self.send_message)

        self.send_btn = ctk.CTkButton(
            self.input_frame,
            text="SEND",
            font=("Consolas", 14, "bold"),
            width=100,
            height=40,
            command=self.send_message,
        )
        self.send_btn.grid(row=0, column=1)

    def _on_close(self):
        self._is_closing = True
        try:
            callback = getattr(self, "on_close_callback", None)
            if callable(callback):
                callback()
        finally:
            self.destroy()

    def _safe_ui_call(self, func, *args):
        if self._is_closing:
            return
        try:
            if threading.current_thread() is not threading.main_thread():
                self.after(0, self._safe_ui_call, func, *args)
                return
            if self.winfo_exists():
                func(*args)
        except (tk.TclError, RuntimeError):
            pass

    def append_to_chat(self, text):
        def _append():
            self.chat_box.configure(state="normal")
            self.chat_box.insert("end", text + "\n")
            self.chat_box.see("end")
            self.chat_box.configure(state="disabled")

        self._safe_ui_call(_append)

    def set_input_enabled(self, enabled):
        def _toggle():
            state = "normal" if enabled else "disabled"
            self.entry.configure(state=state)
            self.send_btn.configure(state=state, text="SEND" if enabled else "...")
            if enabled:
                self.entry.focus()

        self._safe_ui_call(_toggle)

    def send_message(self, event=None):
        if self.send_btn.cget("state") == "disabled":
            return

        user_text = self.entry.get()
        if not user_text.strip():
            return

        self.append_to_chat(f"USER: {user_text}\n")
        self.entry.delete(0, "end")
        self.set_input_enabled(False)

        threading.Thread(target=self.get_ai_response, args=(user_text,), daemon=True).start()

    def get_ai_response(self, user_text):
        try:
            if not callable(self.process_command_callback):
                raise RuntimeError("Command handler is not configured.")
            response = self.process_command_callback(user_text)
            if response:
                self.append_to_chat(f"J.A.R.V.I.S: {response}\n")
        except Exception as e:
            self.append_to_chat(f"ERROR: {str(e)}\n")
        finally:
            self.set_input_enabled(True)