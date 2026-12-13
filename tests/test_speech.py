from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
import subprocess
from threading import Barrier, Lock
import unittest
from unittest.mock import MagicMock, call, patch

from gtts import gTTSError

from tts_swea import speech
from tts_swea import cli as tts
from tts_swea.gemini import DEFAULT_MODEL


class SpeechTests(unittest.TestCase):
    def test_fragmentation_preserves_words_punctuation_and_romanian_text(self):
        text = ("Bună ziua! Acesta este un răspuns în română, cu diacritice și numărul 3.14. "
                "Continuăm cu o propoziție ceva mai lungă, pentru a verifica împărțirea corectă. ") * 3
        parts = speech.split_speech_text(text)
        self.assertGreater(len(parts), 1)
        self.assertEqual(" ".join(parts), " ".join(text.split()))
        self.assertTrue(all(len(part) <= 180 for part in parts))
        self.assertEqual(sum("3.14" in part for part in parts), 3)
        self.assertEqual(speech.split_speech_text("  "), [])
        self.assertEqual(speech.split_speech_text("x" * 200), ["x" * 200])

    @patch("tts_swea.speech.split_speech_text", return_value=["prima", "a doua", "a treia"])
    @patch("tts_swea.speech._synthesize_fragment")
    def test_fragments_are_synthesized_in_parallel_and_returned_in_text_order(self, synthesize, split):
        barrier = Barrier(3, timeout=2)
        lock = Lock()
        started = []

        def fragment(text):
            with lock:
                started.append(text)
            barrier.wait()
            return text.encode()

        synthesize.side_effect = fragment
        result = speech.synthesize_speech_parts("textul complet")
        self.assertEqual(result, (b"prima", b"a doua", b"a treia"))
        self.assertEqual(set(started), {"prima", "a doua", "a treia"})

    @patch("tts_swea.speech._synthesize_fragment", side_effect=speech.SpeechError("offline"))
    def test_failed_fragment_rejects_the_entire_response(self, synthesize):
        with self.assertRaises(speech.SpeechError):
            speech.synthesize_speech_parts("O propoziție lungă care se repetă. " * 20)

    @patch("tts_swea.speech.subprocess.run")
    @patch("tts_swea.speech.gTTS")
    @patch("tts_swea.speech.shutil.which", return_value="/usr/bin/ffplay")
    def test_romanian_audio_is_sent_to_player_in_memory(self, which, synth, run):
        synth.return_value.write_to_fp.side_effect = lambda fp: fp.write(b"mp3 bytes")
        run.return_value = subprocess.CompletedProcess([], 0, stderr=b"")
        with patch("builtins.open", side_effect=AssertionError("Fără fișiere audio")):
            speech.speak_text("  Salut, ce mai faci?  ")
        synth.assert_called_once_with(text="Salut, ce mai faci?", lang="ro", timeout=(5, 30))
        self.assertEqual(run.call_args.kwargs["input"], b"mp3 bytes")
        self.assertIn("pipe:0", run.call_args.args[0])
        self.assertNotIn("shell", run.call_args.kwargs)

    @patch("tts_swea.speech.gTTS")
    @patch("tts_swea.speech.shutil.which", return_value=None)
    def test_missing_player_is_reported_before_network_request(self, which, synth):
        with self.assertRaisesRegex(speech.SpeechError, "sudo apt install ffmpeg"):
            speech.speak_text("Salut")
        synth.assert_not_called()

    @patch("tts_swea.speech.subprocess.run")
    @patch("tts_swea.speech.gTTS")
    @patch("tts_swea.speech.shutil.which", return_value="ffplay")
    def test_failed_or_empty_synthesis_does_not_start_player(self, which, synth, run):
        synth.return_value.write_to_fp.side_effect = gTTSError("offline")
        with self.assertRaisesRegex(speech.SpeechError, "internet"):
            speech.speak_text("Salut")
        synth.return_value.write_to_fp.side_effect = None
        with self.assertRaisesRegex(speech.SpeechError, "audio gol"):
            speech.speak_text("Salut")
        run.assert_not_called()

    @patch("tts_swea.speech.subprocess.run")
    @patch("tts_swea.speech.gTTS")
    @patch("tts_swea.speech.shutil.which", return_value="ffplay")
    def test_playback_errors_are_actionable_including_zero_exit_with_error_log(self, which, synth, run):
        synth.return_value.write_to_fp.side_effect = lambda fp: fp.write(b"mp3")
        for result in (
            subprocess.CompletedProcess([], 1, stderr=b""),
            subprocess.CompletedProcess([], 0, stderr=b"Failed to open audio device"),
        ):
            with self.subTest(result=result):
                run.return_value = result
                with self.assertRaisesRegex(speech.SpeechError, "ieșirea audio"):
                    speech.speak_text("Salut")
        for error in (OSError("player missing"), subprocess.TimeoutExpired("ffplay", 300)):
            with self.subTest(error=type(error)):
                run.side_effect = error
                with self.assertRaises(speech.SpeechError):
                    speech.speak_text("Salut")

    @patch("tts_swea.speech.subprocess.run")
    @patch("tts_swea.speech.gTTS")
    @patch("tts_swea.speech.shutil.which", return_value="ffplay")
    def test_ctrl_c_propagates_to_end_the_session(self, which, synth, run):
        synth.return_value.write_to_fp.side_effect = lambda fp: fp.write(b"mp3")
        run.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            speech.speak_text("Salut")

    @patch("tts_swea.speech.gTTS")
    def test_empty_text_does_not_request_synthesis(self, synth):
        speech.speak_text("   ")
        synth.assert_not_called()


