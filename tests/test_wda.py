# From https://github.com/0xCodez/iphone-mirror-windows (GPL-3.0), changed by HienPhuong99, November-December 2026.
"""Tests for the WebDriverAgent client and the USB helpers.

No iPhone needed: a mock WebDriverAgent server runs on 127.0.0.1 and pymobiledevice3
calls are replaced by fakes. Run:  python tests/test_wda.py
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pocketpane_mcp.control import backend, usb, wda as wda_module  # noqa: E402
from pocketpane_mcp.control import __main__ as cli  # noqa: E402
from pocketpane_mcp.control.wda import WDA, WDAError  # noqa: E402


# ---------------------------------------------------------------------- mock WebDriverAgent
class MockWDA:
    """Answers like WebDriverAgent and records every request as (method, path, body)."""

    def __init__(self, size=(390, 844)):
        self.requests = []
        self.lock = threading.Lock()
        self.size = size
        self.session = None
        self.sessions = 0
        self.expire_next = False  # answer the next session request with 404 "invalid session id"
        self.fail = {}  # session sub-path -> (HTTP status, W3C error), answered once
        self.drop_next = False  # close the connection without answering, once
        self.status_value = {"ready": True, "ios": {"ip": "10.0.0.2"}}
        self.dead = False
        self.close_after = False  # answer, then close the connection without saying so, once
        self.client_ports = set()
        mock_wda = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # keep-alive, like the real WDA

            def log_message(self, *args):
                pass

            def do_GET(self):
                self._handle()

            do_POST = do_DELETE = do_GET

            def _handle(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                with mock_wda.lock:
                    mock_wda.client_ports.add(self.client_address[1])
                    drop = mock_wda.dead or mock_wda.drop_next
                    mock_wda.drop_next = False
                if drop:
                    self.close_connection = True
                    return
                status, payload = mock_wda.route(self.command, self.path, json.loads(raw) if raw else None)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                if mock_wda.close_after:
                    mock_wda.close_after, self.close_connection = False, True

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def route(self, method, path, body):
        with self.lock:
            self.requests.append((method, path, body))
            if path == "/status":
                return 200, {"value": self.status_value, "sessionId": self.session}
            if method == "POST" and path == "/session":
                self.sessions += 1
                self.session = f"S{self.sessions}"
                return 200, {"value": {"sessionId": self.session, "capabilities": {}}, "sessionId": self.session}
            if method == "POST" and path == "/wda/homescreen":
                return 200, {"value": None}
            m = re.match(r"^/session/([^/]+)(/.*)$", path)
            if m:
                sid, rest = m.groups()
                if sid != self.session or self.expire_next:
                    self.expire_next = False
                    self.session = None  # WDA forgot the session (e.g. it was restarted)
                    return 404, {"value": {"error": "invalid session id", "message": "Session does not exist"}}
                if rest in self.fail:
                    status, err = self.fail.pop(rest)
                    return status, {"value": {"error": err, "message": "mock failure"}}
                if rest == "/window/size":
                    return 200, {"value": {"width": self.size[0], "height": self.size[1]}}
                return 200, {"value": None, "sessionId": sid}
            return 404, {"value": {"error": "unknown command", "message": f"unhandled {method} {path}"}}

    # ---- inspection helpers
    def snapshot(self):
        with self.lock:
            return list(self.requests)

    def find(self, method=None, suffix=None):
        return [r for r in self.snapshot() if (method is None or r[0] == method) and (suffix is None or r[1].endswith(suffix))]

    def pointer_actions(self):
        """The W3C pointer action sequences that were posted, in order."""
        return [body["actions"][0] for _, _, body in self.find("POST", "/actions")]

    def typed(self):
        return "".join("".join(body["value"]) for _, _, body in self.find("POST", "/wda/keys"))

    def kill(self):
        """Simulate WebDriverAgent dying: open connections are dropped, new ones refused."""
        self.dead = True
        self.httpd.shutdown()
        self.httpd.server_close()

    def close(self):
        if not self.dead:
            self.kill()


def wait_for(predicate, timeout=5.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return predicate()


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------- WDA client
class WDAClientTests(unittest.TestCase):
    def setUp(self):
        self.mock = MockWDA()
        self.wda = WDA(self.mock.url, timeout=5)

    def tearDown(self):
        self.wda.close()
        self.mock.close()

    def test_session_and_window_size(self):
        self.assertEqual(self.wda.new_session(), "S1")
        self.assertEqual(self.wda.window_size(), (390.0, 844.0))
        self.assertEqual(self.wda.window_size(), (390.0, 844.0))  # cached
        self.assertEqual(len(self.mock.find("GET", "/window/size")), 1)
        self.wda.window_size(refresh=True)
        self.assertEqual(len(self.mock.find("GET", "/window/size")), 2)
        body = self.mock.find("POST", "/session")[0][2]
        self.assertIn("alwaysMatch", body["capabilities"])

    def test_tap_payload(self):
        self.wda.tap(100.4, 200.6)
        method, path, body = self.mock.find("POST", "/actions")[-1]
        self.assertEqual(path, "/session/S1/actions")
        seq = body["actions"][0]
        self.assertEqual(seq["type"], "pointer")
        self.assertEqual(seq["parameters"], {"pointerType": "touch"})
        steps = seq["actions"]
        self.assertEqual([s["type"] for s in steps], ["pointerMove", "pointerDown", "pause", "pointerUp"])
        self.assertEqual((steps[0]["x"], steps[0]["y"]), (100, 201))
        self.assertLess(steps[2]["duration"], 200)

    def test_long_press_payload(self):
        self.wda.long_press(50, 60)
        steps = self.mock.pointer_actions()[-1]["actions"]
        self.assertEqual([s["type"] for s in steps], ["pointerMove", "pointerDown", "pause", "pointerUp"])
        self.assertEqual((steps[0]["x"], steps[0]["y"]), (50, 60))
        self.assertGreaterEqual(steps[2]["duration"], 500)

    def test_swipe_payload(self):
        self.wda.swipe(10, 700, 12, 200, duration_ms=300, hold_end_ms=50)
        steps = self.mock.pointer_actions()[-1]["actions"]
        self.assertEqual([s["type"] for s in steps], ["pointerMove", "pointerDown", "pointerMove", "pause", "pointerUp"])
        self.assertEqual((steps[0]["x"], steps[0]["y"]), (10, 700))
        self.assertEqual((steps[2]["x"], steps[2]["y"], steps[2]["duration"]), (12, 200, 300))
        self.assertEqual(steps[3]["duration"], 50)
        self.wda.swipe(1, 2, 3, 4)  # no hold: no pause step
        self.assertNotIn("pause", [s["type"] for s in self.mock.pointer_actions()[-1]["actions"]])

    def test_double_tap_is_one_action_sequence(self):
        self.wda.double_tap(100.4, 200.6)
        acts = self.mock.pointer_actions()
        self.assertEqual(len(acts), 1)
        steps = acts[0]["actions"]
        self.assertEqual(
            [s["type"] for s in steps],
            ["pointerMove", "pointerDown", "pause", "pointerUp", "pause", "pointerDown", "pause", "pointerUp"],
        )
        self.assertEqual((steps[0]["x"], steps[0]["y"]), (100, 201))
        self.assertLess(steps[2]["duration"] + steps[4]["duration"] + steps[6]["duration"], 300)

    def test_app_switcher_face_id_swipes_up_and_holds(self):
        self.wda.app_switcher()
        steps = self.mock.pointer_actions()[-1]["actions"]
        self.assertEqual([s["type"] for s in steps], ["pointerMove", "pointerDown", "pointerMove", "pause", "pointerUp"])
        self.assertEqual(steps[0]["y"], 842)  # from the bottom edge of 390x844
        self.assertFalse(self.mock.find("POST", "/wda/performIoHidEvent"))

    def test_app_switcher_home_button_double_presses_home(self):
        self.mock.size = (375, 667)  # iPhone SE / 8
        self.assertTrue(self.wda.has_home_button())
        self.wda.app_switcher()
        hid = self.mock.find("POST", "/wda/performIoHidEvent")
        self.assertEqual([body for _, _, body in hid], [{"page": 0x0C, "usage": 0x40, "duration": 0.005}] * 2)
        self.assertFalse(self.mock.pointer_actions())  # no swipe: it would open Control Center

    def test_app_switcher_home_button_without_hid_support(self):
        self.mock.size = (414, 736)  # iPhone 8 Plus
        self.mock.fail["/wda/performIoHidEvent"] = (404, "unknown command")
        self.wda.app_switcher()
        self.assertEqual(len(self.mock.find("POST", "/wda/performIoHidEvent")), 1)
        presses = self.mock.find("POST", "/wda/pressButton")
        self.assertEqual([body for _, _, body in presses], [{"name": "home"}] * 2)
        self.assertEqual(self.mock.sessions, 1)  # "unknown command" is not a lost session

    def test_has_home_button(self):
        for size, expected in (((390, 844), False), ((844, 390), False), ((320, 568), True), ((667, 375), True)):
            self.mock.size = size
            self.wda.window_size(refresh=True)
            self.assertEqual(self.wda.has_home_button(), expected, size)

    def test_type_text(self):
        self.wda.type_text("hi\b\n")
        method, path, body = self.mock.find("POST", "/wda/keys")[-1]
        self.assertEqual(path, "/session/S1/wda/keys")
        self.assertEqual(body, {"value": ["h", "i", "\b", "\n"]})

    def test_home_needs_no_session(self):
        self.wda.home()
        self.assertEqual(self.mock.snapshot(), [("POST", "/wda/homescreen", {})])

    def test_press_button(self):
        self.wda.press_button("volumeUp")
        method, path, body = self.mock.find("POST", "/wda/pressButton")[-1]
        self.assertEqual((path, body), ("/session/S1/wda/pressButton", {"name": "volumeUp"}))

    def test_system_gestures(self):
        def moves():
            m = [s for s in self.mock.pointer_actions()[-1]["actions"] if s["type"] == "pointerMove"]
            return (m[0]["x"], m[0]["y"]), (m[1]["x"], m[1]["y"])

        self.wda.back()  # 390 x 844 pt, Face ID shape
        self.assertEqual(moves(), ((1, 422), (292, 422)))
        self.wda.notification_center()
        self.assertEqual(moves(), ((98, 1), (98, 506)))
        self.wda.control_center()  # top-right corner on Face ID iPhones
        self.assertEqual(moves(), ((351, 1), (351, 464)))
        with mock.patch.object(wda_module.time, "sleep"):
            self.wda.spotlight()
        self.assertTrue(self.mock.find("POST", "/wda/homescreen"))
        self.assertEqual(moves(), ((195, 253), (195, 523)))
        self.wda.lock()
        self.assertTrue(self.mock.find("POST", "/wda/lock"))

    def test_spotlight_from_a_landscape_app_uses_the_portrait_home_screen(self):
        self.mock.size = (844, 390)
        self.wda.window_size()  # cached while the app was landscape

        def home_rotates(_):
            self.mock.size = (390, 844)

        with mock.patch.object(wda_module.time, "sleep", side_effect=home_rotates):
            self.wda.spotlight()
        m = [s for s in self.mock.pointer_actions()[-1]["actions"] if s["type"] == "pointerMove"]
        self.assertEqual((m[0]["x"], m[0]["y"]), (195, 253))

    def test_long_text_gets_a_longer_timeout(self):
        with mock.patch.object(self.wda, "_session") as session:
            self.wda.type_text("a" * 2000)
            self.wda.type_text("hi")
        long_, short = (c.kwargs["timeout"] for c in session.call_args_list)
        self.assertGreaterEqual(long_, 2000 / 60)
        self.assertAlmostEqual(short, self.wda.timeout, delta=0.1)

    def test_control_center_on_home_button_iphones(self):
        self.mock.size = (375, 667)
        self.wda.control_center()  # swipe up from the bottom edge
        steps = [s for s in self.mock.pointer_actions()[-1]["actions"] if s["type"] == "pointerMove"]
        self.assertEqual((steps[0]["y"], steps[1]["y"]), (666, 300))

    def test_session_recreated_after_invalid_session(self):
        self.wda.tap(1, 1)
        self.mock.expire_next = True
        self.wda.tap(2, 2)
        self.assertEqual(self.wda.session_id, "S2")
        self.assertEqual(self.mock.sessions, 2)
        paths = [p for _, p, _ in self.mock.snapshot()]
        i = paths.index("/session/S1/actions", paths.index("/session/S1/actions") + 1)  # the rejected one
        self.assertEqual(paths[i + 1], "/session")
        self.assertEqual(paths[-1], "/session/S2/actions")
        self.assertEqual(self.mock.pointer_actions()[-1]["actions"][0]["x"], 2)

    def test_other_errors_are_not_retried(self):
        self.wda.new_session()
        self.mock.fail["/wda/keys"] = (500, "unknown error")
        with self.assertRaises(WDAError) as cm:
            self.wda.type_text("x")
        self.assertEqual(cm.exception.status, 500)
        self.assertEqual(cm.exception.error, "unknown error")
        self.assertFalse(cm.exception.invalid_session)
        self.assertEqual(self.mock.sessions, 1)

    def test_keep_alive_and_stale_connection_retry(self):
        self.wda.status()
        self.wda.status()
        self.wda.home()
        self.assertEqual(len(self.mock.client_ports), 1)  # one connection for all requests
        self.mock.drop_next = True  # the server drops the idle connection
        self.assertTrue(self.wda.status()["ready"])  # retried on a fresh connection
        self.assertEqual(len(self.mock.client_ports), 2)

    def test_a_lost_answer_does_not_repeat_a_tap(self):
        self.wda.status()
        self.mock.drop_next = True  # it got the request, and the answer is lost
        before = len(self.mock.client_ports)
        with self.assertRaises(WDAError):
            self.wda._request("POST", "/wda/homescreen")
        self.assertEqual(len(self.mock.client_ports), before)  # not asked again on another connection
        self.wda.home()  # the next one works

    def test_a_tap_works_after_the_idle_connection_was_closed(self):
        self.wda.status()
        with self.mock.lock:
            self.mock.close_after = True
        self.wda.status()
        time.sleep(0.2)
        self.wda._request("POST", "/wda/homescreen")
        self.assertEqual([r[1] for r in self.mock.requests].count("/wda/homescreen"), 1)

    def test_unreachable_raises_wda_error(self):
        with WDA(f"http://127.0.0.1:{closed_port()}", timeout=3) as wda:
            with self.assertRaises(WDAError):
                wda.status()

    def test_wda_ready_ignores_system_proxy(self):
        bogus = "http://127.0.0.1:9"
        with mock.patch.dict(os.environ, {"HTTP_PROXY": bogus, "http_proxy": bogus, "NO_PROXY": "", "no_proxy": ""}):
            self.assertTrue(usb.wda_ready(self.mock.url))

    def test_wda_ready_rejects_non_wda_answers(self):
        self.mock.status_value = None
        self.assertFalse(usb.wda_ready(self.mock.url))
        self.mock.status_value = {"ready": False}
        self.assertFalse(usb.wda_ready(self.mock.url))


# ---------------------------------------------------------------------- USB helpers
def _zip_bytes(entries):
    """entries: (name, data or None for a directory, unix mode or None)"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data, mode in entries:
            zi = zipfile.ZipInfo(name, (2024, 1, 2, 3, 4, 6))
            if mode is not None:
                zi.create_system = 3
                zi.external_attr = mode << 16
            z.writestr(zi, b"" if data is None else data)
    return buf.getvalue()


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class UsbTests(unittest.TestCase):
    APP = "build/Release-iphoneos/WebDriverAgentRunner-Runner.app/"

    def download(self, data, dest):
        seen = []

        def fake_urlopen(req, timeout=None):
            seen.append(getattr(req, "full_url", req))
            return FakeResponse(data)

        with mock.patch("urllib.request.urlopen", fake_urlopen), \
                mock.patch.object(usb, "WDA_SHA256", hashlib.sha256(data).hexdigest()):
            path = usb.download_wda_ipa(dest, progress=lambda m: None)
        self.assertEqual(seen, [usb.WDA_RELEASE_URL])
        return path

    def test_download_wda_ipa_repackages_app(self):
        app = self.APP
        data = _zip_bytes([
            ("build/", None, None),
            (app, None, 0o40755),
            (app + "Info.plist", b"<plist/>", 0o100644),
            (app + "WebDriverAgentRunner-Runner", b"\xcf\xfa\xed\xfe binary", 0o100755),
            (app + "PlugIns/WebDriverAgentRunner.xctest/Info.plist", b"<xctest/>", 0o100644),
            (app + ".DS_Store", b"junk", None),
            ("build/README.txt", b"not part of the app", None),
            ("__MACOSX/" + app + "._Info.plist", b"resource fork", None),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out" / "WebDriverAgentRunner.ipa"
            path = self.download(data, dest)
            self.assertEqual(path, dest)
            self.assertEqual(sorted(p.name for p in dest.parent.iterdir()), ["WebDriverAgentRunner.ipa"])
            with zipfile.ZipFile(path) as ipa:
                names = sorted(ipa.namelist())
                self.assertEqual(names, [
                    "Payload/WebDriverAgentRunner-Runner.app/Info.plist",
                    "Payload/WebDriverAgentRunner-Runner.app/PlugIns/WebDriverAgentRunner.xctest/Info.plist",
                    "Payload/WebDriverAgentRunner-Runner.app/WebDriverAgentRunner-Runner",
                ])
                exe = ipa.getinfo("Payload/WebDriverAgentRunner-Runner.app/WebDriverAgentRunner-Runner")
                self.assertEqual(ipa.read(exe), b"\xcf\xfa\xed\xfe binary")
                self.assertEqual(exe.create_system, 3)
                self.assertEqual((exe.external_attr >> 16) & 0o777, 0o755)  # still executable

    def test_download_without_app_bundle_fails(self):
        data = _zip_bytes([("readme.txt", b"hello", None)])
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "WDA.ipa"
            with self.assertRaises(usb.UsbError):
                self.download(data, dest)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_a_download_that_was_changed_is_not_used(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("urllib.request.urlopen", lambda *a, **k: FakeResponse(_zip_bytes([(self.APP + "x", b"", None)]))):
            with self.assertRaisesRegex(usb.UsbError, "not the file"):
                usb.download_wda_ipa(Path(tmp) / "WDA.ipa", progress=lambda m: None)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_children_never_use_pythonw(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("python.exe", "pythonw.exe"):
                (Path(tmp) / name).write_bytes(b"")
            with mock.patch.object(sys, "executable", str(Path(tmp) / "pythonw.exe")):
                self.assertEqual(usb._python(), str(Path(tmp) / "python.exe"))

    def test_list_devices(self):
        with mock.patch.object(usb, "usbmuxd_reachable", return_value=False):
            with self.assertRaises(usb.UsbError) as cm:
                usb.list_devices()
            self.assertEqual(str(cm.exception), usb.MSG_NO_USBMUXD)
        err = "2026-11-08 18:38:07 PC __main__[1] ERROR Failed to connect to usbmuxd socket. Make sure it's running.\n"
        with mock.patch.object(usb, "usbmuxd_reachable", return_value=True), \
                mock.patch.object(usb, "pmd3", return_value=(1, "", err)):
            with self.assertRaises(usb.UsbError) as cm:
                usb.list_devices()
            self.assertEqual(str(cm.exception), usb.MSG_NO_USBMUXD)
        dev = {"Identifier": "00008110-AAAA", "DeviceName": "Test iPhone", "ProductVersion": "17.5.1"}
        with mock.patch.object(usb, "usbmuxd_reachable", return_value=True), \
                mock.patch.object(usb, "pmd3", return_value=(0, json.dumps([dev], indent=4), "")):
            self.assertEqual(usb.list_devices(), [dev])

    def test_list_devices_untrusted(self):
        def fake(*args, timeout=60, cancel=None):
            if "--simple" in args:
                return 0, json.dumps(["00008110-AAAA"]), ""
            return 1, "", "ERROR LockdownError: something the hints do not know\n"

        with mock.patch.object(usb, "usbmuxd_reachable", return_value=True), mock.patch.object(usb, "pmd3", fake):
            with self.assertRaises(usb.UsbError) as cm:
                usb.list_devices()
            self.assertEqual(str(cm.exception), usb.MSG_NOT_TRUSTED)

    def test_find_wda_bundle(self):
        apps = {
            "com.example.notes": {"CFBundleName": "Notes"},
            "com.example.WebDriverAgentRunner": {"CFBundleName": "WebDriverAgentRunner"},
            "com.example.WebDriverAgentRunner.xctrunner": {"CFBundleName": "WebDriverAgentRunner-Runner"},
        }
        with mock.patch.object(usb, "pmd3", return_value=(0, json.dumps(apps), "")) as pm:
            self.assertEqual(usb.find_wda_bundle("UDID1"), "com.example.WebDriverAgentRunner.xctrunner")
            self.assertEqual(pm.call_args[0], ("apps", "list", "--type", "User", "--udid", "UDID1"))
        renamed = {"io.sideloaded.abc": {"CFBundleExecutable": "WebDriverAgentRunner-Runner"}}
        with mock.patch.object(usb, "pmd3", return_value=(0, json.dumps(renamed), "")):
            self.assertEqual(usb.find_wda_bundle("UDID1"), "io.sideloaded.abc")
        with mock.patch.object(usb, "pmd3", return_value=(0, json.dumps({"com.example.notes": {}}), "")):
            self.assertIsNone(usb.find_wda_bundle("UDID1"))

    def test_explain(self):
        self.assertEqual(usb.explain("x ERROR Failed to connect to usbmuxd socket. Make sure it's running."),
                         usb.MSG_NO_USBMUXD)
        self.assertEqual(usb.explain("x ERROR Waiting for the user to answer the Trust dialog on the device."),
                         usb.MSG_NOT_TRUSTED)
        self.assertEqual(usb.explain("x ERROR Developer Mode is disabled. You can try ..."), usb.MSG_DEV_MODE)
        self.assertEqual(usb.explain("ERROR ... its profile has not been explicitly trusted by the user"),
                         usb.MSG_UNTRUSTED_DEV)
        self.assertIsNone(usb.explain("x INFO Trying again over a no-root userspace tunnel (tunneld)"))
        self.assertIsNone(usb.explain(""))

    def _bring_up(self, version):
        calls, spawned = [], []

        def fake_pmd3(*args, timeout=60, cancel=None):
            calls.append(list(args))
            if args[:2] == ("usbmux", "list"):
                dev = {"Identifier": "UDID1", "DeviceName": "Test iPhone", "ProductVersion": version}
                return 0, json.dumps([dev]), ""
            if args[0] == "amfi":
                return 0, "true\n", ""
            if args[0] == "apps":
                return 0, json.dumps({"com.facebook.WebDriverAgentRunner.xctrunner": {}}), ""
            return 0, "", ""

        def fake_spawn(session, name, args):
            spawned.append((name, list(args)))

        with mock.patch.object(usb, "pmd3", fake_pmd3), \
                mock.patch.object(usb, "usbmuxd_reachable", return_value=True), \
                mock.patch.object(usb, "free_port", return_value=18100), \
                mock.patch.object(usb, "wda_ready", side_effect=lambda url, timeout=2.0: url is not None), \
                mock.patch.object(usb.UsbSession, "_spawn", fake_spawn):
            session = usb.UsbSession()
            url = session.bring_up()
        return url, calls, spawned

    def test_bring_up_command_lines(self):
        for version, userspace, dev_mode in (("17.5.1", True, True), ("17.2", False, True), ("15.8", False, False)):
            url, calls, spawned = self._bring_up(version)
            self.assertEqual(url, "http://127.0.0.1:18100")
            self.assertEqual([c[0] for c in calls], ["usbmux"] + (["amfi"] if dev_mode else []) + ["mounter", "apps"])
            self.assertIn(["mounter", "auto-mount", "--udid", "UDID1"], calls)
            runner = ["developer", "dvt", "xcuitest", "com.facebook.WebDriverAgentRunner.xctrunner", "--udid", "UDID1"]
            self.assertEqual(spawned, [
                ("wda_runner", runner + (["--userspace"] if userspace else [])),
                ("wda_forward", ["usbmux", "forward", "18100", "8100", "--udid", "UDID1"]),
            ])

    def test_close_cancels_bring_up(self):
        def slow_pmd3(*args, timeout=60, cancel=None):
            if cancel.wait(10):
                raise usb.Cancelled()
            return 0, "[]", ""

        session = usb.UsbSession()
        result = []
        with mock.patch.object(usb, "pmd3", slow_pmd3), mock.patch.object(usb, "usbmuxd_reachable", return_value=True):
            t = threading.Thread(target=lambda: result.append(self._catch(session.bring_up)))
            t.start()
            time.sleep(0.2)
            session.close()
            t.join(3)
        self.assertFalse(t.is_alive())
        self.assertIsInstance(result[0], usb.Cancelled)
        with self.assertRaises(usb.Cancelled):
            session._spawn("x", ["--help"])  # nothing can be started after close()

    @staticmethod
    def _catch(fn):
        try:
            return fn()
        except Exception as e:
            return e

    @unittest.skipUnless(sys.platform == "win32", "Windows job objects")
    def test_children_are_tied_to_a_kill_on_close_job(self):
        import ctypes
        from ctypes import wintypes

        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"],
                             creationflags=usb.NO_WINDOW)
        try:
            usb._tie_to_job(p)
            self.assertIsNotNone(usb._job)
            k32 = ctypes.WinDLL("kernel32")
            k32.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
            result = wintypes.BOOL()
            self.assertTrue(k32.IsProcessInJob(int(p._handle), usb._job, ctypes.byref(result)))
            self.assertTrue(result.value)
        finally:
            p.kill()
            p.wait()

    @unittest.skipUnless(importlib.util.find_spec("pymobiledevice3"), "pymobiledevice3 not installed")
    def test_command_lines_match_installed_pymobiledevice3(self):
        """Every command we run must parse: pymobiledevice3 rejects unknown options (exit 2)
        before it handles --help (exit 0)."""
        _, calls, spawned = self._bring_up("17.5.1")
        commands = calls + [args for _, args in spawned] + [
            ["usbmux", "list", "--usb", "--simple"],
            ["amfi", "reveal-developer-mode", "--udid", "UDID1"],
        ]
        procs = [
            (args, subprocess.Popen([usb._python(), "-m", "pymobiledevice3", *args, "--help"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    creationflags=usb.NO_WINDOW, env=usb._child_env()))
            for args in commands
        ]
        for args, p in procs:
            _, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, f"pymobiledevice3 {' '.join(args)}: {err.decode(errors='replace')[-400:]}")


# ---------------------------------------------------------------------- command line
def source(count, last="Loading"):
    rows = "".join(f'<XCUIElementTypeCell label="Row {i}" x="0" y="{i}" width="9" height="9"/>' for i in range(count))
    return f'<A>{rows}<XCUIElementTypeButton label="{last}" x="0" y="0" width="9" height="9"/></A>'


class WebDriverAgentTest(unittest.TestCase):
    def setUp(self):
        self.s = backend.WdaBackendSession("U")
        self.s._wda = mock.Mock(lost=False, base="http://127.0.0.1:1")

    def screen(self, xml):
        self.s._wda._request.return_value = {"value": xml}

    def test_a_button_far_down_has_not_disappeared(self):
        self.screen(source(250))
        self.assertTrue(self.s.wait_for(text="Loading")["ok"])
        for xml in (source(250), "<broken", ""):
            self.screen(xml)
            with self.assertRaises(WDAError):
                self.s.wait_for(text="Loading", state="disappeared", timeout=0.5)
        self.screen(source(250, "Done"))
        self.assertTrue(self.s.wait_for(text="Loading", state="disappeared")["ok"])
        self.assertEqual(self.s.list_elements(limit=9).truncated, "limit")
        self.assertIsNone(self.s.list_elements(limit=251).truncated)

    def test_it_connects_again_after_webdriveragent_has_ended(self):
        old = self.s._wda
        with mock.patch.object(usb, "wda_ready", return_value=True) as ready:
            self.s.connect()
            self.assertFalse(ready.called)  # all is well: nothing is asked
            old.lost = True
            self.s.connect()  # it answers again
        self.assertIs(self.s._wda, old)
        with mock.patch.object(usb, "wda_ready", return_value=False), \
                mock.patch.object(usb, "list_devices", return_value=[{"Identifier": "U"}]), \
                mock.patch.object(usb, "UsbSession") as session, mock.patch.object(backend, "WDA") as new:
            session.return_value.udid, session.return_value.device = "U", {}
            self.s.connect()
            self.assertIs(self.s._wda, new.return_value)
            new.return_value.lost = False
            session.return_value.check.side_effect = usb.UsbError("WebDriverAgent stopped")  # its process has ended
            self.s.connect()
            self.assertEqual(session.call_count, 2)
        old.close.assert_called_once()


class CliTests(unittest.TestCase):
    def setUp(self):
        self.mock = MockWDA()

    def tearDown(self):
        self.mock.close()

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        text = out.getvalue()
        text.encode("ascii")  # console output stays ASCII
        return code, text

    def test_debug_commands(self):
        code, out = self.run_cli("tap", "10", "20.4", "--url", self.mock.url)
        self.assertEqual(code, 0, out)
        self.assertIn("[OK]", out)
        steps = self.mock.pointer_actions()[-1]["actions"]
        self.assertEqual((steps[0]["x"], steps[0]["y"]), (10, 20))
        code, out = self.run_cli("type", "ab\\n", "--url", self.mock.url)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.mock.typed(), "ab\n")
        code, out = self.run_cli("home", "--url", self.mock.url)
        self.assertEqual(code, 0, out)
        self.assertTrue(self.mock.find("POST", "/wda/homescreen"))

    def test_debug_command_without_wda(self):
        code, out = self.run_cli("home", "--url", f"http://127.0.0.1:{closed_port()}")
        self.assertEqual(code, 1)
        self.assertIn("[FAIL]", out)

    def test_doctor_without_usbmuxd(self):
        with mock.patch.object(usb, "usbmuxd_reachable", return_value=False), \
                mock.patch.object(cli, "DEFAULT_URL", self.mock.url):
            code, out = self.run_cli("doctor")
        self.assertEqual(code, 1)
        self.assertIn("[OK]   pymobiledevice3", out)
        self.assertIn("[FAIL] Apple's USB service", out)
        self.assertIn("Apple Devices", out)
        self.assertIn(f"[OK]   WebDriverAgent answers at {self.mock.url} (iPhone Wi-Fi address 10.0.0.2)", out)

    def test_doctor_all_good(self):
        dev = {"Identifier": "UDID1", "DeviceName": "Test iPhone", "ProductVersion": "17.5.1", "ProductType": "iPhone15,2"}
        with mock.patch.object(usb, "usbmuxd_reachable", return_value=True), \
                mock.patch.object(usb, "list_devices", return_value=[dev]), \
                mock.patch.object(usb, "developer_mode_enabled", return_value=True), \
                mock.patch.object(usb, "find_wda_bundle", return_value="com.facebook.WebDriverAgentRunner.xctrunner"), \
                mock.patch.object(cli, "DEFAULT_URL", self.mock.url):
            code, out = self.run_cli("doctor")
        self.assertEqual(code, 0, out)
        self.assertIn("Test iPhone (iPhone15,2), iOS 17.5.1, UDID UDID1", out)
        self.assertIn("Developer Mode is on", out)
        self.assertIn("com.facebook.WebDriverAgentRunner.xctrunner", out)
        self.assertNotIn("[FAIL]", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
