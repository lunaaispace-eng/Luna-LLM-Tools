"""Rules 2 and 3 at the nodes: Grok result downloads and video reads, dataset caption folders and names.

No network, no real file outside a temp folder.
"""
import contextlib
import io
import os
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import _comfy


def _public(host, port, *a, **k):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]


def _loopback(host, port, *a, **k):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 0))]


class FakeResp:
    def __init__(self, data=b"IMG"):
        self.data = data

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class GrokDownloadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _comfy.load("grok_imagine_nodes")
        cls.safe = _comfy.load("luna_safe_io")

    def test_http_link_refused(self):
        with mock.patch("socket.getaddrinfo", _public), mock.patch.object(self.safe, "_open") as op, \
             self.assertRaises(RuntimeError):
            self.m._download_bytes("http://cdn.example/a.png", "KEY")
        op.assert_not_called()

    def test_private_host_refused(self):
        with mock.patch("socket.getaddrinfo", _loopback), mock.patch.object(self.safe, "_open") as op, \
             self.assertRaises(RuntimeError):
            self.m._download_bytes("https://localhost:8188/secret", "KEY")
        op.assert_not_called()

    def test_public_https_downloads(self):
        with mock.patch("socket.getaddrinfo", _public), mock.patch.object(self.safe, "_open", return_value=FakeResp(b"X")):
            self.assertEqual(self.m._download_bytes("https://cdn.example/a.png", None), b"X")

    def test_key_is_retried_only_to_xai_hosts(self):
        import urllib.error
        seen = []

        def op(req, timeout):
            seen.append(req.get_header("Authorization"))
            raise urllib.error.HTTPError(req.full_url, 403, "no", {}, None)
        for url, retried in (("https://cdn.example/a.png", False), ("https://vidgen.x.ai/a.mp4", True)):
            seen.clear()
            with self.subTest(url=url), mock.patch("socket.getaddrinfo", _public), \
                 mock.patch.object(self.safe, "_open", op), self.assertRaises(urllib.error.HTTPError):
                self.m._download_bytes(url, "KEY")
            self.assertEqual(seen, [None, "Bearer KEY"] if retried else [None])


class GrokKeyRedirectTest(unittest.TestCase):
    def test_key_does_not_follow_a_redirect_off_xai(self):
        import urllib.error
        safe = _comfy.load("luna_safe_io")
        m = _comfy.load("grok_imagine_nodes")
        reqs = []

        def op(req, timeout):
            reqs.append(req)
            if len(reqs) == 1:
                raise urllib.error.HTTPError(req.full_url, 403, "no", {}, None)
            return FakeResp(b"V")
        with mock.patch("socket.getaddrinfo", _public), mock.patch.object(safe, "_open", op):
            m._download_bytes("https://vidgen.x.ai/a.mp4", "KEY")
        self.assertEqual(reqs[1].get_header("Authorization"), "Bearer KEY")
        with mock.patch("socket.getaddrinfo", _public):
            new = safe.PublicRedirectHandler(https_only=True).redirect_request(
                reqs[1], None, 302, "F", {}, "https://storage.elsewhere.example/a.mp4")
        self.assertIsNone(new.get_header("Authorization"))


class GrokVideoReadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _comfy.load("grok_imagine_nodes")

    class Vid:
        def __init__(self, src):
            self.src = src

        def get_stream_source(self):
            return self.src

    def test_only_a_video_file_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            ini = Path(d) / "win.ini"
            ini.write_text("secret")
            mp4 = Path(d) / "c.mp4"
            mp4.write_bytes(b"\0\0\0")
            with self.assertRaises(RuntimeError) as cm:
                self.m._video_to_data_uri(self.Vid(str(ini)))
            self.assertIn(str(ini), str(cm.exception))
            self.assertTrue(self.m._video_to_data_uri(self.Vid(str(mp4))).startswith("data:video/mp4;base64,"))
        self.assertTrue(self.m._video_to_data_uri(self.Vid(io.BytesIO(b"abc"))).startswith("data:video/mp4"))


class DatasetCaptionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _comfy.load("dataset_caption_nodes")

    def test_folder_lists_only_images_whatever_extensions_say(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.png", "b.jpg", "secret.txt", "key.pem", "c.mp4"):
                (Path(d) / n).write_text("x")
            got = self.m._list_images(d, ".png,.jpg,.txt,.pem,.mp4", "name")
            self.assertEqual(sorted(got), ["a.png", "b.jpg"])

    def test_link_pointing_outside_is_not_listed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "set"
            root.mkdir()
            (root / "a.png").write_text("x")
            outside = Path(d) / "out.png"
            outside.write_text("x")
            try:
                os.symlink(outside, root / "link.png")
            except (OSError, NotImplementedError):
                self.skipTest("no symlink right on this machine")
            self.assertEqual(self.m._list_images(str(root), ".png", "name"), ["a.png"])

    def test_load_refuses_a_non_image_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "win.ini"
            p.write_text("x")
            with self.assertRaises(RuntimeError) as cm:
                self.m._load_image_tensor(str(p))
            self.assertIn(str(p), str(cm.exception))

    def test_save_caption_refuses_a_name_with_folders(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "set"
            root.mkdir()
            for bad in ("../evil", "a/b", "..\\evil"):
                with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                    self.m.SaveCaption.execute(caption="hi", filename=bad, directory=str(root), ext="txt", overwrite="overwrite")
            self.assertEqual(list(Path(d).rglob("evil*")), [])
            out = self.m.SaveCaption.execute(caption="hi", filename="a", directory=str(root), ext="txt", overwrite="overwrite")
            self.assertEqual((root / "a.txt").read_text(), "hi")


class UncAtNodesTest(unittest.TestCase):
    def test_unc_folder_and_video_refused_before_the_disk(self):
        m = _comfy.load("dataset_caption_nodes")
        gk = _comfy.load("grok_imagine_nodes")
        unc = "\\\\server\\share\\set"
        with mock.patch("os.path.isdir") as isdir, mock.patch("os.makedirs") as mk:
            with self.assertRaises(RuntimeError):
                m._list_images(unc, ".png", "name")
            with self.assertRaises(RuntimeError):
                m.SaveCaption.execute(caption="x", filename="a", directory=unc, ext="txt", overwrite="overwrite")
            isdir.assert_not_called()
            mk.assert_not_called()
        with self.assertRaises(RuntimeError):
            gk._video_to_data_uri(GrokVideoReadTest.Vid("//server/share/c.mp4"))


if __name__ == "__main__":
    unittest.main()
