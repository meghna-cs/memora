import json

import httpx
import pytest
from fastapi import HTTPException

from backend.app.geniffy import MCP_RESPONSE_LIMIT, Geniffy


REQUEST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
REPLY = {"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}


class EventStream(httpx.SyncByteStream):
    def __init__(self, chunks, *, times_out=False):
        self.chunks = chunks
        self.times_out = times_out
        self.closed = False

    def __iter__(self):
        yield from self.chunks
        if self.times_out:
            raise httpx.ReadTimeout("fixture stream has no EOF")

    def close(self):
        self.closed = True


def frame(message):
    return b"data: " + json.dumps(message, ensure_ascii=False).encode() + b"\n\n"


def relay(upstream, payload=REQUEST, *, on_auth_failure=None):
    def send(request):
        assert request.url.path == "/mcp" and request.method == "POST"
        assert request.headers["X-Geniffy-Space"] == "fixture-space"
        assert request.headers["Mcp-Session-Id"] == "fixture-session"
        assert json.loads(request.content) == payload
        return upstream

    adapter = Geniffy("fixture", "fixture-space", httpx.MockTransport(send), strict_space=True,
                      on_auth_failure=on_auth_failure)
    try:
        return adapter.mcp(payload, {"Mcp-Session-Id": "fixture-session"})
    finally:
        adapter.close()


@pytest.mark.parametrize("reply", [REPLY, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "Bad input"}}])
def test_complete_sse_reply_does_not_wait_for_open_stream_to_close(reply):
    data = frame(reply)
    stream = EventStream([data], times_out=True)
    status, headers, body = relay(httpx.Response(200, stream=stream, headers={
        "Content-Type": "text/event-stream; charset=utf-8", "Mcp-Session-Id": "upstream-fixture",
    }))
    assert (status, body) == (200, data)
    assert headers["Mcp-Session-Id"] == "upstream-fixture"
    assert stream.closed


def test_sse_preserves_notifications_and_requests_before_the_matching_reply():
    progress = frame({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"message": "Café"}})
    other_id = frame({**REPLY, "id": True})
    server_request = frame({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    final = b'id: final\nevent: message\ndata: [{"jsonrpc":"2.0",\ndata: "id":1,"result":{"tools":[]}}]\n\n'
    events = b": heartbeat\n\n" + progress + other_id + server_request + final
    # Split CRLFs, the Unicode character and the JSON across network chunks.
    wire = events.replace(b"\n", b"\r\n")
    stream = EventStream([bytes([byte]) for byte in wire], times_out=True)
    assert relay(httpx.Response(200, stream=stream, headers={"Content-Type": "text/event-stream"}))[2] == events
    assert stream.closed


@pytest.mark.parametrize("times_out, fragment, expected", [
    (True, frame(REPLY)[:-1], 503),  # A partial event never counts as completion.
    (True, frame({**REPLY, "id": "1"}), 503),
    (False, frame({**REPLY, "id": "1"}), 502),
])
def test_sse_without_a_complete_matching_reply_keeps_failure_status(times_out, fragment, expected):
    stream = EventStream([fragment], times_out=times_out)
    with pytest.raises(HTTPException) as failure:
        relay(httpx.Response(200, stream=stream, headers={"Content-Type": "text/event-stream"}))
    assert failure.value.status_code == expected
    assert stream.closed


def test_sse_size_limit_also_applies_to_unterminated_frames():
    stream = EventStream([b"data: " + b"x" * MCP_RESPONSE_LIMIT])
    with pytest.raises(HTTPException, match="exceeded its size limit") as failure:
        relay(httpx.Response(200, stream=stream, headers={"Content-Type": "text/event-stream"}))
    assert failure.value.status_code == 502
    assert stream.closed


def test_json_and_cancellation_responses_keep_their_existing_transport():
    response = httpx.Response(200, json=REPLY)
    status, headers, body = relay(response)
    assert status == 200 and headers["Content-Type"] == "application/json" and json.loads(body) == REPLY
    cancel = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}
    assert relay(httpx.Response(202), cancel)[::2] == (202, b"")


@pytest.mark.parametrize("status", [401, 403, 500])
def test_provider_http_errors_remain_sanitized_and_auth_rejections_evict_scope(status):
    evicted = []
    with pytest.raises(HTTPException) as failure:
        relay(httpx.Response(status, json={"detail": "provider-only-fixture"}), on_auth_failure=evicted.append)
    assert failure.value.status_code == 503
    assert "provider-only-fixture" not in failure.value.detail
    assert bool(evicted) is (status in {401, 403})
