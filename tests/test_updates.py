import io
import ssl
import urllib.error

import pytest

from pdfmaster.ui import updates


def responses(monkeypatch, *items):
    sequence = iter(items)
    calls = []

    def open_request(req, **kw):
        calls.append(req.full_url)
        item = next(sequence)
        if isinstance(item, Exception):
            raise item
        result = io.BytesIO(item)
        result.geturl = lambda: "https://github.com/emkaraid/pdfmaster/releases/tag/v1.4.0"
        return result

    monkeypatch.setattr(updates.urllib.request, "urlopen", open_request)
    return calls


def test_handshake_timeout_uses_api(monkeypatch):
    calls = responses(monkeypatch, urllib.error.URLError(TimeoutError("handshake")),
                      b'{"tag_name":"v1.4.0","body":"release"}')
    release = updates.fetch_latest()
    assert calls == [updates.PAGE, updates.API]
    assert release["version"] == "1.4.0" and "/download/v1.4.0/" in release["url"]


def test_api_rate_limit_retries_web(monkeypatch):
    calls = responses(monkeypatch, TimeoutError(), urllib.error.HTTPError(updates.API, 403, "", {}, None), b"")
    assert updates.fetch_latest()["version"] == "1.4.0"
    assert calls == [updates.PAGE, updates.API, updates.PAGE]


def test_check_stops_on_bad_certificate(monkeypatch):
    calls = responses(monkeypatch, urllib.error.URLError(ssl.SSLCertVerificationError()))
    with pytest.raises(urllib.error.URLError):
        updates.fetch_latest()
    assert calls == [updates.PAGE]


def test_repeated_timeout_is_bounded(monkeypatch):
    calls = responses(monkeypatch, TimeoutError(), TimeoutError(), TimeoutError())
    with pytest.raises(TimeoutError):
        updates.fetch_latest()
    assert len(calls) == 3
