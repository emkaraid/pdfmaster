import hashlib
import io
import json
import ssl
import threading
import time
import urllib.error
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMainWindow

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
        result.headers = {"Content-Length": str(len(item))}
        result.geturl = lambda: ("https://github.com/emkaraid/pdfmaster/releases/tag/v1.4.0"
                                 if req.full_url == updates.PAGE else req.full_url)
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


PAYLOAD = b"installer" * 40000
DIGEST = "sha256:" + hashlib.sha256(PAYLOAD).hexdigest()


def metadata(info, digest=DIGEST, *, tag=None, suffix="", duplicate=False):
    asset = {"name": info["name"] + suffix, "digest": digest}
    assets = [{"name": "other", "digest": "sha256:" + "0" * 64}, asset]
    if duplicate:
        assets.append(asset)
    return json.dumps({"tag_name": tag or info["tag"], "assets": assets}).encode()


@pytest.mark.parametrize("tag", ["v1.4.0", "1.4.0"])
def test_verified_download_pins_tag_and_filename(monkeypatch, tmp_path, tag):
    info = updates._release_info(tag)
    calls = responses(monkeypatch, metadata(info), PAYLOAD)
    progress = []
    dest = updates._download_verified(info, tmp_path, threading.Event(),
                                      lambda got, total: progress.append((got, total)))
    assert calls == [f"https://api.github.com/repos/{updates.REPO}/releases/tags/{tag}", info["url"]]
    assert dest == str(tmp_path / info["name"])
    assert (tmp_path / info["name"]).read_bytes() == PAYLOAD
    assert len(progress) > 1 and progress[-1] == (len(PAYLOAD), len(PAYLOAD))


@pytest.mark.parametrize("options", [
    {"tag": "1.4.0"}, {"tag": "v1.4.1"}, {"suffix": ".bak"}, {"duplicate": True},
    {"digest": None}, {"digest": DIGEST[:-1]}, {"digest": DIGEST + "0"},
    {"digest": "sha512:" + "a" * 64}, {"digest": "sha256:" + "x" * 64},
])
def test_untrusted_metadata_stops_before_download(monkeypatch, tmp_path, options):
    info = updates._release_info("v1.4.0")
    calls = responses(monkeypatch, metadata(info, **options))
    with pytest.raises(ValueError, match="SHA-256"):
        updates._download_verified(info, tmp_path, threading.Event(), lambda *_: None)
    assert len(calls) == 1 and not list(tmp_path.iterdir())


@pytest.mark.parametrize("case", ["mismatch", "cancel", "timeout", "truncated"])
def test_failed_download_preserves_previous_installer(monkeypatch, tmp_path, case):
    info = updates._release_info("v1.4.0")
    dest = tmp_path / info["name"]
    dest.write_bytes(b"old")
    cancel = threading.Event()
    responses(monkeypatch, TimeoutError() if case == "timeout" else metadata(info), b"X" * len(PAYLOAD))
    if case == "truncated":
        original = updates.urllib.request.urlopen

        def truncated(*args, **kwargs):
            result = original(*args, **kwargs)
            result.headers["Content-Length"] = str(len(PAYLOAD) + 1)
            return result

        monkeypatch.setattr(updates.urllib.request, "urlopen", truncated)
    if case == "cancel":
        assert updates._download_verified(info, tmp_path, cancel, lambda *_: cancel.set()) is None
    else:
        with pytest.raises(ValueError, match="не полностью" if case == "truncated" else "SHA-256"):
            updates._download_verified(info, tmp_path, cancel, lambda *_: None)
    assert list(tmp_path.iterdir()) == [dest] and dest.read_bytes() == b"old"


@pytest.fixture
def updater(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    win = QMainWindow()
    win.ctx = SimpleNamespace(settings=QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat))
    monkeypatch.setattr(updates, "version", lambda: "1.3.0")
    monkeypatch.setattr(updates, "installed_mac_version", lambda: None)
    obj = updates.Updater(win)
    yield obj
    obj._timer.stop()
    win.deleteLater()
    app.processEvents()


