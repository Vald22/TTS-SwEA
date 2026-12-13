"""Captare și transcriere prin STT local, cu răspuns Gemini și voce gTTS în română."""

import argparse
from io import BytesIO
import os
from pathlib import Path
import sys
import wave

import requests

from .gemini import DEFAULT_MODEL, GeminiChat, GeminiError
from .speech import SpeechError, speak_text


DEFAULT_URL = "http://127.0.0.1:8888/transcribe"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def audio_backend():
    # Importul întârziat permite transcrierea fișierelor și fără microfon.
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "Captarea audio necesită sounddevice și PortAudio. "
            "Rulează: python -m pip install -r requirements.txt. "
            "Pe Ubuntu/Debian instalează și: sudo apt install libportaudio2"
        ) from exc
    return sounddevice


def record_audio(device=None) -> bytes:
    """Înregistrează până la Enter și întoarce un WAV mono PCM în memorie."""
    sd = audio_backend()
    chunks = []
    audio_errors = []

    def receive_audio(indata, frames, time_info, status):
        if status:
            audio_errors.append(str(status))
        chunks.append(bytes(indata))

    try:
        info = sd.query_devices(device, "input")
        sample_rate = int(info["default_samplerate"])
        with sd.RawInputStream(
            device=device,
            samplerate=sample_rate,
            channels=1,
            dtype="int16",
            callback=receive_audio,
        ):
            input("Înregistrez... Vorbește, apoi apasă Enter pentru oprire.\n")
    except sd.PortAudioError as exc:
        raise RuntimeError(
            "Nu pot accesa microfonul. Verifică permisiunile și dispozitivul "
            "ales (--list-devices / --device). " + str(exc)
        ) from exc

    if audio_errors:
        raise ValueError(
            "Captarea audio a pierdut date; încearcă din nou. "
            + "; ".join(sorted(set(audio_errors)))
        )
    if not chunks or not any(chunks):
        raise ValueError("Nu am captat audio. Încearcă o înregistrare mai lungă.")

    # WAV există numai în RAM; requests îl trimite ca upload multipart.
    with BytesIO() as buffer:
        with wave.open(buffer, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(sample_rate)
            for chunk in chunks:
                # PortAudio furnizează int16 în ordinea nativă a platformei.
                if sys.byteorder == "big":
                    from array import array

                    samples = array("h", chunk)
                    samples.byteswap()
                    chunk = samples.tobytes()
                audio.writeframesraw(chunk)
        return buffer.getvalue()


def transcribe_audio(audio: bytes, url: str = DEFAULT_URL) -> str:
    """Trimite audio serverului existent și întoarce textul recunoscut."""
    response = requests.post(
        url,
        files={"file": ("inregistrare.wav", audio, "audio/wav")},
        timeout=(5, 300),
    )
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict):
        raise ValueError("Serverul a întors un răspuns invalid; se aștepta un obiect JSON.")
    if result.get("status") != "OK":
        raise ValueError(f"Serverul de transcriere: {result.get('message', result)}")
    text = result.get("transcription")
    if not isinstance(text, str):
        raise ValueError("Răspunsul serverului nu conține un text de transcriere valid.")
    return text.strip()


def print_reply(chat, text: str, speech: bool = True) -> None:
    reply = chat.send(text)
    print(f"Gemini: {reply}", flush=True)
    if speech:
        print("Se redă răspunsul în română...", flush=True)
        try:
            speak_text(reply)
        except SpeechError as exc:
            # Textul și istoricul rămân disponibile dacă vocea nu funcționează.
            print(f"Eroare voce: {exc}", file=sys.stderr)


def print_transcription(audio: bytes, url: str, chat=None, speech: bool = True) -> None:
    print("Se transcrie...", flush=True)
    text = transcribe_audio(audio, url)
    print(f"Text recunoscut: {text}" if text else "Nu a fost recunoscută nicio replică.")
    if text and chat is not None:
        print("Gemini generează răspunsul...", flush=True)
        print_reply(chat, text, speech)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="URL-ul serverului STT")
    parser.add_argument("--device", help="ID-ul sau numele microfonului")
    parser.add_argument("--list-devices", action="store_true", help="Listează dispozitivele audio")
    parser.add_argument("--file", type=Path, help="Transcrie un fișier existent în locul microfonului")
    parser.add_argument("--gemini", action="store_true", help="Trimite textul transcris către Gemini")
    parser.add_argument("--model", help="ID model Gemini (implicit GEMINI_MODEL din .env)")
    parser.add_argument("--prompt", help="Testează Gemini cu text, fără microfon sau STT")
    parser.add_argument("--no-speech", action="store_true", help="Dezactivează redarea vocală gTTS")
    args = parser.parse_args(argv)
    if args.prompt is not None and (args.file or args.list_devices):
        parser.error("--prompt nu se combină cu --file sau --list-devices")
    device = int(args.device) if args.device and args.device.isdecimal() else args.device

    try:
        if args.list_devices:
            sd = audio_backend()
            try:
                print(sd.query_devices())
            except sd.PortAudioError as exc:
                raise RuntimeError(f"Nu pot lista dispozitivele audio: {exc}") from exc
            return 0
        chat = None
        if args.gemini or args.prompt is not None:
            try:
                from dotenv import load_dotenv
            except ImportError:
                raise RuntimeError(
                    "Configurarea Gemini necesită: python -m pip install -r requirements.txt"
                ) from None
            load_dotenv(PROJECT_ROOT / ".env", override=False)
            chat = GeminiChat(
                os.getenv("GEMINI_API_KEY", ""),
                args.model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
                thinking_level=os.getenv("GEMINI_THINKING_LEVEL", "low"),
            )
            print(f"Gemini activ ({chat.model}). Textul și contextul conversației sunt trimise către Google.")
        if args.prompt is not None:
            print_reply(chat, args.prompt, speech=not args.no_speech)
            return 0
        if args.file:
            print_transcription(args.file.read_bytes(), args.url, chat, speech=not args.no_speech)
            return 0

        print("Transcriere de la microfon. Ctrl+C pentru ieșire.")
        while True:
            command = input("\nEnter pentru o replică nouă sau q + Enter pentru ieșire: ")
            if command.strip().lower() == "q":
                return 0
            try:
                audio = record_audio(device)
                print_transcription(audio, args.url, chat, speech=not args.no_speech)
            except (requests.RequestException, ValueError, GeminiError) as exc:
                # O cerere eșuată nu închide conversația.
                print(f"Eroare: {exc}", file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print("\nSesiune încheiată.")
        return 0
    except (requests.RequestException, OSError, RuntimeError, ValueError) as exc:
        print(f"Eroare: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
