"""R5.13.16 — Tests for the Foxglove WebSocket Protocol endpoint.

Covers the contract documented in
``py_glue/m13_py/server/foxglove_mdb.py``:

  * Initial ``serverInfo`` frame on connect
  * ``advertise`` frame listing every MDB channel with its JSON Schema
  * Channel ↔ schema id consistency vs ``parameters.foxglove.json``
  * ``subscribe`` → ``messageData`` round-trip
  * ``unsubscribe`` stops further frames
  * ``ping`` → ``pong`` heartbeat reply
  * Unknown parameter publish is dropped silently (no crash)

@req SR-MDB-013
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server import foxglove_mdb

REPO_ROOT = Path(__file__).resolve().parents[2]
FOX_BUNDLE = json.loads(
    (REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.foxglove.json").read_text()
)


@pytest.fixture
def client() -> TestClient:
    foxglove_mdb._reset_for_tests()
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Handshake
# ---------------------------------------------------------------------------


class TestHandshake:
    def test_server_info_frame_first(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            msg = ws.receive_json()
            assert msg["op"] == "serverInfo"
            assert msg["name"] == "JIHAD MDB"
            assert "json" in msg["supportedEncodings"]

    def test_advertise_lists_every_mdb_channel(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json()  # serverInfo
            adv = ws.receive_json()
            assert adv["op"] == "advertise"
            advertised = {ch["topic"] for ch in adv["channels"]}
            expected = {ch["topic"] for ch in FOX_BUNDLE["channels"]}
            assert advertised == expected

    def test_advertised_channel_carries_inline_schema(
        self, client: TestClient,
    ) -> None:
        """Foxglove Studio expects the JSON schema text inline so it can
        validate frames without an extra fetch."""
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json()  # serverInfo
            adv = ws.receive_json()
            for ch in adv["channels"]:
                assert ch["schemaEncoding"] == "jsonschema"
                # The schema text must parse as JSON.
                json.loads(ch["schema"])
                assert ch["schemaName"].startswith("jihad.mdb.")

    def test_advertised_channel_ids_match_bundle(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json()
            adv = ws.receive_json()
        adv_by_topic = {ch["topic"]: ch["id"] for ch in adv["channels"]}
        bundle_by_topic = {ch["topic"]: ch["id"] for ch in FOX_BUNDLE["channels"]}
        assert adv_by_topic == bundle_by_topic


# ---------------------------------------------------------------------------
# Subscribe round-trip
# ---------------------------------------------------------------------------


class TestSubscribe:
    def _first_topic(self) -> tuple[int, str]:
        ch0 = FOX_BUNDLE["channels"][0]
        return ch0["id"], ch0["topic"].lstrip("/")

    def test_subscribe_then_publish_delivers_message(
        self, client: TestClient,
    ) -> None:
        cid, name = self._first_topic()
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json()  # serverInfo
            ws.receive_json()  # advertise

            ws.send_json({
                "op": "subscribe",
                "subscriptions": [{"id": 100, "channelId": cid}],
            })
            # Give the server task time to register the subscription.
            time.sleep(0.05)
            foxglove_mdb.publish(name, 42.5, ts_ns=1_700_000_000_000_000_000)

            frame = ws.receive_json()
            assert frame["op"] == "messageData"
            assert frame["subscriptionId"] == 100
            assert frame["receiveTimestamp"] == 1_700_000_000_000_000_000
            assert frame["value"]["value"] == 42.5
            assert frame["value"]["timestamp_ns"] == 1_700_000_000_000_000_000

    def test_unsubscribe_stops_delivery(self, client: TestClient) -> None:
        cid, name = self._first_topic()
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json(); ws.receive_json()  # serverInfo + advertise

            ws.send_json({
                "op": "subscribe",
                "subscriptions": [{"id": 7, "channelId": cid}],
            })
            time.sleep(0.05)
            foxglove_mdb.publish(name, 1.0)
            first = ws.receive_json()
            assert first["op"] == "messageData"

            ws.send_json({"op": "unsubscribe", "subscriptionIds": [7]})
            time.sleep(0.05)
            foxglove_mdb.publish(name, 2.0)

            # Send a ping so the server has work to do; we should
            # receive its pong (and NOT a messageData frame).
            ws.send_json({"op": "ping"})
            reply = ws.receive_json()
            assert reply["op"] == "pong", (
                f"expected pong after unsubscribe, got {reply}"
            )


# ---------------------------------------------------------------------------
# Misc / robustness
# ---------------------------------------------------------------------------


class TestMisc:
    def test_ping_pong(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json(); ws.receive_json()
            ws.send_json({"op": "ping"})
            assert ws.receive_json() == {"op": "pong"}

    def test_invalid_json_does_not_kill_connection(
        self, client: TestClient,
    ) -> None:
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json(); ws.receive_json()
            ws.send_text("{not valid json")
            err = ws.receive_json()
            assert err["op"] == "status"
            assert err["level"] == "error"
            # Server still responsive.
            ws.send_json({"op": "ping"})
            assert ws.receive_json() == {"op": "pong"}

    def test_unknown_op_returns_warning(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json(); ws.receive_json()
            ws.send_json({"op": "explode"})
            warn = ws.receive_json()
            assert warn["op"] == "status"
            assert warn["level"] == "warning"

    def test_publish_unknown_parameter_is_ignored(
        self, client: TestClient,
    ) -> None:
        """Producers cannot invent parameter names; unknown publishes
        must drop silently rather than blow up the connection."""
        with client.websocket_connect("/ws/foxglove/mdb") as ws:
            ws.receive_json(); ws.receive_json()
            cid, name = FOX_BUNDLE["channels"][0]["id"], FOX_BUNDLE["channels"][0]["topic"].lstrip("/")
            ws.send_json({
                "op": "subscribe",
                "subscriptions": [{"id": 1, "channelId": cid}],
            })
            time.sleep(0.05)
            foxglove_mdb.publish("__not_in_mdb__", 99)
            # Then publish a known one — we must still receive only the
            # known one (no exception, no extra frame).
            foxglove_mdb.publish(name, 7.0)
            frame = ws.receive_json()
            assert frame["op"] == "messageData"
            assert frame["value"]["value"] == 7.0
