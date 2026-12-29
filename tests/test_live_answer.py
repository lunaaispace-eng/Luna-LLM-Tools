"""A working model is never cut off, a dead one is noticed (the user, 2026-12-29).

Every route takes the answer while it is written, so the timeout counts the seconds without a sign of life, not the whole
answer. A small server on this PC and small Python programs stand in for the makers; no network, key, CLI or model is
touched. The waits are shortened: 0.4 s stands for the 120."""
import contextlib
import http.server
import io
import json
import subprocess
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import _comfy

WAIT = 0.4
BEAT = 0.13
USER = [{"role": "user", "content": "a fox"}]


def _piece(finish=None, **delta):
    return {"model": "m-served", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


USAGE = {"model": "m-served", "choices": [], "usage": {
    "prompt_tokens": 50, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 40},
    "completion_tokens_details": {"reasoning_tokens": 4}}}


class Server:
    """Answers each POST with the next plan: a list of (wait, piece). A dict piece goes as `data:`, a str as it is."""

    def __init__(self, *plans, sse=True):
        self.plans, self.sse, self.bodies, self.count = list(plans), sse, [], 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.count += 1
                outer.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                plan = outer.plans.pop(0) if len(outer.plans) > 1 else outer.plans[0]
                if isinstance(plan, tuple):  # (status, JSON): a whole answer or a refusal
                    raw = json.dumps(plan[1]).encode()
                    self.send_response(plan[0])
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                with contextlib.suppress(OSError):
                    for wait, piece in plan:
                        time.sleep(wait)
                        text = piece if isinstance(piece, str) else f"data: {json.dumps(piece)}\n\n"
                        self.wfile.write(text.encode())
                        self.wfile.flush()

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.http.shutdown()
        self.http.server_close()


LONG = [(0, _piece(role="assistant", content="")), *[(BEAT, _piece(content=w)) for w in ("A ", "red ", "fox ", "in ", "snow")],
        (0, _piece(finish="stop")), (0, USAGE), (0, "data: [DONE]\n\n")]


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def setUp(self):
        self.mod._run_stats().clear()
        self.mod._note_run(sent={"thinking": "medium"})

    def chat(self, server, provider="OpenAI", model="gpt-6-luna", timeout=WAIT, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.mod._send_chat_completion(
                provider=provider, base_url=server.url + "/v1", api_key="k", model=model, messages=USER,
                sampling={"max_tokens": 100}, output_format="text", stop_sequences=[], timeout=timeout,
                reasoning_effort="medium", **kw)


class ChatTests(Live):
    def test_an_answer_longer_than_the_timeout_arrives_whole(self):
        for provider, model in (("OpenAI", "gpt-6-luna"), ("Grok (xAI)", "grok-4.7"), ("Custom", "m"), ("Strata", "m")):
            with self.subTest(provider=provider), Server(LONG) as server:
                self.mod._run_stats().clear()
                self.assertEqual(self.chat(server, provider, model), "A red fox in snow")
                self.assertIs(server.bodies[0]["stream"], True)
                self.assertEqual(server.bodies[0]["stream_options"], {"include_usage": True})
                stats = self.mod._run_stats()
                self.assertGreater(stats["seconds"], WAIT)
                self.assertEqual([stats[k] for k in ("tokens_in", "tokens_out", "tokens_cached", "reasoning_tokens",
                                                     "finish", "served")], [50, 9, 40, 4, "stop", "m-served"])

    def test_silence_stops_the_run_and_nothing_is_sent_again(self):
        with Server([(0, _piece(content="A ")), (WAIT * 3, _piece(content="fox"))]) as server:
            with self.assertRaises(RuntimeError) as err:
                self.chat(server)
            self.assertEqual(server.count, 1)
        for word in ("OpenAI timed out", f"{WAIT:g} s", "thinking: medium", "not sent again", "Timeout"):
            self.assertIn(word, str(err.exception))

    def test_a_server_that_never_answers(self):
        with Server([(WAIT * 3, _piece(content="late"))]) as server:
            started = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, f"it sent nothing for {WAIT:g} s"):
                self.chat(server)
            self.assertLess(time.monotonic() - started, WAIT * 2.5)
            self.assertEqual(server.count, 1)

    def test_thinking_and_keep_alive_lines_are_signs_of_life(self):
        plan = [(BEAT, _piece(reasoning_content="hm ")), (BEAT, ": keep-alive\n\n"), (BEAT, _piece(reasoning_content="yes")),
                (BEAT, _piece(content="A fox")), (0, _piece(finish="stop")), (0, "data: [DONE]\n\n")]
        with Server(plan) as server:
            self.assertEqual(self.chat(server, "Grok (xAI)", "grok-4.7"), "A fox")
        self.assertEqual(self.mod._run_stats()["reasoning"], "hm yes")

    def test_a_server_that_sends_its_text_as_blocks(self):
        plan = [(0, _piece(content=[{"type": "text", "text": "A "}])), (0, _piece(content=[{"type": "text", "text": "fox"}])),
                (0, _piece(finish="stop"))]
        with Server(plan) as server:
            self.assertEqual(self.chat(server, "Custom", "m"), "A fox")

    def test_half_an_answer_is_no_answer(self):
        with Server([(0, _piece(content="A red"))]) as server:
            with self.assertRaisesRegex(RuntimeError, "broke off"):
                self.chat(server)

    def test_an_error_in_the_middle_is_raised(self):
        with Server([(0, _piece(content="A ")), (0, {"error": {"message": "overloaded"}})]) as server:
            with self.assertRaisesRegex(RuntimeError, "overloaded"):
                self.chat(server)

    def test_a_server_that_answers_whole_or_knows_no_streaming(self):
        whole = (200, {"model": "m", "choices": [{"message": {"content": "A fox"}, "finish_reason": "stop"}]})
        with Server(whole) as server:
            self.assertEqual(self.chat(server, "Custom", "m"), "A fox")
        refused = (400, {"error": {"message": "stream_options: unknown field"}})
        with Server(refused, whole) as server:
            self.assertEqual(self.chat(server, "Custom", "m"), "A fox")
            self.assertEqual([b.get("stream") for b in server.bodies], [True, None])
            self.assertNotIn("stream_options", server.bodies[1])
        with Server(refused, whole) as server:  # a maker's 400 is a real one
            with self.assertRaisesRegex(RuntimeError, "HTTP 400"):
                self.chat(server)
            self.assertEqual(server.count, 1)