def finish(updater):
    deadline = time.monotonic() + 3
    while updater.busy and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.002)
    assert not updater.busy


def test_weekly_opt_in_and_throttle(updater, monkeypatch):
    settings = updater.parent.ctx.settings
    calls = responses(monkeypatch, b"", b"")
    notices = []
    monkeypatch.setattr(updater, "_release_message", lambda *args: notices.append(args))
    monkeypatch.setattr(updater, "_download", lambda *_: pytest.fail("automatic download"))
    updater.maybe_check()
    assert not calls and not settings.allKeys() and not updater.busy
    settings.setValue("updates/weekly", True)
    updater.maybe_check()
    finish(updater)
    assert len(notices) == 1 and "1.4.0" in notices[0][0]
    assert updater._timer.isActive()
    updater.maybe_check()
    assert not updater.busy and calls == [updates.PAGE]
    settings.setValue("updates/last_attempt", int(time.time()) - updates.WEEK)
    updater.maybe_check()
    finish(updater)
    assert calls == [updates.PAGE] * 2
    settings.setValue("updates/weekly", False)
    updater.maybe_check()
    assert not updater._timer.isActive()


@pytest.mark.parametrize("case", ["timeout", "current", "installed", "disabled"])
def test_background_silent(updater, monkeypatch, case):
    settings = updater.parent.ctx.settings
    settings.setValue("updates/weekly", True)
    notices = []
    monkeypatch.setattr(updater, "_release_message", lambda *a, **kw: notices.append(a))
    monkeypatch.setattr(updates.QMessageBox, "information", lambda *a: notices.append(a))
    if case == "current":
        monkeypatch.setattr(updates, "version", lambda: "1.4.0")
    if case == "installed":
        monkeypatch.setattr(updates, "installed_mac_version", lambda: "1.4.0")
    responses(monkeypatch, *([TimeoutError()] * 3 if case == "timeout" else [b""]))
    updater.parent.statusBar().showMessage("document")
    updater.maybe_check()
    if case == "disabled":
        settings.setValue("updates/weekly", False)
        updater.maybe_check()
    finish(updater)
    assert not notices and updater.parent.statusBar().currentMessage() == "document"


def test_manual_check_during_background_and_after_error(updater, monkeypatch):
    updater.parent.ctx.settings.setValue("updates/weekly", True)
    calls = responses(monkeypatch, TimeoutError(), TimeoutError(), TimeoutError(), b"")
    notices = []
    monkeypatch.setattr(updater, "_release_message", lambda *a, **kw: notices.append((a, kw)))
    updater.maybe_check()
    updater.check()
    finish(updater)
    assert len(calls) == 3 and notices[0][0][1] == updates.PAGE and notices[0][1]["retry"]
    monkeypatch.setattr(updates, "version", lambda: "1.4.0")
    monkeypatch.setattr(updates.QMessageBox, "information", lambda *a: notices.append(a))
    updater.check()
    finish(updater)
    assert len(calls) == 4 and "последняя версия" in notices[-1][-1]


def test_mismatch_offers_exact_release_without_launch(updater, monkeypatch, tmp_path):
    info = updates._release_info("v1.4.0")
    responses(monkeypatch, metadata(info), b"wrong")
    monkeypatch.setattr(updates.os.path, "expanduser", lambda _: str(tmp_path))
    actions = []
    monkeypatch.setattr(updates.subprocess, "Popen", lambda *a: actions.append(a))
    monkeypatch.setattr(updates.os, "startfile", lambda *a: actions.append(a), raising=False)
    monkeypatch.setattr(updates.QMessageBox, "information", lambda *a: actions.append(a))
    monkeypatch.setattr(updates.QDesktopServices, "openUrl", lambda url: actions.append(url.toString()) or True)

    def choose_release(box):
        actions.append(box.text())
        next(b for b in box.buttons() if "GitHub" in b.text()).click()

    monkeypatch.setattr(updates.QMessageBox, "exec", choose_release)
    updater._download(info)
    finish(updater)
    assert len(actions) == 2 and "SHA-256" in actions[0] and actions[1] == info["page"]
    assert not list((tmp_path / "Downloads").iterdir())
