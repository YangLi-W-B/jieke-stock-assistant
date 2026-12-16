import pytest

from app.ws.hub import WebSocketHub


class FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def accept(self) -> None:
        pass

    async def send_json(self, data: dict) -> None:
        self.sent.append(data)


@pytest.mark.asyncio
async def test_ws_hub_subscribe_unsubscribe_cancel_and_cleanup() -> None:
    # Review Focus #5: dynamic subscriptions, cancel routing, and clean disconnect with zero ghost tickers
    hub = WebSocketHub()
    cancelled: list[str] = []

    async def on_cancel(cid: str, payload: dict) -> None:
        cancelled.append(payload.get("target", ""))

    hub.register_cancel_handler("sync", on_cancel)
    ws = FakeWS()
    cid = await hub.connect(ws)

    await hub.handle_message(cid, {"type": "subscribe", "channel": "market.quotes", "codes": ["sz300308"]})
    assert hub.get_subscribed_codes() == {"300308.SZ"}

    await hub.broadcast("market.quotes", "quote_update", {"ts_code": "300308.SZ", "price": 162.8}, ts_code="300308.SZ")
    await hub.broadcast("market.quotes", "quote_update", {"ts_code": "600519.SH", "price": 1518.0}, ts_code="600519.SH")
    quote_msgs = [m for m in ws.sent if m["type"] == "quote_update"]
    assert len(quote_msgs) == 1 and quote_msgs[0]["payload"]["ts_code"] == "300308.SZ"

    await hub.handle_message(cid, {"type": "cancel", "target": "sync"})
    assert cancelled == ["sync"]

    await hub.handle_message(cid, {"type": "ping"})
    assert ws.sent[-1]["type"] == "pong"

    # Unsubscribing last code must NOT turn market.quotes into a wildcard
    await hub.handle_message(cid, {"type": "unsubscribe", "channel": "market.quotes", "codes": ["300308.SZ"]})
    assert hub.get_subscribed_codes() == set()
    await hub.broadcast("market.quotes", "quote_update", {"ts_code": "600519.SH", "price": 1520.0}, ts_code="600519.SH")
    assert len([m for m in ws.sent if m["type"] == "quote_update"]) == 1

    # Channel unsubscribe also clears lingering codes
    await hub.handle_message(cid, {"type": "subscribe", "channel": "market.quotes", "codes": ["300308.SZ"]})
    await hub.handle_message(cid, {"type": "unsubscribe", "channel": "market.quotes"})
    assert hub.get_subscribed_codes() == set()

    hub.disconnect(cid)
    assert hub.get_subscribed_codes() == set() and hub.client_count() == 0
