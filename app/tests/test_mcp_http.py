import pytest
from starlette.testclient import TestClient

from webapp import mcp_server

TOKEN = "test-token-0123456789"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {},
    "clientInfo": {"name": "test", "version": "1"}}}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def test_http_needs_the_token():
    with TestClient(mcp_server.http_app(TOKEN), base_url="http://127.0.0.1:8765") as client:
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}):
            reply = client.post("/job-hunter-mcp", json=INIT, headers={**ACCEPT, **headers})
            assert reply.status_code == 401
        reply = client.post("/job-hunter-mcp", json=INIT,
                            headers={**ACCEPT, "Authorization": f"Bearer {TOKEN}"})
        assert reply.status_code == 200
        assert "job-hunter" in reply.text


def test_http_refuses_to_start_without_a_token(monkeypatch):
    monkeypatch.delenv("JOBHUNTER_MCP_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="JOBHUNTER_MCP_TOKEN"):
        mcp_server.main(["--http"])
