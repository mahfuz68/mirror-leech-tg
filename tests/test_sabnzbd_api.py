"""Tests for SABnzbd 5.x API endpoint + api_key resolution.

Regression: SABnzbd >=5 serves the API at /api (not /sabnzbd/api) and
generates a random api_key in SABnzbd.ini when the ini is created fresh.
The bot used to hardcode both, so update_nzb_options() retried silently
forever at startup and "Bot Started!" never printed.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from sabnzbdapi.requests import SabnzbdClient


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("No JSON")
        return self._payload


class FakeSession:
    """Maps url -> FakeResponse, records (url, params) per call."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    async def get(self, url=None, params=None, **kwargs):
        self.calls.append((url, dict(params or {})))
        return self.routes[url]


def _client(tmp_path, session):
    (tmp_path / "SABnzbd.ini").write_text("[misc]\napi_key = fromini123\n")
    client = SabnzbdClient(
        host="http://localhost",
        api_key="mltb",
        port="8070",
        api_key_file=str(tmp_path / "SABnzbd.ini"),
    )
    client._http_session = session
    return client


def test_resolve_api_key_prefers_ini(tmp_path):
    client = SabnzbdClient(
        host="http://localhost",
        api_key="mltb",
        api_key_file=str(tmp_path / "nope.ini"),
    )
    assert client._resolve_api_key() == "mltb"

    (tmp_path / "SABnzbd.ini").write_text("api_key = generated456\n")
    client._api_key_file = str(tmp_path / "SABnzbd.ini")
    assert client._resolve_api_key() == "generated456"


def test_call_uses_api_endpoint_and_ini_key(tmp_path):
    session = FakeSession({"/api": FakeResponse(200, {"config": {"misc": {}}})})
    client = _client(tmp_path, session)
    res = asyncio.run(client.call(params={"mode": "get_config"}))
    assert res == {"config": {"misc": {}}}
    url, params = session.calls[0]
    assert url == "/api"
    assert params["apikey"] == "fromini123"
    assert params["mode"] == "get_config"


def test_call_falls_back_to_sabnzbd_api_on_404(tmp_path):
    session = FakeSession(
        {
            "/api": FakeResponse(404, {"error": "not found"}),
            "/sabnzbd/api": FakeResponse(200, {"ok": True}),
        }
    )
    client = _client(tmp_path, session)
    res = asyncio.run(client.call(params={"mode": "version"}))
    assert res == {"ok": True}
    assert [c[0] for c in session.calls] == ["/api", "/sabnzbd/api"]
    # Second call reuses the remembered endpoint (single request).
    session.calls.clear()
    asyncio.run(client.call(params={"mode": "version"}))
    assert [c[0] for c in session.calls] == ["/sabnzbd/api"]


def test_explicit_apikey_param_wins(tmp_path):
    session = FakeSession({"/api": FakeResponse(200, {"ok": True})})
    client = _client(tmp_path, session)
    asyncio.run(client.call(params={"apikey": "explicit"}))
    assert session.calls[0][1]["apikey"] == "explicit"
