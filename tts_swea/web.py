"""Interfață web locală: python -m tts_swea.web."""

import argparse
import base64
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
import os
import secrets
from threading import Lock
from time import perf_counter
import wave

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request, send_file, session
import requests
from werkzeug.exceptions import RequestEntityTooLarge

from .cli import DEFAULT_URL, PROJECT_ROOT, transcribe_audio
from .gemini import DEFAULT_MODEL, GeminiChat, GeminiError
from .speech import SpeechError, iter_speech_parts, split_speech_text, synthesize_speech_parts


@dataclass
class Conversation:
    client: GeminiChat | None = None
    messages: list = field(default_factory=list)
    lock: Lock = field(default_factory=Lock)
    audio_cache: OrderedDict = field(default_factory=OrderedDict)


def message(role, text):
    return {"id": secrets.token_hex(12), "role": role, "text": text,
            "created_at": datetime.now(timezone.utc).isoformat()}


def create_app(config=None):
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(32),
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        GEMINI_API_KEY=os.getenv("GEMINI_API_KEY", ""),
        GEMINI_MODEL=os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
        GEMINI_THINKING_LEVEL=os.getenv("GEMINI_THINKING_LEVEL", "low"),
        STT_URL=os.getenv("STT_URL", DEFAULT_URL),
    )
    if config:
        app.config.update(config)
    conversations = OrderedDict()
    store_lock = Lock()

    def conversation():
        with store_lock:
            key = session.get("conversation_id")
            if key not in conversations:
                key = secrets.token_hex(24)
                session["conversation_id"] = key
                conversations[key] = Conversation()
                # Demonstrația locală păstrează cel mult 32 de conversații în RAM.
                if len(conversations) > 32:
                    conversations.popitem(last=False)
            conversations.move_to_end(key)
            return conversations[key]

    @app.before_request
    def same_origin():
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                return jsonify(error="Cererea trebuie trimisă din aplicație."), 403

    @app.after_request
    def response_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(error):
        return jsonify(error="Înregistrarea este prea mare. Încearcă o replică de maximum un minut."), 413

    @app.get("/")
    def index():
        conversation()
        return render_template("chat.html")

    @app.get("/api/conversation")
    def get_conversation():
        current = conversation()
        with current.lock:
            return jsonify(messages=current.messages)

    @app.post("/api/conversation/reset")
    def reset_conversation():
        current = conversation()
        with current.lock:
            current.messages.clear()
            current.client = None
            current.audio_cache.clear()
        return jsonify(messages=[])

    @app.post("/api/chat")
    def chat():
        data = request.get_json(silent=True)
        text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str) or not text.strip():
            return jsonify(error="Scrie un mesaj înainte de trimitere."), 400
        if len(text) > 4000:
            return jsonify(error="Mesajul poate avea maximum 4.000 de caractere."), 400
        text = text.strip()
        request_id = data.get("request_id", secrets.token_hex(24))
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 80:
            return jsonify(error="Identificatorul mesajului nu este valid."), 400
        current = conversation()
        if not current.lock.acquire(blocking=False):
            return jsonify(error="Așteaptă răspunsul la mesajul aflat deja în lucru."), 409
        try:
            human = next((item for item in current.messages
                          if item.get("request_id") == request_id and item["role"] == "user"), None)
            if human is not None and human["text"] != text:
                return jsonify(error="Acest identificator aparține altui mesaj."), 409
            previous_reply = next((item for item in current.messages
                                   if item.get("request_id") == request_id
                                   and item["role"] == "assistant"), None)
            if previous_reply is not None:
                # O reîncercare după pierderea conexiunii nu apelează modelul din nou.
                return jsonify(messages=current.messages, reply=previous_reply)
            if human is None:
                human = message("user", text)
                human["request_id"] = request_id
            else:
                current.messages.remove(human)
            human.update(status="pending")
            human.pop("error", None)
            current.messages = (current.messages + [human])[-100:]
            try:
                if current.client is None:
                    current.client = GeminiChat(
                        app.config["GEMINI_API_KEY"], app.config["GEMINI_MODEL"],
                        thinking_level=app.config["GEMINI_THINKING_LEVEL"],
                    )
                started = perf_counter()
                reply = current.client.send(text)
            except GeminiError as exc:
                human.update(status="failed", error=str(exc))
                return jsonify(error=str(exc)), 502
            human["status"] = "sent"
            assistant = message("assistant", reply)
            assistant["request_id"] = request_id
            current.messages = (current.messages + [assistant])[-100:]
            response = jsonify(messages=current.messages, reply=assistant)
            response.headers["Server-Timing"] = f"gemini;dur={(perf_counter() - started) * 1000:.1f}"
            return response
        finally:
            current.lock.release()

    @app.post("/api/transcribe")
    def transcribe():
        upload = request.files.get("audio")
        if upload is None:
            return jsonify(error="Lipsește înregistrarea audio."), 400
        audio = upload.read()
        try:
            with wave.open(BytesIO(audio), "rb") as wav:
                rate, frames = wav.getframerate(), wav.getnframes()
                if (wav.getnchannels() != 1 or wav.getsampwidth() != 2
                        or not 8000 <= rate <= 96000 or not 0 < frames <= rate * 61):
                    raise ValueError
                if len(wav.readframes(frames)) != frames * 2:
                    raise ValueError
        except (wave.Error, EOFError, ValueError):
            return jsonify(error="Înregistrare WAV invalidă. Încearcă din nou, maximum un minut."), 400
        try:
            started = perf_counter()
            text = transcribe_audio(audio, app.config["STT_URL"])
        except (requests.RequestException, ValueError):
            return jsonify(error="Transcrierea nu a reușit. Verifică dacă serverul STT este pornit."), 502
        if not text:
            return jsonify(error="Nu am recunoscut nicio replică. Încearcă să vorbești din nou."), 422
        response = jsonify(text=text)
        response.headers["Server-Timing"] = f"stt;dur={(perf_counter() - started) * 1000:.1f}"
        return response

    @app.post("/api/speech")
    def speech():
        data = request.get_json(silent=True)
        message_id = data.get("message_id") if isinstance(data, dict) else None
        audio_format = data.get("format", "mp3") if isinstance(data, dict) else "mp3"
        if audio_format not in ("mp3", "segments", "stream"):
            return jsonify(error="Formatul audio solicitat nu este valid."), 400
        current = conversation()
        with current.lock:
            reply = next((item for item in current.messages
                          if item["id"] == message_id and item["role"] == "assistant"), None)
            audio = current.audio_cache.get(message_id) if reply is not None else None
            if audio is not None:
                current.audio_cache.move_to_end(message_id)
        if reply is None:
            return jsonify(error="Răspunsul nu mai este disponibil pentru redare."), 404

        def remember(parts):
            with current.lock:
                if reply in current.messages:
                    current.audio_cache[message_id] = parts
                    # Maximum 4 răspunsuri audio și 4 MiB, inclusiv toate fragmentele.
                    while (len(current.audio_cache) > 4
                           or sum(len(part) for parts in current.audio_cache.values()
                                  for part in parts) > 4 * 1024 * 1024):
                        current.audio_cache.popitem(last=False)

        cached = audio is not None
        if audio_format == "stream":
            fragments = split_speech_text(reply["text"]) if not cached else []
            count = len(audio) if cached else len(fragments)

            def stream():
                parts = []
                # Închiderea răspunsului oprește și sarcinile de sinteză încă neîncepute.
                def ordered_parts():
                    if cached:
                        yield from audio
                    else:
                        yield from iter_speech_parts(fragments)

                try:
                    with closing(ordered_parts()) as source:
                        for index, part in enumerate(source):
                            parts.append(part)
                            yield app.json.dumps({
                                "audio": base64.b64encode(part).decode("ascii"),
                                "last": index + 1 == count,
                            }) + "\n"
                except SpeechError as exc:
                    yield app.json.dumps({"error": str(exc)}) + "\n"
                    return
                if not cached and parts:
                    remember(tuple(parts))
                yield app.json.dumps({"done": True}) + "\n"

            return Response(stream(), mimetype="application/x-ndjson", headers={
                "X-Audio-Cache": "hit" if cached else "miss",
                "X-Accel-Buffering": "no",
            })

        started = perf_counter()
        if not cached:
            try:
                audio = synthesize_speech_parts(reply["text"])
            except SpeechError as exc:
                return jsonify(error=str(exc)), 502
            remember(audio)
        if audio_format == "segments":
            response = jsonify(segments=[base64.b64encode(part).decode("ascii") for part in audio],
                               mime_type="audio/mpeg")
        else:
            response = send_file(BytesIO(b"".join(audio)), mimetype="audio/mpeg",
                                 download_name="raspuns.mp3", max_age=0)
        response.headers["Server-Timing"] = f"tts;dur={(perf_counter() - started) * 1000:.1f}"
        response.headers["X-Audio-Cache"] = "hit" if cached else "miss"
        return response

    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5000, help="Portul interfeței web (implicit 5000)")
    args = parser.parse_args(argv)
    create_app().run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
