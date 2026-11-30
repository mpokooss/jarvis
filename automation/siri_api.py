import logging
import os
import threading
from typing import Callable, Optional

import uvicorn
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from brain.logging_config import redact_secrets

logger = logging.getLogger(__name__)


class SiriRequest(BaseModel):
    text: str


class SiriAPIServer:
    """HTTP API για φωνητικές εντολές από Apple Shortcuts / Siri."""

    def __init__(self, process_command_callback: Callable[[str], str]):
        self.process_command_callback = process_command_callback
        self._thread: Optional[threading.Thread] = None
        self.api_key = os.getenv("SIRI_API_KEY", "").strip()
        self.port = int(os.getenv("SIRI_PORT", "8000"))

        self.app = FastAPI(title="J.A.R.V.I.S. Siri API")
        self._register_routes()

    def _register_routes(self) -> None:
        @self.app.get("/health")
        def health():
            return {"status": "ok"}

        @self.app.post("/siri")
        def handle_siri(
            payload: SiriRequest,
            x_api_key: str = Header(default=""),
        ):
            if not self.api_key or x_api_key != self.api_key:
                raise HTTPException(status_code=401, detail="Unauthorized")

            user_text = payload.text.strip()
            if not user_text:
                return {"reply": "Δεν άκουσα κάποια εντολή, Sir."}

            logger.info("USER (Siri): %s", user_text)
            try:
                reply = self.process_command_callback(user_text) or "Done, Sir."
            except Exception as e:
                logger.exception("Siri API error: %s", e)
                redact_secrets(str(e))
            return {"reply": reply}

    def start(self) -> None:
        if not self.api_key:
            logger.info("Siri API disabled (missing SIRI_API_KEY in .env).")
            return
        if self._thread and self._thread.is_alive():
            return

        def _run():
            uvicorn.run(
                self.app,
                host="0.0.0.0",
                port=self.port,
                log_level="warning",
            )

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        logger.info("Siri API listening on port %d (POST /siri).", self.port)