"""
Thread-safe event publication bus for backend events.

This is a simple pub/sub system that allows various parts of the backend (quote poller,
scheduler, trigger, etc.) to publish domain events without knowing about HTTP frameworks
or WebSocket clients. The Starlette app will wire this to broadcast updates to connected
WebSocket clients.

Events are published synchronously; if a subscriber is slow, it will block the publisher.
For this codebase's scale (52 stocks), that's acceptable.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from collections import deque
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

try:
    import redis  # type: ignore
except ImportError:
    redis = None  # type: ignore

logger = logging.getLogger(__name__)

# Unique identifier for this process instance to prevent Redis echo double-delivery
_INSTANCE_ID = uuid.uuid4().hex
_REDIS_CHANNEL = "stox:events"

# Thread-safe registry of subscribers & in-memory activity feed ring buffer
_subscribers: List[Callable[[str, Dict[str, Any]], None]] = []
_history: deque = deque(maxlen=250)
_next_event_id = 1
_lock = threading.Lock()
_SKIP_FEED_TYPES = {"quotes"}

# Optional Redis Pub/Sub bridge state
_redis_lock = threading.Lock()
_redis_client: Any = None
_redis_pubsub: Any = None
_redis_thread: Optional[threading.Thread] = None
_redis_enabled = False


def subscribe(callback: Callable[[str, Dict[str, Any]], None]):
    """
    Register a callback to receive events.
    callback(event_type: str, payload: dict) is called synchronously for each event.
    """
    with _lock:
        if callback not in _subscribers:
            _subscribers.append(callback)


def unsubscribe(callback: Callable[[str, Dict[str, Any]], None]):
    """Unregister a previously subscribed callback (no-op if not present)."""
    with _lock:
        try:
            _subscribers.remove(callback)
        except ValueError:
            pass


def _dispatch_local(event_type: str, payload: Dict[str, Any]):
    """Dispatch an event to local in-process subscribers and record in history."""
    global _next_event_id
    with _lock:
        subs = list(_subscribers)  # snapshot
        if event_type not in _SKIP_FEED_TYPES:
            _history.append({
                "id": _next_event_id,
                "type": event_type,
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "payload": dict(payload or {}),
            })
            _next_event_id += 1

    for cb in subs:
        try:
            cb(event_type, payload)
        except Exception as e:
            logger.error(f"[events_bus] subscriber failed on {event_type}: {e}", exc_info=True)


def _redis_listener(pubsub: Any):
    """Background daemon loop that dispatches remote Redis events to local subscribers."""
    try:
        for message in pubsub.listen():
            if not isinstance(message, dict) or message.get("type") != "message":
                continue
            raw = message.get("data")
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            if not isinstance(raw, str):
                continue
            try:
                data = json.loads(raw)
            except Exception as e:
                logger.warning(f"[events_bus] ignoring malformed Redis payload: {e}")
                continue
            if not isinstance(data, dict):
                continue
            if data.get("origin") == _INSTANCE_ID:
                continue
            event_type = data.get("type")
            payload = data.get("payload")
            if event_type:
                _dispatch_local(event_type, payload if isinstance(payload, dict) else {})
    except Exception as e:
        logger.warning(f"[events_bus] Redis listener stopped: {e}")


def enable_redis_bridge(redis_url: str | None = None) -> bool:
    """
    Enable the optional Redis Pub/Sub cross-process bridge on channel 'stox:events'.

    Idempotent: calling when already enabled is a no-op and returns True.
    If REDIS_URL is unset, the redis package is missing, or Redis is unreachable,
    degrades gracefully to in-process mode and returns False.
    """
    global _redis_client, _redis_pubsub, _redis_thread, _redis_enabled
    with _redis_lock:
        if _redis_enabled:
            return True

        url = redis_url if redis_url is not None else os.environ.get("REDIS_URL")
        if not url:
            return False

        if redis is None:
            logger.warning("[events_bus] REDIS_URL set but 'redis' package is not installed; using in-process mode.")
            return False

        try:
            client = redis.from_url(url, decode_responses=True)
            client.ping()
            pubsub = client.pubsub(ignore_subscribe_messages=True)
            pubsub.subscribe(_REDIS_CHANNEL)
            thread = threading.Thread(
                target=_redis_listener,
                args=(pubsub,),
                name="events-bus-redis-listener",
                daemon=True,
            )
            thread.start()
            _redis_client = client
            _redis_pubsub = pubsub
            _redis_thread = thread
            _redis_enabled = True
            logger.info(f"[events_bus] Redis Pub/Sub bridge enabled on channel '{_REDIS_CHANNEL}'.")
            return True
        except Exception as e:
            logger.warning(f"[events_bus] Redis bridge unavailable ({e}); continuing in-process.")
            _redis_client = None
            _redis_pubsub = None
            _redis_thread = None
            _redis_enabled = False
            return False


def disable_redis_bridge():
    """Disable the Redis Pub/Sub bridge and close resources (safe if not enabled)."""
    global _redis_client, _redis_pubsub, _redis_thread, _redis_enabled
    with _redis_lock:
        pubsub = _redis_pubsub
        client = _redis_client
        _redis_client = None
        _redis_pubsub = None
        _redis_thread = None
        _redis_enabled = False

    if pubsub is not None:
        try:
            pubsub.close()
        except Exception:
            pass
    if client is not None:
        try:
            client.close()
        except Exception:
            pass


def publish(event_type: str, payload: Dict[str, Any]):
    """
    Publish an event to all subscribers and append meaningful changes to the activity feed.
    If the Redis bridge is active, also publishes to Redis channel 'stox:events'.

    Args:
        event_type: e.g. 'quotes', 'analysis_done', 'verdict_change', 'catalyst_early_warning', 'scheduler', 'system_alert'
        payload: event-specific dict
    """
    _dispatch_local(event_type, payload)

    client = _redis_client if _redis_enabled else None
    if client is not None:
        try:
            envelope = json.dumps(
                {"origin": _INSTANCE_ID, "type": event_type, "payload": payload},
                default=str,
            )
            client.publish(_REDIS_CHANNEL, envelope)
        except Exception as e:
            logger.warning(f"[events_bus] Redis publish failed on {event_type}: {e}")


def get_recent_events(since_id: int = 0, limit: int = 60) -> List[Dict[str, Any]]:
    """Returns recent non-quote activity feed events with id > since_id."""
    with _lock:
        items = [e for e in _history if e["id"] > since_id]
    if limit > 0 and len(items) > limit:
        items = items[-limit:]
    return items


# Event type constants (for documentation)
QUOTES = "quotes"               # payload: {quotes: {SYM: {...}, ...}, market_state, market_open}
ANALYSIS_DONE = "analysis_done" # payload: {symbol: str, ...}
JOB = "job"                     # payload: {job_id, status, ...}
MARKET = "market"               # payload: {state: str}
