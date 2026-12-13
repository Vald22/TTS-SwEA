from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import requests

from tts_swea.gemini import DEFAULT_MODEL, GeminiChat, GeminiError
from tts_swea import cli as tts


def response_text(text="Salut!"):
    return {"candidates": [{"content": {
        "role": "model", "parts": [{"text": text, "thoughtSignature": "signature"}]
    }, "finishReason": "STOP"}]}


class GeminiTests(unittest.TestCase):
    @patch("tts_swea.gemini.requests.post")
    def test_fast_reasoning_is_configurable_without_cutting_output_budget(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = response_text()
        for level in ("low", "medium", "high", "auto"):
            with self.subTest(level=level):
                GeminiChat("secret", "gemini-3.8-flash", thinking_level=level).send("Salut")
                config = post.call_args.kwargs["json"]["generationConfig"]
                self.assertEqual(config["maxOutputTokens"], 2048)
                if level == "auto":
                    self.assertNotIn("thinkingConfig", config)
                else:
                    self.assertEqual(config["thinkingConfig"], {"thinkingLevel": level})
        GeminiChat("secret", "gemini-3.8-flash").send("Salut")
        self.assertEqual(post.call_args.kwargs["json"]["generationConfig"]["thinkingConfig"]["thinkingLevel"], "low")

    @patch("tts_swea.gemini.requests.post")
    def test_other_models_keep_their_native_reasoning_settings(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = response_text()
        for model in ("gemini-3.5-flash-lite", "gemini-2.5-flash", "other-model"):
            with self.subTest(model=model):
                GeminiChat("secret", model).send("Salut")
                self.assertNotIn("thinkingConfig", post.call_args.kwargs["json"]["generationConfig"])

    @patch("tts_swea.gemini.requests.post")
    def test_invalid_reasoning_setting_is_actionable_before_calling_api(self, post):
        with self.assertRaisesRegex(GeminiError, "GEMINI_THINKING_LEVEL"):
            GeminiChat("secret", thinking_level="minimal")
        post.assert_not_called()

    @patch("tts_swea.gemini.requests.post")
    def test_context_is_bounded_and_preserves_api_signatures(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = response_text()
        chat = GeminiChat("secret")
        chat.send("Salut")
        self.assertEqual(chat.send("Cum te cheamă?"), "Salut!")
        request = post.call_args
        self.assertNotIn("secret", request.args[0])
        self.assertEqual(request.kwargs["headers"]["x-goog-api-key"], "secret")
        contents = request.kwargs["json"]["contents"]
        self.assertEqual([x["role"] for x in contents], ["user", "model", "user"])
        self.assertEqual(contents[1]["parts"][0]["thoughtSignature"], "signature")
        for i in range(12):
            chat.send(str(i))
        self.assertEqual(len(chat.history), 20)
        self.assertEqual(chat.history[0]["role"], "user")

    @patch("tts_swea.gemini.requests.post")
    def test_quota_failure_preserves_history_and_next_turn_can_succeed(self, post):
        chat = GeminiChat("secret")
        post.return_value.status_code = 429
        with self.assertRaisesRegex(GeminiError, "Cotă"):
            chat.send("Salut")
        self.assertEqual(chat.history, [])
        post.return_value.json.assert_not_called()
        post.return_value.status_code = 200
        post.return_value.json.return_value = response_text()
        chat.send("Reîncerc")
        self.assertEqual(len(chat.history), 2)

    @patch("tts_swea.gemini.requests.post")
    def test_network_errors_do_not_expose_credentials(self, post):
        for error in (requests.Timeout("secret"), requests.ConnectionError("secret")):
            with self.subTest(error=type(error)):
                post.side_effect = error
                with self.assertRaises(GeminiError) as caught:
                    GeminiChat("secret").send("Salut")
                self.assertNotIn("secret", str(caught.exception))

    @patch("tts_swea.gemini.requests.post")
    def test_empty_blocked_and_invalid_responses_are_rejected(self, post):
        post.return_value.status_code = 200
        for result in (
            [], {}, {"promptFeedback": {"blockReason": "SAFETY"}},
            {"candidates": []}, response_text("  "),
            {"candidates": [{"content": {"parts": [{"text": "intern", "thought": True}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "parțial"}]}, "finishReason": "SAFETY"}]},
        ):
            with self.subTest(result=result):
                chat = GeminiChat("secret")
                post.return_value.json.return_value = result
                with self.assertRaises(GeminiError):
                    chat.send("Salut")
                self.assertEqual(chat.history, [])

    @patch("tts_swea.gemini.requests.post")
    def test_missing_key_and_empty_input_do_not_call_api(self, post):
        with self.assertRaisesRegex(GeminiError, "GEMINI_API_KEY"):
            GeminiChat("")
        with self.assertRaises(GeminiError):
            GeminiChat("secret").send("  ")
        post.assert_not_called()


class GeminiIntegrationTests(unittest.TestCase):
    @patch("dotenv.load_dotenv")
    @patch.dict(os.environ, {"GEMINI_API_KEY": "secret", "GEMINI_MODEL": DEFAULT_MODEL})
    def test_direct_prompt_needs_neither_microphone_nor_stt(self, load):
        with patch("tts_swea.cli.GeminiChat.send", return_value="Bună!") as send, patch(
            "tts_swea.cli.record_audio"
        ) as record, patch("tts_swea.cli.transcribe_audio") as transcribe, redirect_stdout(StringIO()) as output:
            self.assertEqual(tts.main(["--prompt", "Salut", "--no-speech"]), 0)
        send.assert_called_once_with("Salut")
        record.assert_not_called()
        transcribe.assert_not_called()
        self.assertIn("Gemini: Bună!", output.getvalue())
        load.assert_called_once_with(Path(__file__).resolve().parents[1] / ".env", override=False)

    @patch("dotenv.load_dotenv")
    @patch.dict(os.environ, {"GEMINI_API_KEY": "secret", "GEMINI_MODEL": DEFAULT_MODEL})
    def test_microphone_continues_after_gemini_failure_and_skips_empty_text(self, load):
        with patch("builtins.input", side_effect=["", "", "", "q"]), patch(
            "tts_swea.cli.record_audio", return_value=b"wav"
        ), patch("tts_swea.cli.transcribe_audio", side_effect=["Salut", "  ".strip(), "Revin"]), patch(
            "tts_swea.cli.GeminiChat.send", side_effect=[GeminiError("Cotă depășită"), "Bună!"]
        ) as send, redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors:
            self.assertEqual(tts.main(["--gemini", "--no-speech"]), 0)
        self.assertEqual(send.call_count, 2)
        self.assertIn("Cotă depășită", errors.getvalue())
        self.assertIn("Gemini: Bună!", output.getvalue())

    @patch("dotenv.load_dotenv")
    @patch.dict(os.environ, {"GEMINI_API_KEY": ""})
    def test_missing_key_fails_before_recording(self, load):
        with patch("tts_swea.cli.record_audio") as record, redirect_stderr(StringIO()) as errors:
            self.assertEqual(tts.main(["--gemini"]), 1)
        record.assert_not_called()
        self.assertIn("GEMINI_API_KEY", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
