from io import BytesIO
import base64
import json
from collections import Counter
from html.parser import HTMLParser
import unittest
from unittest.mock import patch
import wave

import requests

from tts_swea.gemini import GeminiChat, GeminiError
from tts_swea.speech import SpeechError
from tts_swea.web import create_app


class WebTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret",
                               "GEMINI_API_KEY": "private-test-key"})
        self.client = self.app.test_client()

    def send(self, text="Salut"):
        return self.client.post("/api/chat", json={"text": text})

    def audio(self):
        buffer = BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b"\x01\x00" * 1600)
        return buffer.getvalue()

    def test_page_and_static_files_load_without_exposing_key(self):
        for path in ("/", "/static/chat.css", "/static/chat.js", "/static/recorder.js",
                     "/static/recorder-worklet.js", "/static/audio-player.js", "/api/conversation"):
            with self.subTest(path=path):
                with self.client.get(path) as response:
                    self.assertEqual(response.status_code, 200)
                    self.assertNotIn(b"private-test-key", response.data)
        self.assertEqual(self.client.get("/.env").status_code, 404)

    def test_dom_ids_are_unique_and_send_targets_the_submit_button(self):
        class Elements(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids = []
                self.send = None

            def handle_starttag(self, tag, attributes):
                attributes = dict(attributes)
                if "id" in attributes:
                    self.ids.append(attributes["id"])
                if attributes.get("id") == "send":
                    self.send = (tag, attributes.get("type"))

        elements = Elements()
        elements.feed(self.client.get("/").get_data(as_text=True))
        duplicates = [name for name, count in Counter(elements.ids).items() if count > 1]
        self.assertEqual(duplicates, [])
        self.assertEqual(elements.send, ("button", "submit"))

    @patch("tts_swea.web.GeminiChat.send", return_value="Bună ziua!")
    def test_chat_returns_both_messages_and_restores_them_on_refresh(self, send):
        response = self.send("  Salut!  ")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual([item["role"] for item in data["messages"]], ["user", "assistant"])
        self.assertEqual(data["messages"][0]["text"], "Salut!")
        self.assertEqual(data["reply"]["text"], "Bună ziua!")
        self.assertEqual(self.client.get("/api/conversation").get_json()["messages"], data["messages"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("gemini;dur=", response.headers["Server-Timing"])

    @patch("tts_swea.web.GeminiChat.send", return_value="Salut!")
    def test_context_is_separate_between_browsers_and_reset_creates_fresh_client(self, send):
        other = self.app.test_client()
        self.send()
        self.assertEqual(other.get("/api/conversation").get_json()["messages"], [])
        with patch("tts_swea.web.GeminiChat", wraps=GeminiChat) as constructor:
            self.send("A doua replică")
            constructor.assert_not_called()
            self.client.post("/api/conversation/reset")
            self.assertEqual(self.client.get("/api/conversation").get_json()["messages"], [])
            self.send("Conversație nouă")
            constructor.assert_called_once()

    @patch("tts_swea.web.GeminiChat.send", side_effect=GeminiError("Cotă depășită"))
    def test_gemini_failure_preserves_a_failed_message_for_retry(self, send):
        response = self.send()
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["error"], "Cotă depășită")
        messages = self.client.get("/api/conversation").get_json()["messages"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["role"], "user")
        self.assertEqual(messages[0]["status"], "failed")
        self.assertEqual(messages[0]["error"], "Cotă depășită")

    @patch("tts_swea.web.GeminiChat.send", side_effect=[GeminiError("Temporar"), "Am revenit"])
    def test_retry_reuses_failed_message_and_adds_one_reply(self, send):
        body = {"text": "Salut", "request_id": "same-message"}
        self.assertEqual(self.client.post("/api/chat", json=body).status_code, 502)
        failed = self.client.get("/api/conversation").get_json()["messages"][0]
        response = self.client.post("/api/chat", json=body)
        self.assertEqual(response.status_code, 200)
        messages = response.get_json()["messages"]
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["id"], failed["id"])
        self.assertEqual(messages[0]["status"], "sent")
        self.assertNotIn("error", messages[0])
        self.assertEqual(messages[1]["text"], "Am revenit")

    @patch("tts_swea.web.GeminiChat.send", return_value="Răspuns unic")
    def test_retry_after_lost_response_does_not_call_model_twice(self, send):
        body = {"text": "Salut", "request_id": "once-only"}
        first = self.client.post("/api/chat", json=body).get_json()
        second = self.client.post("/api/chat", json=body).get_json()
        self.assertEqual(first, second)
        send.assert_called_once()
        response = self.client.post("/api/chat", json={**body, "text": "Alt text"})
        self.assertEqual(response.status_code, 409)

    @patch("tts_swea.web.GeminiChat.send")
    def test_second_prompt_is_rejected_while_first_is_processing(self, send):
        self.client.get("/api/conversation")

        def while_processing(text):
            second = self.send("Al doilea mesaj")
            self.assertEqual(second.status_code, 409)
            self.assertIn("Așteaptă", second.get_json()["error"])
            return "Primul răspuns"

        send.side_effect = while_processing
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(send.call_count, 1)

    @patch("tts_swea.web.GeminiChat.send")
    def test_invalid_request_ids_do_not_call_model(self, send):
        for request_id in (None, 42, "", "x" * 81):
            with self.subTest(request_id=request_id):
                response = self.client.post("/api/chat", json={"text": "Salut", "request_id": request_id})
                self.assertEqual(response.status_code, 400)
        send.assert_not_called()

    @patch("tts_swea.web.GeminiChat.send")
    def test_invalid_messages_do_not_call_gemini(self, send):
        for data in ({}, {"text": " "}, {"text": 42}, {"text": "x" * 4001}, []):
            with self.subTest(data_type=type(data)):
                response = self.client.post("/api/chat", json=data)
                self.assertEqual(response.status_code, 400)
        send.assert_not_called()

    def test_missing_key_returns_actionable_error(self):
        self.app.config["GEMINI_API_KEY"] = ""
        response = self.send()
        self.assertEqual(response.status_code, 502)
        self.assertIn("GEMINI_API_KEY", response.get_json()["error"])

    @patch("tts_swea.web.transcribe_audio", return_value="Salut din microfon")
    def test_browser_wav_reuses_existing_transcription_contract(self, transcribe):
        audio = self.audio()
        response = self.client.post("/api/transcribe", data={"audio": (BytesIO(audio), "replica.wav")})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"text": "Salut din microfon"})
        transcribe.assert_called_once_with(audio, self.app.config["STT_URL"])

    @patch("tts_swea.web.transcribe_audio")
    def test_invalid_audio_is_rejected_before_stt(self, transcribe):
        self.assertEqual(self.client.post("/api/transcribe").status_code, 400)
        for audio in (b"", b"not wav", self.audio()[:-10]):
            response = self.client.post("/api/transcribe", data={"audio": (BytesIO(audio), "replica.wav")})
            self.assertEqual(response.status_code, 400)
        transcribe.assert_not_called()

    @patch("tts_swea.web.transcribe_audio")
    def test_stt_failure_and_empty_transcript_are_actionable(self, transcribe):
        transcribe.side_effect = requests.ConnectionError("private server details")
        response = self.client.post("/api/transcribe", data={"audio": (BytesIO(self.audio()), "replica.wav")})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("private server details", response.get_json()["error"])
        transcribe.side_effect = None
        transcribe.return_value = ""
        response = self.client.post("/api/transcribe", data={"audio": (BytesIO(self.audio()), "replica.wav")})
        self.assertEqual(response.status_code, 422)

    @patch("tts_swea.web.synthesize_speech_parts", return_value=(b"mp3 audio",))
    @patch("tts_swea.web.GeminiChat.send", return_value="Bună!")
    def test_speech_is_played_in_browser_and_only_for_own_assistant_messages(self, send, synthesize):
        data = self.send().get_json()
        message_id = data["reply"]["id"]
        response = self.client.post("/api/speech", json={"message_id": message_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "audio/mpeg")
        self.assertEqual(response.data, b"mp3 audio")
        self.assertEqual(response.headers["X-Audio-Cache"], "miss")
        replay = self.client.post("/api/speech", json={"message_id": message_id})
        self.assertEqual(replay.data, b"mp3 audio")
        self.assertEqual(replay.headers["X-Audio-Cache"], "hit")
        synthesize.assert_called_once_with("Bună!")
        other = self.app.test_client()
        self.assertEqual(other.post("/api/speech", json={"message_id": message_id}).status_code, 404)
        self.assertEqual(self.client.post("/api/speech", json={"message_id": data["messages"][0]["id"]}).status_code, 404)

    @patch("tts_swea.web.synthesize_speech_parts", return_value=(b"mp3 audio",))
    @patch("tts_swea.web.GeminiChat.send", return_value="Răspuns")
    def test_audio_cache_keeps_only_four_recent_replies(self, send, synthesize):
        ids = []
        for index in range(5):
            message_id = self.send(str(index)).get_json()["reply"]["id"]
            ids.append(message_id)
            self.client.post("/api/speech", json={"message_id": message_id})
        cached = self.client.post("/api/speech", json={"message_id": ids[-1]})
        self.assertEqual(cached.headers["X-Audio-Cache"], "hit")
        evicted = self.client.post("/api/speech", json={"message_id": ids[0]})
        self.assertEqual(evicted.headers["X-Audio-Cache"], "miss")
        self.assertEqual(synthesize.call_count, 6)
        self.client.post("/api/conversation/reset")
        self.assertEqual(self.client.post("/api/speech", json={"message_id": ids[-1]}).status_code, 404)

    @patch("tts_swea.web.synthesize_speech_parts", return_value=(b"x" * (2 * 1024 * 1024 + 1),))
    @patch("tts_swea.web.GeminiChat.send", return_value="Răspuns")
    def test_audio_cache_evicts_when_memory_budget_is_exceeded(self, send, synthesize):
        ids = []
        for index in range(2):
            message_id = self.send(str(index)).get_json()["reply"]["id"]
            ids.append(message_id)
            self.client.post("/api/speech", json={"message_id": message_id})
        response = self.client.post("/api/speech", json={"message_id": ids[0]})
        self.assertEqual(response.headers["X-Audio-Cache"], "miss")
        self.assertEqual(synthesize.call_count, 3)

    @patch("tts_swea.web.synthesize_speech_parts", side_effect=SpeechError("gTTS indisponibil"))
    @patch("tts_swea.web.GeminiChat.send", return_value="Răspuns păstrat")
    def test_failed_speech_keeps_the_text_conversation(self, send, synthesize):
        data = self.send().get_json()
        response = self.client.post("/api/speech", json={"message_id": data["reply"]["id"]})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(self.client.get("/api/conversation").get_json()["messages"][-1]["text"], "Răspuns păstrat")

    @patch("tts_swea.web.synthesize_speech_parts", return_value=(b"first MP3", b"second MP3"))
    @patch("tts_swea.web.GeminiChat.send", return_value="Prima propoziție. A doua propoziție.")
    def test_speech_segments_are_ordered_complete_and_share_the_cache(self, send, synthesize):
        message_id = self.send().get_json()["reply"]["id"]
        response = self.client.post("/api/speech", json={"message_id": message_id, "format": "segments"})
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["mime_type"], "audio/mpeg")
        self.assertEqual([base64.b64decode(part) for part in payload["segments"]], [b"first MP3", b"second MP3"])
        replay = self.client.post("/api/speech", json={"message_id": message_id})
        self.assertEqual(replay.data, b"first MP3second MP3")
        self.assertEqual(replay.headers["X-Audio-Cache"], "hit")
        synthesize.assert_called_once()
        self.assertEqual(self.client.post("/api/speech", json={"message_id": message_id, "format": "invalid"}).status_code, 400)

    @patch("tts_swea.web.synthesize_speech_parts", side_effect=SpeechError("Un fragment a eșuat"))
    @patch("tts_swea.web.GeminiChat.send", return_value="Răspuns")
    def test_fragment_failure_does_not_return_or_cache_partial_audio(self, send, synthesize):
        message_id = self.send().get_json()["reply"]["id"]
        for _ in range(2):
            response = self.client.post("/api/speech", json={"message_id": message_id, "format": "segments"})
            self.assertEqual(response.status_code, 502)
            self.assertNotIn("segments", response.get_json())
        self.assertEqual(synthesize.call_count, 2)

    @patch("tts_swea.web.GeminiChat.send", return_value="Răspuns")
    @patch("tts_swea.web.split_speech_text", return_value=["prima", "a doua"])
    def test_speech_stream_delivers_fragments_before_completion_and_caches_complete_audio(self, split, send):
        next_fragment = []

        def generate(fragments):
            yield b"first MP3"
            next_fragment.append(True)
            yield b"second MP3"

        message_id = self.send().get_json()["reply"]["id"]
        body = {"message_id": message_id, "format": "stream"}
        with patch("tts_swea.web.iter_speech_parts", side_effect=generate) as synthesize:
            with self.client.post("/api/speech", json=body, buffered=False) as response:
                self.assertEqual(response.mimetype, "application/x-ndjson")
                records = iter(response.response)
                first = json.loads(next(records))
                self.assertEqual(next_fragment, [])
                self.assertEqual(base64.b64decode(first["audio"]), b"first MP3")
                self.assertFalse(first["last"])
                second = json.loads(next(records))
                self.assertEqual(base64.b64decode(second["audio"]), b"second MP3")
                self.assertTrue(second["last"])
                self.assertEqual(json.loads(next(records)), {"done": True})
            with self.client.post("/api/speech", json=body) as replay:
                self.assertEqual(replay.headers["X-Audio-Cache"], "hit")
                self.assertEqual([json.loads(line) for line in replay.data.splitlines()],
                                 [first, second, {"done": True}])
            synthesize.assert_called_once()

    @patch("tts_swea.web.GeminiChat.send", return_value="Răspuns")
    @patch("tts_swea.web.split_speech_text", return_value=["prima", "a doua"])
    def test_speech_stream_reports_midstream_failure_and_does_not_cache_it(self, split, send):
        def generate(fragments):
            yield b"first MP3"
            raise SpeechError("Al doilea fragment a eșuat")

        message_id = self.send().get_json()["reply"]["id"]
        body = {"message_id": message_id, "format": "stream"}
        with patch("tts_swea.web.iter_speech_parts", side_effect=generate) as synthesize:
            for _ in range(2):
                with self.client.post("/api/speech", json=body) as response:
                    records = [json.loads(line) for line in response.data.splitlines()]
                    self.assertFalse(records[0]["last"])
                    self.assertEqual(records[1:], [{"error": "Al doilea fragment a eșuat"}])
            self.assertEqual(synthesize.call_count, 2)

    def test_foreign_origins_and_oversized_uploads_are_rejected(self):
        response = self.client.post("/api/chat", json={"text": "Salut"}, headers={"Origin": "https://example.com"})
        self.assertEqual(response.status_code, 403)
        self.app.config["MAX_CONTENT_LENGTH"] = 100
        response = self.client.post("/api/transcribe", data={"audio": (BytesIO(b"x" * 101), "replica.wav")})
        self.assertEqual(response.status_code, 413)
        self.assertIn("error", response.get_json())


if __name__ == "__main__":
    unittest.main()