class SpokenReplyTests(unittest.TestCase):
    @patch("tts_swea.cli.speak_text")
    def test_text_is_displayed_before_audio_and_can_be_muted(self, speak):
        chat = MagicMock()
        chat.send.return_value = "Bună ziua!"
        with redirect_stdout(StringIO()) as output:
            speak.side_effect = lambda _: self.assertIn("Gemini: Bună ziua!", output.getvalue())
            tts.print_reply(chat, "Salut")
            tts.print_reply(chat, "Salut din nou", speech=False)
        speak.assert_called_once_with("Bună ziua!")

    @patch("dotenv.load_dotenv")
    @patch.dict(os.environ, {"GEMINI_API_KEY": "secret", "GEMINI_MODEL": DEFAULT_MODEL})
    @patch("tts_swea.cli.speak_text", side_effect=[speech.SpeechError("offline"), None])
    def test_conversation_continues_after_speech_failure(self, speak, load):
        events = []

        def record(device):
            events.append("record")
            return b"wav"

        def play(text):
            events.append("play")
            if events.count("play") == 1:
                raise speech.SpeechError("offline")

        speak.side_effect = play
        with patch("builtins.input", side_effect=["", "", "q"]), patch(
            "tts_swea.cli.record_audio", side_effect=record
        ), patch("tts_swea.cli.transcribe_audio", return_value="Salut"), patch(
            "tts_swea.cli.GeminiChat.send", side_effect=["Primul răspuns", "Al doilea răspuns"]
        ), redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors:
            self.assertEqual(tts.main(["--gemini"]), 0)
        self.assertEqual(events, ["record", "play", "record", "play"])
        self.assertEqual(speak.call_args_list, [call("Primul răspuns"), call("Al doilea răspuns")])
        self.assertIn("Eroare voce: offline", errors.getvalue())
        self.assertIn("Gemini: Al doilea răspuns", output.getvalue())

    @patch("dotenv.load_dotenv")
    @patch.dict(os.environ, {"GEMINI_API_KEY": "secret", "GEMINI_MODEL": DEFAULT_MODEL})
    @patch("tts_swea.cli.speak_text")
    def test_prompt_and_file_modes_also_speak(self, speak, load):
        with patch("tts_swea.cli.GeminiChat.send", return_value="Răspuns"), patch(
            "pathlib.Path.read_bytes", return_value=b"wav"
        ), patch("tts_swea.cli.transcribe_audio", return_value="Întrebare"), redirect_stdout(StringIO()):
            self.assertEqual(tts.main(["--prompt", "Salut"]), 0)
            self.assertEqual(tts.main(["--gemini", "--file", "assets/audio/test.wav"]), 0)
        self.assertEqual(speak.call_count, 2)


if __name__ == "__main__":
    unittest.main()
