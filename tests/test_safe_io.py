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


if __name__ == "__main__":
    unittest.main()
