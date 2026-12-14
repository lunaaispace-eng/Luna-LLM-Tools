"""Rules 2 and 3 (Registry flags ssrf, arbitrary-file-read, path-traversal): the shared checks.

No network: socket.getaddrinfo is replaced, nothing is opened.
"""
import socket
import unittest
import urllib.request
from unittest import mock

import _comfy


def _gai(*addrs):
    def fake(host, port, *a, **k):
        return [(socket.AF_INET6 if ":" in x else socket.AF_INET, socket.SOCK_STREAM, 6, "", (x, port or 0)) for x in addrs]
    return fake


class PublicUrlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _comfy.load("luna_safe_io")

    def _check(self, url, *addrs, https_only=False):
        with mock.patch("socket.getaddrinfo", _gai(*addrs)):
            return self.m.check_public_url(url, https_only=https_only)

    def test_public_host_passes(self):
        self.assertEqual(self._check("https://cdn.example/a.png", "93.184.216.34"), "https://cdn.example/a.png")

    def test_refused_addresses(self):
        for addr in ("127.0.0.1", "10.0.0.5", "192.168.1.9", "172.16.0.1", "169.254.169.254", "0.0.0.0",
                     "224.0.0.1", "240.0.0.1", "100.64.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "ff02::1"):
            with self.subTest(addr=addr), self.assertRaises(RuntimeError):
                self._check("http://x.example/a", addr)

    def test_one_private_answer_refuses_the_host(self):
        with self.assertRaises(RuntimeError):
            self._check("http://x.example/a", "93.184.216.34", "10.0.0.1")

    def test_other_schemes_refused(self):
        for url in ("file:///C:/Windows/win.ini", "ftp://x.example/a", "data:text/plain,hi", "//x.example/a", "gopher://x/"):
            with self.subTest(url=url), self.assertRaises(RuntimeError):
                self._check(url, "93.184.216.34")

    def test_https_only(self):
        with self.assertRaises(RuntimeError):
            self._check("http://cdn.example/a", "93.184.216.34", https_only=True)

    def test_unresolvable_host_refused(self):
        with mock.patch("socket.getaddrinfo", side_effect=socket.gaierror("no")), self.assertRaises(RuntimeError):
            self.m.check_public_url("https://nope.invalid/a")

    def test_redirect_to_a_private_host_refused(self):
        handler = self.m.PublicRedirectHandler(https_only=False)
        req = urllib.request.Request("https://cdn.example/a")
        with mock.patch("socket.getaddrinfo", _gai("127.0.0.1")), self.assertRaises(RuntimeError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://localhost:8188/secret")

    def test_redirect_to_a_public_host_follows(self):
        handler = self.m.PublicRedirectHandler(https_only=False)
        req = urllib.request.Request("https://cdn.example/a")
        with mock.patch("socket.getaddrinfo", _gai("93.184.216.34")):
            new = handler.redirect_request(req, None, 302, "Found", {}, "https://other.example/b")
        self.assertEqual(new.full_url, "https://other.example/b")

    def test_open_public_checks_before_it_opens(self):
        req = urllib.request.Request("http://127.0.0.1:8188/x")
        with mock.patch("socket.getaddrinfo", _gai("127.0.0.1")), \
             mock.patch.object(self.m, "_open") as opened, self.assertRaises(RuntimeError):
            self.m.open_public(req, 5)
        opened.assert_not_called()


class MediaPathTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _comfy.load("luna_safe_io")

    def test_kinds(self):
        for name, kind in (("a.PNG", "image"), ("a.webp", "image"), ("a.jpg", "image"), ("c.mp4", "video"),
                           ("c.mkv", "video"), ("c.webm", "video"), ("s.wav", "audio"), ("s.flac", "audio"),
                           ("s.mp3", "audio")):
            with self.subTest(name=name):
                self.assertEqual(self.m.media_kind(name), kind)

    def test_other_files_have_no_kind(self):
        for name in ("win.ini", "secrets.json", "key.pem", "a.py", "noext", "a.txt", "a.png.exe", "model.safetensors"):
            with self.subTest(name=name):
                self.assertIsNone(self.m.media_kind(name))

    def test_require_media_names_the_path(self):
        self.assertEqual(self.m.require_media(r"C:\x\a.mp4", ("video",)), r"C:\x\a.mp4")
        with self.assertRaises(RuntimeError) as cm:
            self.m.require_media(r"C:\Windows\win.ini", ("video",))
        self.assertIn(r"C:\Windows\win.ini", str(cm.exception))
        with self.assertRaises(RuntimeError):
            self.m.require_media("a.png", ("video",))

    def test_bare_name(self):
        for ok in ("a", "img_0001", "x y"):
            self.assertEqual(self.m.require_bare_name(ok), ok)
        for bad in ("../a", "a/b", "a\\b", "..", ".", "", "C:a"):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.m.require_bare_name(bad)

    def test_inside_follows_links(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, "r"); os.mkdir(root)
            f = os.path.join(root, "a.png"); open(f, "w").close()
            self.assertTrue(self.m.is_inside(f, root))
            self.assertFalse(self.m.is_inside(os.path.join(d, "x.png"), root))
            self.assertFalse(self.m.is_inside(os.path.join(root, "..", "x.png"), root))


class RebindAndRedirectTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _comfy.load("luna_safe_io")

    def test_dns_rebinding_to_loopback_is_refused_at_connect(self):
        import http.server
        import threading

        hits = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(1)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        real = socket.getaddrinfo
        calls = []

        def rebinding(host, p, *a, **k):
            if host != "rebind.example":
                return real(host, p, *a, **k)
            calls.append(host)
            addr = "93.184.216.34" if len(calls) == 1 else "127.0.0.1"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, p or 0))]
        try:
            with mock.patch("socket.getaddrinfo", rebinding), \
                 mock.patch("urllib.request.getproxies", return_value={}):
                # the first (public) answer passes the pre-check; the connect then lands on 127.0.0.1
                with self.assertRaises(RuntimeError):
                    self.m.open_public(urllib.request.Request(f"http://rebind.example:{port}/x"), 5)
            self.assertEqual(hits, [])
            self.assertGreaterEqual(len(calls), 2)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_redirect_refuses_other_schemes_and_http_when_https_only(self):
        req = urllib.request.Request("https://cdn.example/a")
        with mock.patch("socket.getaddrinfo", _gai("93.184.216.34")):
            for new, https_only in (("ftp://cdn.example/a", False), ("file:///C:/x", False),
                                    ("http://cdn.example/a", True)):
                with self.subTest(new=new), self.assertRaises(RuntimeError):
                    self.m.PublicRedirectHandler(https_only=https_only).redirect_request(req, None, 302, "F", {}, new)

    def test_authorization_does_not_follow_a_redirect(self):
        req = urllib.request.Request("https://vidgen.x.ai/a.mp4")
        req.add_unredirected_header("Authorization", "Bearer KEY")
        with mock.patch("socket.getaddrinfo", _gai("93.184.216.34")):
            new = self.m.PublicRedirectHandler(https_only=True).redirect_request(
                req, None, 302, "F", {}, "https://storage.elsewhere.example/a.mp4")
        self.assertIsNone(new.get_header("Authorization"))


class NamesAndUncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _comfy.load("luna_safe_io")

    def test_colon_in_a_name_by_platform(self):
        import posixpath
        with mock.patch.object(self.m, "_NT", False), mock.patch("os.path.splitdrive", posixpath.splitdrive):
            self.assertEqual(self.m.require_bare_name("a:b"), "a:b")
            for bad in ("../a", "a/b", "..", "a\\b"):
                with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                    self.m.require_bare_name(bad)
        with mock.patch.object(self.m, "_NT", True):
            for bad in ("a:b", "C:a", "a.txt:stream"):
                with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                    self.m.require_bare_name(bad)
        with mock.patch.object(self.m, "_NT", False), mock.patch("os.path.splitdrive", lambda s: (s[:2], s[2:]) if s[1:2] == ":" else ("", s)):
            with self.assertRaises(RuntimeError):
                self.m.require_bare_name("C:a")

    def test_unc_paths_refused(self):
        for p in ("\\\\server\\share\\a.png", "//server/share/a.png", "\\\\?\\UNC\\server\\share\\a.png",
                  "\\\\.\\pipe\\x.png", "\\\\?\\C:\\a.png"):
            with self.subTest(p=p):
                with self.assertRaises(RuntimeError) as cm:
                    self.m.require_media(p, ("image",))
                self.assertIn(p, str(cm.exception))
                with self.assertRaises(RuntimeError):
                    self.m.refuse_unc(p)
        self.assertEqual(self.m.require_media("C:\\x\\a.png", ("image",)), "C:\\x\\a.png")


if __name__ == "__main__":
    unittest.main()
