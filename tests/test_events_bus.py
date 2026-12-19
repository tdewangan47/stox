import json
import os
import queue
import threading
import unittest
from unittest.mock import MagicMock, patch

from tools import events_bus


class _FakePubSub:
    def __init__(self):
        self._queue: queue.Queue = queue.Queue()
        self.subscribed_channels = []
        self.closed = False

    def subscribe(self, channel: str):
        self.subscribed_channels.append(channel)

    def push_message(self, data: str, msg_type: str = "message"):
        self._queue.put({"type": msg_type, "data": data})

    def listen(self):
        while not self.closed:
            item = self._queue.get()
            if item is None:
                break
            yield item

    def close(self):
        self.closed = True
        self._queue.put(None)


class _FakeRedisClient:
    def __init__(self, fail_ping: bool = False, fail_publish: bool = False):
        self.fail_ping = fail_ping
        self.fail_publish = fail_publish
        self.published = []
        self.pubsub_obj = _FakePubSub()
        self.closed = False

    def ping(self):
        if self.fail_ping:
            raise ConnectionError("Redis unreachable")
        return True

    def pubsub(self, ignore_subscribe_messages: bool = True):
        return self.pubsub_obj

    def publish(self, channel: str, message: str):
        if self.fail_publish:
            raise RuntimeError("Redis publish failure")
        self.published.append((channel, message))
        return 1

    def close(self):
        self.closed = True


class TestEventsBus(unittest.TestCase):
    def setUp(self):
        events_bus.disable_redis_bridge()
        self._registered = []

    def tearDown(self):
        for cb in self._registered:
            events_bus.unsubscribe(cb)
        events_bus.disable_redis_bridge()

    def _sub(self, cb):
        self._registered.append(cb)
        events_bus.subscribe(cb)

    def test_in_process_subscribe_publish_unsubscribe(self):
        received = []

        def handler(event_type, payload):
            received.append((event_type, payload))

        self._sub(handler)
        events_bus.publish("analysis_done", {"symbol": "RELIANCE"})
        self.assertEqual(received, [("analysis_done", {"symbol": "RELIANCE"})])

        events_bus.unsubscribe(handler)
        events_bus.publish("analysis_done", {"symbol": "TCS"})
        self.assertEqual(len(received), 1)

        # Unsubscribing a non-registered callback is a safe no-op
        events_bus.unsubscribe(handler)

    def test_redis_bridge_publish_remote_dispatch_and_origin_dedup(self):
        fake_client = _FakeRedisClient()
        fake_redis_mod = MagicMock()
        fake_redis_mod.from_url.return_value = fake_client

        remote_delivered = threading.Event()
        received = []

        def handler(event_type, payload):
            received.append((event_type, payload))
            if payload.get("source") == "remote":
                remote_delivered.set()

        self._sub(handler)

        with patch.object(events_bus, "redis", fake_redis_mod):
            enabled_first = events_bus.enable_redis_bridge("redis://localhost:6379/0")
            enabled_second = events_bus.enable_redis_bridge("redis://localhost:6379/0")
            self.assertTrue(enabled_first)
            self.assertTrue(enabled_second)
            # Idempotent: from_url called only once
            fake_redis_mod.from_url.assert_called_once_with("redis://localhost:6379/0", decode_responses=True)
            self.assertEqual(fake_client.pubsub_obj.subscribed_channels, ["stox:events"])

            # Local publish dispatches locally AND publishes JSON envelope to Redis
            events_bus.publish("verdict_change", {"symbol": "INFY", "source": "local"})
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0], ("verdict_change", {"symbol": "INFY", "source": "local"}))

            self.assertEqual(len(fake_client.published), 1)
            channel, raw_msg = fake_client.published[0]
            self.assertEqual(channel, "stox:events")
            envelope = json.loads(raw_msg)
            self.assertEqual(envelope["origin"], events_bus._INSTANCE_ID)
            self.assertEqual(envelope["type"], "verdict_change")
            self.assertEqual(envelope["payload"], {"symbol": "INFY", "source": "local"})

            # Echo of same-origin message from Redis must be ignored (no double-delivery)
            fake_client.pubsub_obj.push_message(raw_msg)

            # Remote-origin message must be dispatched to local subscribers
            remote_msg = json.dumps({
                "origin": "remote-worker-999",
                "type": "analysis_done",
                "payload": {"symbol": "HDFCBANK", "source": "remote"},
            })
            fake_client.pubsub_obj.push_message(remote_msg)

            self.assertTrue(remote_delivered.wait(timeout=2.0), "Remote Redis event was not dispatched")
            self.assertEqual(len(received), 2)
            self.assertEqual(received[1], ("analysis_done", {"symbol": "HDFCBANK", "source": "remote"}))

    def test_graceful_fallback_when_redis_unset_or_unreachable(self):
        # Unset REDIS_URL -> returns False without error
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REDIS_URL", None)
            self.assertFalse(events_bus.enable_redis_bridge())

        # Unreachable Redis (ping fails) -> degrades gracefully to in-process mode
        failing_client = _FakeRedisClient(fail_ping=True)
        fake_redis_mod = MagicMock()
        fake_redis_mod.from_url.return_value = failing_client

        received = []
        self._sub(lambda et, pl: received.append((et, pl)))

        with patch.object(events_bus, "redis", fake_redis_mod):
            self.assertFalse(events_bus.enable_redis_bridge("redis://bad-host:6379/0"))

        events_bus.publish("system_alert", {"msg": "still works"})
        self.assertEqual(received, [("system_alert", {"msg": "still works"})])

    def test_graceful_fallback_when_redis_publish_raises(self):
        flaky_client = _FakeRedisClient(fail_publish=True)
        fake_redis_mod = MagicMock()
        fake_redis_mod.from_url.return_value = flaky_client

        received = []
        self._sub(lambda et, pl: received.append((et, pl)))

        with patch.object(events_bus, "redis", fake_redis_mod):
            self.assertTrue(events_bus.enable_redis_bridge("redis://localhost:6379/0"))
            # Publish must not raise even though Redis client.publish raises
            events_bus.publish("job", {"job_id": "abc", "status": "done"})

        self.assertEqual(received, [("job", {"job_id": "abc", "status": "done"})])


if __name__ == "__main__":
    unittest.main()
