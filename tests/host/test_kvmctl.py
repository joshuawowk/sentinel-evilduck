#!/usr/bin/env python3
"""Host test for tools/kvmctl.py against tools/kvm_mock.py: python3 tests/host/test_kvmctl.py

Starts the mock on a free port, runs every kvmctl subcommand as a real process and compares what
the mock received (its /mock/events list, the same messages it prints on stdout, in order) with
what the protocol says should have been sent. Takes about 40 s: some checks wait for the mock's
liveness timers and its 5 s restart outage. No Tab5 is involved.
"""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "..", "..", "tools")
KVMCTL = os.path.join(TOOLS, "kvmctl.py")
MOCK = os.path.join(TOOLS, "kvm_mock.py")
PASSWORD = "test1234"
RELEASE = {"t": "release"}

sys.path.insert(0, TOOLS)
import kvmctl  # noqa: E402  (its pure helpers are tested directly)


class Mock:
    """tools/kvm_mock.py as a child process on a free port."""

    def __init__(self, fps):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        # --ffmpeg /nonexistent: skip the H.264 encode, it is not needed here and takes seconds.
        # stdout is the input log; it goes to a file so that nothing can fill an unread pipe.
        self.out = open(os.devnull, "w")
        self.proc = subprocess.Popen([sys.executable, MOCK, "--port", str(self.port), "--fps", str(fps),
                                      "--ffmpeg", "/nonexistent"], stdout=self.out, stderr=subprocess.DEVNULL)
        self.host = f"127.0.0.1:{self.port}"
        for _ in range(100):
            try:
                self.events()
                return
            except OSError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("the mock did not start")

    def call(self, method, path, body=None, cookie=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json"}
        if cookie:
            h["Cookie"] = cookie
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, r.getheader("Set-Cookie"), data

    def events(self):
        return json.loads(self.call("GET", "/mock/events")[2])

    def clear(self):
        self.call("POST", "/mock/clear")

    def login(self, password=PASSWORD):
        status, cookie, _ = self.call("POST", "/api/login", {"password": password})
        return status, (cookie or "").split(";")[0]

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.out.close()


def hexsteps(steps):
    return "".join(f"{u:02x}{m:02x}" for u, m in steps)


class KvmctlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 0.5 fps: a new test card every 2 s, so wait-change has a change and then a still period.
        cls.mock = Mock(0.5)

    @classmethod
    def tearDownClass(cls):
        cls.mock.stop()

    def setUp(self):
        self.mock.clear()

    def run_ctl(self, *args, mock=None, password=PASSWORD, stdin=None, rc=0, env=None):
        mock = mock or self.mock
        e = dict(os.environ, SKVM_HOST=mock.host, SKVM_PASSWORD=password, **(env or {}))
        r = subprocess.run([sys.executable, KVMCTL, *args], capture_output=True, text=True, env=e,
                           input=stdin, timeout=120)
        self.assertEqual(r.returncode, rc, f"kvmctl {args}: stdout {r.stdout!r} stderr {r.stderr!r}")
        self.assertNotIn(password, r.stdout + r.stderr, "the password was printed")
        return r

    def sent(self, mock=None):
        """The input messages the mock got, without the release every command ends with."""
        ev = (mock or self.mock).events()["events"]
        self.assertTrue(ev and ev[-1] == RELEASE, f"the last message is not a release: {ev}")
        return ev[:-1]

    # -- pure helpers --------------------------------------------------------
    def test_key_names_follow_the_firmware(self):
        self.assertEqual(kvmctl.parse_combo("ctrl+alt+del"), [0xE0, 0xE2, 0x4C])
        self.assertEqual(kvmctl.parse_combo("Shift+Tab"), [0xE1, 0x2B])
        self.assertEqual(kvmctl.parse_combo("f2"), [0x3B])
        self.assertEqual(kvmctl.parse_combo("f24"), [0x73])
        self.assertEqual(kvmctl.parse_combo("shift++"), [0xE1, 0x2E])   # "+" is the Equal key, as in hk_ascii
        self.assertEqual(kvmctl.parse_combo("0x28"), [0x28])
        self.assertEqual(kvmctl.parse_combo("a"), [0x04])
        self.assertEqual(kvmctl.parse_combo("5"), [0x22])
        self.assertEqual(kvmctl.parse_combo("0"), [0x27])
        for bad in ("nosuch", "ctrl++alt", "f25", "256", ""):
            with self.assertRaises(kvmctl.KvmError, msg=bad):
                kvmctl.parse_combo(bad)

    def test_usb_warnings(self):
        self.assertEqual(kvmctl.usb_warnings({"mode": "hid", "attached": True, "suspended": False}), ([], False))
        w, blocking = kvmctl.usb_warnings({"mode": "console", "attached": True})
        self.assertTrue(blocking and "not in HID mode" in w[0])
        w, blocking = kvmctl.usb_warnings({"mode": "hid", "attached": False})
        self.assertTrue(blocking and "usb.attached=false" in w[0])
        w, blocking = kvmctl.usb_warnings({"mode": "hid", "attached": True, "suspended": True})
        self.assertTrue(not blocking and "asleep" in w[0])

    def test_pixel_conversion(self):
        self.assertEqual(kvmctl.px_to_abs(0, 1920), 9)
        self.assertEqual(kvmctl.px_to_abs(1919, 1920), 32758)
        self.assertEqual(kvmctl.norm_to_abs(0.5), 16384)    # round(0.5 * 32767), as the web client does
        self.assertEqual(kvmctl.base_url("kvm.local"), "http://kvm.local")
        self.assertEqual(kvmctl.base_url("http://10.0.0.5:8080/"), "http://10.0.0.5:8080")

    # -- commands ------------------------------------------------------------
    def test_status(self):
        r = self.run_ctl("status")
        self.assertIn("video: test 1280x720", r.stdout)
        self.assertIn("target attached yes", r.stdout)
        d = json.loads(self.run_ctl("status", "--json").stdout)
        self.assertEqual(d["usb"]["mode"], "hid")
        self.assertEqual(d["video"]["w"], 1280)
        # --host after the command works too
        r = self.run_ctl("status", "--host", self.mock.host, "--password", PASSWORD, "--json")
        self.assertEqual(json.loads(r.stdout)["video"]["h"], 720)

    def test_shot(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "shot.jpg")
            r = self.run_ctl("shot", path)
            with open(path, "rb") as f:
                data = f.read()
            self.assertEqual(data[:2], b"\xff\xd8")
            self.assertIn(f"1280x720, {len(data)} bytes", r.stdout)
            self.assertIn("frame age: not reported", r.stdout)
            self.assertEqual(os.listdir(d), ["shot.jpg"])

    def test_type_us(self):
        r = self.run_ctl("type", "Hello, KVM!\r\nline 2\tx")
        self.assertEqual(self.sent(), [{"t": "type", "s": "Hello, KVM!\nline 2\tx"}])
        self.assertIn("typed 20 of 20", r.stdout)

    def test_type_reports_skipped_characters(self):
        r = self.run_ctl("type", "caf\u00e9 \u4e2d")
        self.assertEqual(self.sent(), [{"t": "type", "s": "caf "}])
        self.assertIn("skipped 2 characters", r.stderr)
        self.assertIn("typed 4 of 6", r.stdout)

    def test_type_stdin_and_chunks(self):
        self.run_ctl("type", "-", "--no-wait", stdin="a" * 5000 + "\n")   # one trailing line break is dropped
        self.assertEqual(self.sent(), [{"t": "type", "s": "a" * 4096}, {"t": "type", "s": "a" * 904}])

    @unittest.skipUnless(shutil.which("node"), "node is needed to run the web client's layout function")
    def test_type_layout(self):
        text = "Hz?\u20ac"
        ref = subprocess.run([sys.executable, os.path.join(TOOLS, "check_layouts.py"), "--steps", "de", text],
                             capture_output=True, text=True)
        if ref.returncode:
            self.skipTest("tools/check_layouts.py does not run here: " + ref.stderr.strip())
        want = hexsteps(json.loads(ref.stdout))
        self.assertEqual(want, "0b021c002d020840")
        r = self.run_ctl("type", text, "--layout", "de")
        self.assertEqual(self.sent(), [{"t": "keys", "k": want}])
        self.assertIn("layout de", r.stdout)
        self.mock.clear()
        r = self.run_ctl("type", "a\u4e2db", "--layout", "de")      # a character no key types
        self.assertEqual(self.sent(), [{"t": "keys", "k": "0400" "0500"}])
        self.assertIn("skipped 1 character", r.stderr)
        self.assertEqual(self.mock.events()["events"][-1], RELEASE)
        self.mock.clear()
        r = self.run_ctl("type", "a", "--layout", "xx", rc=2)       # not silently US
        self.assertIn("unknown layout", r.stderr)
        self.assertEqual(self.mock.events()["events"], [])

    def test_key_combos_release_in_reverse(self):
        self.run_ctl("key", "ctrl+alt+del")
        down = lambda u, d: {"t": "key", "u": u, "d": d}  # noqa: E731
        self.assertEqual(self.sent(), [down(0xE0, True), down(0xE2, True), down(0x4C, True),
                                       down(0x4C, False), down(0xE2, False), down(0xE0, False)])
        self.mock.clear()
        self.run_ctl("key", "enter", "f2", "shift+tab")
        self.assertEqual(self.sent(), [down(0x28, True), down(0x28, False), down(0x3B, True), down(0x3B, False),
                                       down(0xE1, True), down(0x2B, True), down(0x2B, False), down(0xE1, False)])

    def test_interrupt_releases_and_logs_out(self):
        e = dict(os.environ, SKVM_HOST=self.mock.host, SKVM_PASSWORD=PASSWORD)
        p = subprocess.Popen([sys.executable, KVMCTL, "key", "shift", "--hold", "20000"], env=e,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(100):
                if self.mock.events()["events"]:
                    break
                time.sleep(0.1)
            self.assertEqual(self.mock.events()["events"], [{"t": "key", "u": 0xE1, "d": True}])
            p.terminate()
            out, errs = p.communicate(timeout=10)
        finally:
            if p.poll() is None:
                p.kill()
        self.assertEqual(p.returncode, 130, errs)
        self.assertEqual(self.mock.events()["events"], [{"t": "key", "u": 0xE1, "d": True}, RELEASE])
        self.assertEqual(json.loads(self.run_ctl("status", "--json").stdout)["clients"], 0)

    def test_key_unknown_name_sends_nothing(self):
        r = self.run_ctl("key", "ctrl+nosuch", rc=2)
        self.assertIn("unknown key 'nosuch'", r.stderr)
        self.assertEqual(self.mock.events()["events"], [])

    def test_key_hold_and_liveness(self):
        # 6.5 s is longer than the 5 s after which the KVM releases keys of a silent client.
        t0 = time.monotonic()
        self.run_ctl("key", "shift", "--hold", "6500")
        self.assertGreaterEqual(time.monotonic() - t0, 6.5)
        ev = self.mock.events()
        self.assertEqual(ev["internal"], [], "the KVM thought the client was silent")
        self.assertEqual(ev["events"][0], {"t": "key", "u": 0xE1, "d": True})
        self.assertEqual(ev["events"][1], {"t": "key", "u": 0xE1, "d": False})

    def test_pointer(self):
        a = lambda x, y, b=0, w=0, h=0: {"t": "abs", "x": x, "y": y, "b": b, "w": w, "h": h}  # noqa: E731
        # Pixels of the mock's 1280x720 frame (from the hello message). (100.5/1280, 200.5/720) * 32767
        self.run_ctl("click", "100", "200")
        self.assertEqual(self.sent(), [a(2573, 9125), a(2573, 9125, 1), a(2573, 9125, 0)])
        self.mock.clear()
        self.run_ctl("click", "960", "540", "--frame", "1920x1080", "--button", "right", "--double")
        x, y = kvmctl.px_to_abs(960, 1920), kvmctl.px_to_abs(540, 1080)
        self.assertEqual(self.sent(), [a(x, y), a(x, y, 2), a(x, y), a(x, y, 2), a(x, y)])
        self.mock.clear()
        self.run_ctl("click", "0.5", "1", "--norm", "--button", "middle")
        self.assertEqual(self.sent(), [a(16384, 32767), a(16384, 32767, 4), a(16384, 32767)])
        self.mock.clear()
        self.run_ctl("move", "0", "0", "--norm")
        self.assertEqual(self.sent(), [a(0, 0)])
        self.mock.clear()
        self.run_ctl("drag", "0", "0", "1", "1", "--norm", "--steps", "2")
        self.assertEqual(self.sent(), [a(0, 0), a(0, 0, 1), a(16383, 16383, 1), a(32767, 32767, 1), a(32767, 32767)])
        self.mock.clear()
        r = self.run_ctl("click", "1280", "10", rc=2)           # one past the last pixel
        self.assertIn("outside the 1280x720 frame", r.stderr)
        self.assertEqual(self.mock.events()["events"], [RELEASE])   # nothing but the final release
        r = self.run_ctl("click", "1.5", "0", "--norm", rc=2)
        self.assertIn("0..1", r.stderr)

    def test_scroll(self):
        rel = lambda w=0, h=0: {"t": "rel", "dx": 0, "dy": 0, "b": 0, "w": w, "h": h}  # noqa: E731
        self.run_ctl("scroll", "3")
        self.assertEqual(self.sent(), [rel(3)])
        self.mock.clear()
        self.run_ctl("scroll", "-300")
        self.assertEqual(self.sent(), [rel(-127), rel(-127), rel(-46)])
        self.mock.clear()
        self.run_ctl("scroll", "5", "--horizontal")
        self.assertEqual(self.sent(), [rel(0, 5)])

    def test_power_and_media(self):
        self.run_ctl("power", "wake")
        self.run_ctl("power", "sleep")
        r = self.run_ctl("power", "power", rc=2)
        self.assertIn("--yes", r.stderr)
        self.run_ctl("power", "power", "--yes")
        for w, u in (("mute", 226), ("volup", 233), ("voldown", 234), ("play", 205)):
            self.run_ctl("media", w)
        ev = [e for e in self.mock.events()["events"] if e != RELEASE]
        self.assertEqual(ev, [{"t": "system", "a": "wake"}, {"t": "system", "a": "sleep"},
                              {"t": "system", "a": "power"}] + [{"t": "consumer", "u": u} for u in (226, 233, 234, 205)])

    def test_wait_change_settles(self):
        r = self.run_ctl("wait-change", "--timeout", "15", "--settle", "1")
        self.assertIn("changed after", r.stdout)
        self.assertIn("settled after", r.stdout)
        self.assertIn("pixels", r.stdout)

    def test_wait_change_changes_but_never_settles(self):
        r = self.run_ctl("wait-change", "--timeout", "6", "--settle", "5", "--bytes", rc=1)
        self.assertIn("never stayed still", r.stderr)
        self.assertIn("JPEG bytes", r.stderr)

    def test_sessions_are_logged_out(self):
        # Eight sessions exist at a time and the ninth login ends the oldest. If kvmctl left its
        # sessions behind, the first one (this "browser") would be gone after ten commands.
        status, cookie = self.mock.login()
        self.assertEqual(status, 200)
        for _ in range(10):
            self.run_ctl("status", "--json")
        self.assertEqual(self.mock.call("GET", "/api/status", cookie=cookie)[0], 200)

    def test_wrong_password(self):
        r = self.run_ctl("status", password="wrongpw-xyz", rc=2)
        self.assertIn("wrong password", r.stderr)

    def test_missing_host_and_password(self):
        e = {k: v for k, v in os.environ.items() if not k.startswith("SKVM_")}
        r = subprocess.run([sys.executable, KVMCTL, "status"], capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 2)
        self.assertIn("SKVM_HOST", r.stderr)
        r = subprocess.run([sys.executable, KVMCTL, "--host", self.mock.host, "status"], capture_output=True,
                           text=True, env=e)
        self.assertEqual(r.returncode, 2)
        self.assertIn("SKVM_PASSWORD", r.stderr)

    def test_unreachable(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        r = subprocess.run([sys.executable, KVMCTL, "--host", f"127.0.0.1:{port}", "status"],
                           capture_output=True, text=True, env=dict(os.environ, SKVM_PASSWORD=PASSWORD))
        self.assertEqual(r.returncode, 2)
        self.assertIn("cannot reach the KVM", r.stderr)


class SeparateMockTest(unittest.TestCase):
    """Checks that need a mock of their own: a lockout, a restart outage, a picture that never moves."""

    def test_lockout(self):
        m = Mock(0.5)
        try:
            e = dict(os.environ, SKVM_HOST=m.host, SKVM_PASSWORD="wrongpw-xyz")
            for _ in range(5):
                r = subprocess.run([sys.executable, KVMCTL, "status"], capture_output=True, text=True, env=e)
                self.assertEqual(r.returncode, 2)
                self.assertIn("wrong password", r.stderr)
            r = subprocess.run([sys.executable, KVMCTL, "status"], capture_output=True, text=True, env=e)
            self.assertEqual(r.returncode, 2)
            self.assertIn("too many login attempts", r.stderr)
            self.assertIn("do not retry", r.stderr)
        finally:
            m.stop()

    def test_console_mode_warns_on_every_input_command(self):
        m = Mock(0.5)
        try:
            _, cookie = m.login()
            self.assertEqual(m.call("POST", "/api/action", {"a": "usb_console"}, cookie)[0], 200)
            time.sleep(5.6)                     # the mock's restart outage is 5 s and forgets sessions
            e = dict(os.environ, SKVM_HOST=m.host, SKVM_PASSWORD=PASSWORD)
            for args in (["key", "a"], ["type", "hi"], ["click", "1", "1"], ["scroll", "1"], ["media", "mute"]):
                r = subprocess.run([sys.executable, KVMCTL, *args], capture_output=True, text=True, env=e)
                self.assertEqual(r.returncode, 3, f"{args}: {r.stderr}")
                self.assertIn("WARNING: USB-C is not in HID mode", r.stderr)
            self.assertIn("WARNING", subprocess.run([sys.executable, KVMCTL, "status"], capture_output=True,
                                                    text=True, env=e).stdout)
            _, cookie = m.login()
            m.call("POST", "/api/action", {"a": "usb_hid"}, cookie)
            r = subprocess.run([sys.executable, KVMCTL, "key", "a"], capture_output=True, text=True, env=e)
            self.assertEqual((r.returncode, r.stderr), (0, ""))
        finally:
            m.stop()

    def test_wait_change_times_out_on_a_still_picture(self):
        m = Mock(0.01)                          # the next test card comes after 100 s
        try:
            e = dict(os.environ, SKVM_HOST=m.host, SKVM_PASSWORD=PASSWORD)
            for extra in ([], ["--bytes"]):
                r = subprocess.run([sys.executable, KVMCTL, "wait-change", "--timeout", "2", *extra],
                                   capture_output=True, text=True, env=e)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("no change seen", r.stderr)
        finally:
            m.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
