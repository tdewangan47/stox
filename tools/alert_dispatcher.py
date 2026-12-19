"""
External Alert Dispatcher (Telegram Bot & Generic Webhook).

Subscribes to `tools.events_bus` for high-priority trading events (`trigger_crossed`,
`catalyst_early_warning`) and dispatches formatted alerts asynchronously.
Strictly read-only/advisory — degrades silently to a no-op if credentials are unset.

Environment variables (keep in .env, never commit):
- TELEGRAM_BOT_TOKEN
- TELEGRAM_CHAT_ID
- STOX_WEBHOOK_URL
"""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from typing import Any, Dict, Optional, Set, Tuple

from tools import events_bus

logger = logging.getLogger(__name__)

_ALERT_EVENT_TYPES = {"trigger_crossed", "catalyst_early_warning"}
_SENT_LOCK = threading.Lock()
_SENT_KEYS: Set[Tuple[str, str, str]] = set()
_REGISTERED = False


def format_alert_message(event_type: str, payload: Dict[str, Any]) -> str:
    """Formats a concise, trader-ready alert message from an events_bus payload."""
    sym = str(payload.get("symbol") or "UNKNOWN").upper()
    if event_type == "trigger_crossed":
        status = payload.get("status", "TRIGGERED")
        flag = payload.get("action_flag", "")
        cur = payload.get("current_price")
        trig = payload.get("trigger_price")
        tp = payload.get("target_price")
        sl = payload.get("stop_loss")
        pot = payload.get("profit_potential_pct")
        lines = [
            f"[STOX ALERT] {sym} — {status} ({flag})".strip(),
            f"Price: Rs.{cur} | Trigger: Rs.{trig}",
            f"Target: Rs.{tp} | Stop Loss: Rs.{sl} | Est. Upside: {pot}%",
        ]
        return "\n".join(lines)

    if event_type == "catalyst_early_warning":
        cat_type = payload.get("catalyst_type") or payload.get("category") or "CATALYST"
        headline = str(payload.get("headline") or payload.get("summary") or "")[:180]
        score = payload.get("score") or payload.get("catalyst_score")
        return f"[STOX CATALYST] {sym} ({cat_type}, score={score})\n{headline}"

    return f"[STOX] {event_type}: {sym}"


def _post_json(url: str, body: Dict[str, Any], timeout: float = 8.0) -> bool:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "StoxAlertDispatcher/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except Exception as exc:
        logger.warning(f"[alert_dispatcher] delivery failed: {type(exc).__name__}")
        return False


def dispatch_alert(
    event_type: str,
    payload: Dict[str, Any],
    *,
    telegram_token: Optional[str] = None,
    telegram_chat_id: Optional[str] = None,
    webhook_url: Optional[str] = None,
    async_send: bool = True,
) -> bool:
    """
    Sends an alert to configured Telegram and/or Webhook endpoints.
    Returns True if at least one channel was configured and dispatched (or queued).
    """
    if event_type not in _ALERT_EVENT_TYPES:
        return False

    token = telegram_token if telegram_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = telegram_chat_id if telegram_chat_id is not None else os.getenv("TELEGRAM_CHAT_ID", "").strip()
    hook = webhook_url if webhook_url is not None else os.getenv("STOX_WEBHOOK_URL", "").strip()

    if not (token and chat_id) and not hook:
        return False

    dedup_key = (
        event_type,
        str(payload.get("symbol") or "").upper(),
        str(payload.get("status") or payload.get("headline") or "")[:60],
    )
    with _SENT_LOCK:
        if dedup_key in _SENT_KEYS:
            return False
        _SENT_KEYS.add(dedup_key)
        if len(_SENT_KEYS) > 2000:
            _SENT_KEYS.clear()
            _SENT_KEYS.add(dedup_key)

    text = format_alert_message(event_type, payload)

    def _send() -> None:
        if token and chat_id:
            tg_url = f"https://api.telegram.org/bot{token}/sendMessage"
            _post_json(tg_url, {"chat_id": chat_id, "text": text})
        if hook:
            _post_json(hook, {"event_type": event_type, "text": text, "payload": payload})

    if async_send:
        threading.Thread(target=_send, daemon=True, name="stox-alert-send").start()
    else:
        _send()
    return True


def register_alert_dispatcher() -> None:
    """Idempotently subscribes the external alert dispatcher to events_bus."""
    global _REGISTERED
    if _REGISTERED:
        return
    events_bus.subscribe(lambda et, pl: dispatch_alert(et, pl, async_send=True))
    _REGISTERED = True