class LMStudioTests(Live):
    @staticmethod
    def event(name, **data):
        return f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n"

    def test_its_event_stream(self):
        result = {"model_instance_id": "q", "output": [{"type": "message", "content": "A fox"}], "stats": {}}
        plan = [(BEAT, self.event("model_load.progress", progress=0.5)), (BEAT, self.event("reasoning.delta", content="hm")),
                (BEAT, self.event("message.delta", content="A fox")), (BEAT, self.event("chat.end", result=result))]
        with Server(plan) as server:
            data = self.mod._lmstudio_request(server.url, "/api/v1/chat", None, {"model": "q"}, timeout=WAIT, stream=True)
            self.assertEqual(data, result)
            self.assertIs(server.bodies[0]["stream"], True)

    def test_silence_and_an_early_end(self):
        with Server([(WAIT * 3, self.event("chat.end", result={}))]) as server:
            with self.assertRaisesRegex(RuntimeError, f"LM Studio timed out: it sent nothing for {WAIT:g} s"):
                self.mod._lmstudio_request(server.url, "/api/v1/chat", None, {"model": "q"}, timeout=WAIT, stream=True)
        with Server([(0, self.event("error", error={"message": "out of memory"}))]) as server:
            with self.assertRaisesRegex(RuntimeError, "out of memory"):
                self.mod._lmstudio_request(server.url, "/api/v1/chat", None, {"model": "q"}, timeout=WAIT, stream=True)


