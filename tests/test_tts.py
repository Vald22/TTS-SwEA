from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import unittest
from unittest.mock import MagicMock, patch
import wave

import requests

from tts_swea import cli as tts


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.backend = MagicMock()
        self.backend.PortAudioError = type("PortAudioError", (Exception,), {})
        self.backend.query_devices.return_value = {"default_samplerate": 48000}
        self.stream = self.backend.RawInputStream.return_value
        self.backend_patch = patch("tts_swea.cli.audio_backend", return_value=self.backend)
        self.backend_patch.start()
        self.addCleanup(self.backend_patch.stop)

    def feed(self, data=b"\x01\x00\x02\x00", status=False):
        callback = self.backend.RawInputStream.call_args.kwargs["callback"]
        callback(data, len(data) // 2, None, status)
        return ""

    def test_microphone_produces_valid_wav_in_memory(self):
        with patch("builtins.input", side_effect=lambda _: self.feed()), patch(
            "builtins.open", side_effect=AssertionError("Nu trebuie scris pe disc")
        ):
            result = tts.record_audio(device=2)
        with wave.open(BytesIO(result), "rb") as audio:
            self.assertEqual(audio.getnchannels(), 1)
            self.assertEqual(audio.getsampwidth(), 2)
            self.assertEqual(audio.getframerate(), 48000)
            self.assertEqual(audio.readframes(2), b"\x01\x00\x02\x00")
        self.backend.query_devices.assert_called_once_with(2, "input")
        self.stream.__exit__.assert_called_once()

    def test_ctrl_c_closes_microphone_and_discards_recording(self):
        with patch("builtins.input", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                tts.record_audio()
        self.stream.__exit__.assert_called_once()

    def test_eof_closes_microphone(self):
        with patch("builtins.input", side_effect=EOFError):
            with self.assertRaises(EOFError):
                tts.record_audio()
        self.stream.__exit__.assert_called_once()

    def test_empty_capture_is_rejected(self):
        with patch("builtins.input", return_value=""):
            with self.assertRaisesRegex(ValueError, "Nu am captat audio"):
                tts.record_audio()

    def test_overflow_is_reported_instead_of_sending_incomplete_audio(self):
        with patch("builtins.input", side_effect=lambda _: self.feed(status="overflow")):
            with self.assertRaisesRegex(ValueError, "overflow"):
                tts.record_audio()

    def test_unavailable_microphone_has_actionable_error(self):
        self.backend.query_devices.side_effect = self.backend.PortAudioError("no device")
        with self.assertRaisesRegex(RuntimeError, "--list-devices"):
            tts.record_audio()


class TranscriptionTests(unittest.TestCase):
    @patch("tts_swea.cli.requests.post")
    def test_upload_preserves_existing_server_contract(self, post):
        post.return_value.json.return_value = {
            "status": "OK", "transcription": "  Bună ziua!  "
        }
        self.assertEqual(tts.transcribe_audio(b"wav bytes"), "Bună ziua!")
        post.assert_called_once_with(
            tts.DEFAULT_URL,
            files={"file": ("inregistrare.wav", b"wav bytes", "audio/wav")},
            timeout=(5, 300),
        )
        post.return_value.raise_for_status.assert_called_once()

    @patch("tts_swea.cli.requests.post")
    def test_invalid_responses_are_reported(self, post):
        for result in (
            [], {"status": "ERROR", "message": "model indisponibil"},
            {"status": "OK"}, {"status": "OK", "transcription": None},
        ):
            with self.subTest(result=result):
                post.return_value.json.return_value = result
                with self.assertRaises(ValueError):
                    tts.transcribe_audio(b"wav")

    @patch("tts_swea.cli.requests.post")
    def test_http_failure_does_not_try_to_read_transcription(self, post):
        post.return_value.raise_for_status.side_effect = requests.HTTPError("503")
        with self.assertRaises(requests.HTTPError):
            tts.transcribe_audio(b"wav")
        post.return_value.json.assert_not_called()


class ConversationTests(unittest.TestCase):
    def test_multiple_turns_continue_after_server_failure(self):
        with patch("builtins.input", side_effect=["", "", "q"]), patch(
            "tts_swea.cli.record_audio", return_value=b"wav"
        ) as record, patch(
            "tts_swea.cli.transcribe_audio",
            side_effect=[requests.ConnectionError("server oprit"), "Salut!"],
        ) as transcribe, redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
            self.assertEqual(tts.main(["--device", "2"]), 0)
        self.assertEqual(record.call_count, 2)
        record.assert_called_with(2)
        self.assertEqual(transcribe.call_count, 2)
        self.assertIn("Text recunoscut: Salut!", output.getvalue())

    def test_existing_file_can_still_be_transcribed(self):
        with patch("pathlib.Path.read_bytes", return_value=b"existing wav"), patch(
            "tts_swea.cli.transcribe_audio", return_value="Text din fișier"
        ) as transcribe, redirect_stdout(StringIO()):
            self.assertEqual(tts.main(["--file", "assets/audio/test.wav"]), 0)
        transcribe.assert_called_once_with(b"existing wav", tts.DEFAULT_URL)

    def test_ctrl_c_does_not_send_partial_audio(self):
        with patch("builtins.input", return_value=""), patch(
            "tts_swea.cli.record_audio", side_effect=KeyboardInterrupt
        ), patch("tts_swea.cli.transcribe_audio") as transcribe, redirect_stdout(StringIO()):
            self.assertEqual(tts.main([]), 0)
        transcribe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
