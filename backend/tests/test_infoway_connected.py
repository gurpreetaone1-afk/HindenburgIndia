"""_Channel.is_connected must be True on a live websockets-14 connection
(which exposes only `.state`), or subscribe() silently never sends."""
from types import SimpleNamespace

from websockets.protocol import State

from app.services.infoway_service import _Channel


def _chan(ws):
    ch = _Channel("common", parent=None)
    ch._ws, ch._connected = ws, True
    return ch


def test_is_connected_follows_ws_state():
    assert _chan(SimpleNamespace(state=State.OPEN)).is_connected is True
    assert _chan(SimpleNamespace(state=State.CLOSED)).is_connected is False
    assert _chan(SimpleNamespace(open=True)).is_connected is True  # legacy API
    ch = _chan(SimpleNamespace(state=State.OPEN))
    ch._connected = False
    assert ch.is_connected is False