class GoogleTests(Live):
    def send(self, chunks, timeout=120.0):
        seen = {}

        def client(**kw):
            seen.update(kw)

            def stream(model, contents, config):
                yield from chunks
            return SimpleNamespace(models=SimpleNamespace(generate_content_stream=stream), close=lambda: None)
        with mock.patch("google.genai.Client", client), contextlib.redirect_stdout(io.StringIO()):
            answer = self.mod._send_gemini_native(
                base_url="", api_key="k", model="gemini-4-neon", messages=USER, sampling={}, output_format="text",
                stop_sequences=[], thinking_budget=0, thinking_level="high", timeout=timeout, include_thoughts=True)
        return answer, seen

    @staticmethod
    def chunk(*parts, finish=None, usage=None):
        content = SimpleNamespace(parts=[SimpleNamespace(text=t, thought=th) for t, th in parts]) if parts else None
        return SimpleNamespace(candidates=[SimpleNamespace(content=content, finish_reason=finish)],
                               model_version="gemini-4-neon", usage_metadata=usage)

    def test_the_pieces_become_one_answer(self):
        usage = SimpleNamespace(prompt_token_count=5000, candidates_token_count=9, cached_content_token_count=4096,
                                thoughts_token_count=70)
        answer, seen = self.send([self.chunk(("think ", True)), self.chunk(("more", True), ("A ", False)),
                                  SimpleNamespace(candidates=None, model_version=None, usage_metadata=None),
                                  self.chunk(("fox", False), finish="FinishReason.STOP", usage=usage)])
        self.assertEqual(answer, "A fox")
        stats = self.mod._run_stats()
        self.assertEqual([stats[k] for k in ("reasoning", "finish", "tokens_in", "tokens_out", "tokens_cached",
                                             "reasoning_tokens")], ["think more", "stop", 5000, 9, 4096, 70])
        # The SDK would also tell Google to give up after the timeout; that is for the whole answer, so it says 1 hour.
        self.assertEqual(seen["http_options"].timeout, 120000)
        self.assertEqual(seen["http_options"].headers["X-Server-Timeout"], "3600")

    def test_silence(self):
        import httpx

        def silent():
            yield self.chunk(("A ", False))
            raise httpx.ReadTimeout("timed out")
        with self.assertRaisesRegex(RuntimeError, r"Gemini timed out: it sent nothing for 120 s \(thinking: medium\)"):
            self.send(silent())


    def test_half_an_answer_is_no_answer(self):
        with self.assertRaisesRegex(RuntimeError, "broke off"):
            self.send([self.chunk(("A red", False))])

    def test_a_video_google_cannot_read_in_time_is_not_the_model_s_silence(self):
        """The upload has its own 15 minutes; the user has to read that it was the video."""
        import inspect
        gemini_video = _comfy.load("gemini_video")
        self.assertNotIn("raise TimeoutError", inspect.getsource(gemini_video))
        late = RuntimeError("Gemini video processing timed out after 900 seconds.")
        with mock.patch.object(self.mod, "gemini_video_part", side_effect=late), \
                self.assertRaisesRegex(RuntimeError, "video processing timed out"):
            with mock.patch("google.genai.Client", lambda **kw: SimpleNamespace(close=lambda: None)):
                self.mod._send_gemini_native(
                    base_url="", api_key="k", model="gemini-4-neon", messages=USER, sampling={}, output_format="text",
                    stop_sequences=[], thinking_budget=0, thinking_level="high", timeout=120.0, video=object())


class ClaudeTests(Live):
    def test_silence_in_the_middle(self):
        import httpx
        stream = mock.MagicMock()
        stream.__enter__.return_value.get_final_message.side_effect = httpx.ReadTimeout("timed out")
        client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: stream)))
        with mock.patch.object(self.mod, "_anthropic_client", return_value=client), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "Anthropic timed out: it sent nothing for 120 s"):
                self.mod._send_anthropic("", "k", "claude-opus-5-6", USER, 100, [], 120.0, "low", False)


class ProgramTests(Live):
    def run_py(self, code, text=None, timeout=WAIT):
        return self.mod._cli_run([sys.executable, "-u", "-c", code], input_text=text, cwd=".", timeout=timeout)

    def test_a_program_that_keeps_writing_lines_is_waited_for(self):
        for stream in ("stdout", "stderr"):
            p = self.run_py(f"import sys, time\nfor i in range(5):\n    time.sleep(0.2); print(i, file=sys.{stream})",
                            timeout=0.5)
            self.assertEqual((p.returncode, getattr(p, stream).split()), (0, list("01234")))

    def test_what_goes_in_and_comes_out(self):
        big = "ä" * 300_000
        p = self.run_py("import sys; t = sys.stdin.buffer.read().decode('utf-8'); sys.stdout.buffer.write(t.encode('utf-8')); "
                        "sys.exit(3)", big, timeout=20)
        self.assertEqual((p.returncode, p.stdout == big), (3, True))

    def test_a_silent_program_is_ended(self):
        started = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, f"it sent nothing for {WAIT:g} s"):
            self.run_py("import time; time.sleep(30)", timeout=WAIT)
        self.assertLess(time.monotonic() - started, 8)


class SilentThinkingTests(unittest.TestCase):
    """Measured on 2026-12-29: OpenAI, Codex and Antigravity send nothing while they think; Grok, SuperGrok, Claude and
    Claude Max do. The silent ones get 10 minutes from high up."""

    def test_who_may_be_silent_for_longer(self):
        f = _comfy.load("writer_rules").silence_seconds
        for provider in ("OpenAI", "Codex (ChatGPT)", "Gemini (Antigravity)"):
            self.assertEqual([f(provider, v, 120) for v in ("off", "low", "medium", "high", "xhigh", "max", "ultra")],
                             [120.0, 120.0, 120.0, 600.0, 600.0, 600.0, 600.0], provider)
            self.assertEqual(f(provider, "high", 900), 900.0)
        for provider in ("Anthropic", "Claude (Max)", "Grok (xAI)", "Grok (SuperGrok)", "Gemini", "Gemini (Vertex)", "Strata",
                         "LM Studio", "Custom"):
            self.assertEqual(f(provider, "xhigh", 120), 120.0, provider)
        self.assertEqual(f("OpenAI", "low", 30), 30.0)


if __name__ == "__main__":
    unittest.main()
