"""Offline transport tests. Run with ComfyUI's Python (google-genai installed)."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.genai import types
from gemini_video import gemini_video_part


class ExportVideo:
    def save_to(self, path, **kwargs):
        self.path = Path(path)
        self.options = kwargs
        self.path.write_bytes(b"fake-video-for-transport-test")


class VideoTransportTests(unittest.TestCase):
    def client(self, state="ACTIVE"):
        client = Mock()
        client.files.upload.return_value = SimpleNamespace(
            name="files/test", uri="https://example.test/video", state=state)
        return client

    def test_native_part_and_cleanup(self):
        client, video = self.client(), ExportVideo()
        with gemini_video_part(client, types, video, 2.5, 30) as part:
            self.assertEqual(part.video_metadata.fps, 2.5)
            self.assertEqual(part.file_data.mime_type, "video/mp4")
            self.assertFalse(video.path.exists())
            self.assertEqual(video.options, {"format": "mp4", "codec": "h264"})
        client.files.delete.assert_called_once_with(name="files/test")

    def test_generation_failure_still_cleans_up(self):
        client = self.client()
        with self.assertRaisesRegex(RuntimeError, "generation failed"):
            with gemini_video_part(client, types, ExportVideo(), 2, 30):
                raise RuntimeError("generation failed")
        client.files.delete.assert_called_once()

    def test_processing_failure_and_timeout(self):
        for state, timeout, error in [("FAILED", 30, RuntimeError), ("PROCESSING", 0, TimeoutError)]:
            client = self.client(state)
            with self.assertRaises(error):
                with gemini_video_part(client, types, ExportVideo(), 2, timeout):
                    self.fail("Must not generate before ACTIVE")
            client.files.delete.assert_called_once()

    def test_processing_to_active(self):
        client = self.client("PROCESSING")
        client.files.get.return_value = SimpleNamespace(
            name="files/test", uri="https://example.test/video", state="ACTIVE")
        with patch("gemini_video.time.sleep"):
            with gemini_video_part(client, types, ExportVideo(), 2, 30):
                pass
        client.files.get.assert_called_once_with(name="files/test")

    def test_invalid_input_never_uploads(self):
        for video, fps in [(object(), 2), (ExportVideo(), 0), (ExportVideo(), float("nan"))]:
            client = self.client()
            with self.assertRaises(ValueError):
                with gemini_video_part(client, types, video, fps, 30):
                    self.fail("Invalid input accepted")
            client.files.upload.assert_not_called()

    def test_provider_routing(self):
        # Gemini (not Vertex) takes the clip natively; every other provider gets sampled stills.
        # The node module is imported as the pack's tests import it (the Registry's scan refuses dynamic code).
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
        import _comfy
        api = _comfy.load("llm_prompt_api_node")
        video = ExportVideo()
        self.assertTrue(api._video_route("Gemini", "gemini-3.7-flash", video, "auto")[1])
        self.assertFalse(api._video_route("Custom", "some-model", video, "auto")[1])
        self.assertFalse(api._video_route("Gemini", "gemini-3.7-flash", video, "sampled_frames")[1])
        with self.assertRaises(ValueError):
            api._video_route("Custom", "some-model", video, "native_video")

if __name__ == "__main__":
    unittest.main()
