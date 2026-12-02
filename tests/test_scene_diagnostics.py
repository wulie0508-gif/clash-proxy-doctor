"""Regression checks for region evidence, browser-path timing and read-only scene matrices."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _env as E
import _geo as G
import _shadow as shadow
import feel
import region


def cli(module, *argv):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", [module.__name__, *argv]), redirect_stderr(err), redirect_stdout(out):
        status = module.main()
    return status, out.getvalue(), err.getvalue()


class LocalTarget(BaseHTTPRequestHandler):
    def do_CONNECT(self):
        # Serve the single loopback test origin in this socket, without forwarding traffic.
        if self.path != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.flush()
        self.handle_one_request()

    def do_GET(self):
        self.send_response(204)
        self.end_headers()

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


@contextmanager
def local_target():
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalTarget) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


class EvidenceTests(unittest.TestCase):
    def test_subscription_boundaries_and_quoted_fields(self):
        text = """mixed-port: 7890
proxies: # exported
- type: http
  server: "example.invalid"
  name: 'JP, One'
  ws-opts:
    headers:
      server: nested.invalid
- {server: 192.0.2.42, name: "US, Two", skip-cert-verify: false}
proxy-groups:
- {name: group, server: other.invalid}
"""
        self.assertEqual(region.parse_proxy_servers(text), {"JP, One": "example.invalid", "US, Two": "192.0.2.42"})
        self.assertNotIn("proxy-groups", shadow.proxy_block(text))
        with self.assertRaises(ValueError):
            shadow.proxy_block("proxy-providers: {}")

    def test_mmdb_pointer_offsets(self):
        for width, offset in ((1, 17), (2, 2048), (3, 526336), (4, 700000)):
            with self.subTest(width=width):
                db = G.MMDB.__new__(G.MMDB)
                db.ptr_base = 0
                remainder = offset - (0, 2048, 526336, 0)[width - 1]
                pointer = bytes([0x20 | (width - 1) << 3]) + remainder.to_bytes(width, "big")
                db.buf = pointer.ljust(offset, b"\x00") + b"\x42JP"
                self.assertEqual(db._decode(0), ("JP", len(pointer)))

    def test_region_entry_and_observed_exit_are_separate(self):
        state = dict(E.DEFAULTS, profile=None)
        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "sub.yaml"
            sub.write_text("proxies:\n  - {name: JP-01, server: 192.0.2.3}\n", encoding="utf-8")
            with mock.patch.object(E, "settings", return_value=state), \
                 mock.patch.object(E, "measurement_controller", return_value=(False, "离线")), \
                 mock.patch.object(E, "egress", return_value=("系统路由", None, {"mode": "unverified"})), \
                 mock.patch.object(region, "trace_exit", return_value={"ip": "198.51.100.5", "loc": "SG", "colo": "SIN"}), \
                 mock.patch.object(G, "GeoDB") as factory:
                db = factory.return_value
                db.ready = True
                db.country_of.return_value = ("US", "美国")
                db.asn_of.return_value = (64500, "Example")
                status, stdout, _ = cli(region, "--config", str(sub), "--verify", "--trace", "--json")
        self.assertEqual(status, 0)
        data = json.loads(stdout)
        self.assertEqual(data["nodes"]["JP-01"]["iso"], "JP")
        self.assertEqual(data["entries"]["JP-01"]["country"], "US")
        self.assertEqual(data["trace"]["loc"], "SG")
        self.assertIsNone(data["current"])

    def test_mac_https_proxy_socks_pac_and_bypass(self):
        import _plat_mac as mac
        settings = "  HTTPEnable : 1\n  HTTPProxy : unused\n  HTTPSEnable : 1\n  HTTPSProxy : ::1\n  HTTPSPort : 8090"
        url = "https://example.invalid"
        with mock.patch("urllib.request.proxy_bypass_macosx_sysconf", return_value=False, create=True) as bypass, \
             mock.patch.object(mac, "command", return_value=settings) as read:
            self.assertEqual(mac.MacPlatform().measurement_proxy(url), "http://[::1]:8090")
            read.return_value = "  SOCKSEnable : 1\n  SOCKSProxy : localhost\n  SOCKSPort : 1080"
            self.assertEqual(mac.MacPlatform().measurement_proxy(url), "socks5h://localhost:1080")
            read.return_value = "  ProxyAutoConfigEnable : 1"
            with self.assertRaises(RuntimeError):
                mac.MacPlatform().measurement_proxy(url)
            bypass.return_value = True
            self.assertIsNone(mac.MacPlatform().measurement_proxy(url))

    def test_actual_tun_and_unknown_route(self):
        with mock.patch.object(E.PLAT, "measurement_proxy", return_value=None), \
             mock.patch.object(E, "tun_config", return_value={"enable": True}) as read:
            s = dict(E.DEFAULTS, tun="false")
            self.assertEqual(E.egress(s, "https://example.invalid", True)[2]["mode"], "tun")
            self.assertEqual(E.egress(s, "https://example.invalid", False)[2]["mode"], "unverified")
            read.assert_called_once()

    def test_error_pages_and_partial_transfers_do_not_pass(self):
        first = {"dns": .02, "tcp": .03, "tls": .08, "ttfb": .4, "code": "200", "completed": True}
        rows = [first, dict(first, code="403"), dict(first, completed=False), dict(first, ttfb=1.2)]
        with mock.patch.object(feel, "timed_probe", side_effect=rows), mock.patch.object(feel.time, "sleep"):
            got = feel.measure("local", None, 4)
        self.assertEqual((got["ok"], got["times"], got["jitter_ms"]), (2, 4, 400))
        self.assertEqual(got["http_codes"], {"200": 3, "403": 1})

    def test_current_timing_cli_uses_real_curl(self):
        with local_target() as port:
            url = f"http://127.0.0.1:{port}/health"
            with mock.patch.object(feel, "SCENES", [("base", "本地", url, (.2, .5, 1))]), \
                 mock.patch.object(E, "settings", return_value=dict(E.DEFAULTS)), \
                 mock.patch.object(E, "measurement_controller", return_value=(False, "离线")), \
                 mock.patch.object(E.PLAT, "measurement_proxy", return_value=None):
                status, stdout, _ = cli(feel, "--sites", "base", "--times", "1", "--json")
        self.assertEqual(status, 0)
        row, = json.loads(stdout)["results"]
        self.assertEqual((row["ok"], row["http_codes"]), (1, {"204": 1}))
        self.assertNotIn("jitter_ms", row)

    def test_authentication_failure_is_scoped_to_the_configured_endpoint(self):
        s = dict(E.DEFAULTS, secret="synthetic-test-only")
        with mock.patch.object(E, "ping_api", return_value=(False, "HTTP 401")) as read, \
             mock.patch.object(E, "discover_controller", side_effect=AssertionError):
            self.assertEqual(E.measurement_controller(s), (False, "HTTP 401"))
            read.assert_called_once_with(s)

    def test_matrix_returns_json_and_ranks_reliability_before_delay(self):
        nodes = ["JP-01", "US-02"]
        with mock.patch.object(E, "settings", return_value=dict(E.DEFAULTS)), \
             mock.patch.object(E, "measurement_controller", return_value=(True, "test")), \
             mock.patch.object(E, "pick_group", return_value="AI"), \
             mock.patch.object(E, "leaves", return_value=nodes), \
             mock.patch.object(E, "node_delay", side_effect=[5, None, 80, 80]):
            status, stdout, stderr = cli(feel, "--matrix", "--sites", "ai", "--times", "2", "--json")
        self.assertEqual(status, 0)
        table = json.loads(stdout)["table"]
        self.assertEqual((table["JP-01"]["ai_ok"], table["US-02"]["ai_ok"]), (1, 2))
        self.assertLess(stderr.index("US-02"), stderr.index("JP-01"))

    def test_unstarted_or_timed_out_core_cleans_up(self):
        block = "proxies:\n  - {name: Example, type: direct}\n"
        for failure in ("launch", "timeout"):
            with self.subTest(failure=failure):
                instance = shadow.ShadowCore("example", block, timeout=0)
                child = mock.Mock()
                child.poll.return_value = None
                with mock.patch.object(subprocess, "Popen", side_effect=FileNotFoundError() if failure == "launch" else None,
                                       return_value=child):
                    with self.assertRaises((OSError, RuntimeError)):
                        with instance:
                            self.fail("startup should fail")
                self.assertFalse(Path(instance.temp.name).exists())
                if failure == "timeout":
                    child.terminate.assert_called_once()
                    child.wait.assert_called_once()


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
                     and os.environ.get("DOCTOR_SCENES_ONLY") == "1", "disposable hosted Mac only")
class NativeSystemProxyTests(unittest.TestCase):
    def test_macos_curl_uses_the_active_service_and_restores_it(self):
        import _plat_mac as mac
        with local_target() as port:
            backend = mac.MacPlatform()
            previous = backend.sysproxy_snapshot()
            try:
                backend.sysproxy_set("127.0.0.1", port, True)
                url = "http://scene-test.example.invalid/check"
                for _ in range(25):
                    label, proxy, meta = E.egress(dict(E.DEFAULTS), url, False)
                    if proxy == f"http://127.0.0.1:{port}":
                        break
                    time.sleep(.2)
                self.assertEqual(meta["mode"], "sysproxy", label)
                self.assertEqual(proxy, f"http://127.0.0.1:{port}")
                self.assertEqual(backend.measurement_proxy("https://scene-test.example.invalid"), proxy)
                self.assertIsNone(backend.measurement_proxy("https://localhost"))
                self.assertEqual(feel.timed_probe(url, proxy)["code"], "204")
            finally:
                try:
                    backend.sysproxy_restore(previous)
                except RuntimeError:
                    restore = ("import json, sys; sys.path.insert(0, sys.argv[1]); import _plat_mac; "
                               "_plat_mac._restore_service(json.load(sys.stdin))")
                    subprocess.run(["sudo", "-n", sys.executable, "-B", "-c", restore,
                                    str(Path(E.__file__).parent)], input=json.dumps(previous),
                                   text=True, check=True, timeout=30)
            self.assertEqual(backend.sysproxy_snapshot()["raw"], previous["raw"])


@unittest.skipUnless(os.environ.get("MIHOMO_BIN"), "set MIHOMO_BIN to exercise a real core")
class NativeMatrixTests(unittest.TestCase):
    def test_live_and_independent_core_preserve_selection_and_clean_up(self):
        with local_target() as port, tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            body = ("proxies:\n"
                    f"  - {{name: JP-01, type: http, server: 127.0.0.1, port: {port}}}\n"
                    f"  - {{name: US-02, type: http, server: 127.0.0.1, port: {port}}}\n")
            cfg.write_text(body, encoding="utf-8")
            binary = os.environ["MIHOMO_BIN"]
            with shadow.ShadowCore(binary, body) as live:
                live_home = Path(live.temp.name)
                before = E.all_proxies(live.settings)["GLOBAL"]["now"]
                url = f"http://127.0.0.1:{port}/health"
                with mock.patch.object(feel, "SCENES", [("base", "本地", url, (.2, .5, 1))]):
                    for mode in ("live", "independent"):
                        with self.subTest(mode=mode), mock.patch.dict(os.environ, {
                            "CLASH_VERGE_DIR": tmp, "CLASH_API": live.settings["api"] if mode == "live" else "http://127.0.0.1:1",
                            "CLASH_SECRET": live.settings["secret"] if mode == "live" else ""}):
                            status, stdout, stderr = cli(feel, "--matrix", "--config", str(cfg), "--sites", "base",
                                                         "--times", "1", "--limit", "2", "--json")
                            self.assertEqual(status, 0, stderr)
                            data = json.loads(stdout)
                            self.assertEqual(data["source"], "实时控制器" if mode == "live" else "影子内核")
                            self.assertEqual(set(data["table"]), {"JP-01", "US-02"})
                            self.assertTrue(all(r["base_ok"] == 1 for r in data["table"].values()), data)
                            self.assertEqual(E.all_proxies(live.settings)["GLOBAL"]["now"], before)
            self.assertFalse(live_home.exists())
            self.assertIsNotNone(live.proc.poll())
