"""Sinteză în română prin gTTS și redare MP3 din memorie cu ffplay."""

from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import re
import shutil
import subprocess

from gtts import gTTS, gTTSError


class SpeechError(RuntimeError):
    """Sinteza sau redarea audio nu a reușit."""


def split_speech_text(text: str, max_chars: int = 100) -> list[str]:
    """Preferă sfârșitul unei propoziții și nu taie cuvintele sau zecimalele."""
    if max_chars <= 0:
        raise ValueError("Lungimea fragmentelor trebuie să fie pozitivă.")
    remaining = " ".join(text.split())
    fragments = []
    while len(remaining) > max_chars:
        window = remaining[:max_chars + 1]
        boundaries = [match.end() for match in re.finditer(r'[.!?;:][\"»”)]*\s+', window)
                      if match.start() >= max_chars // 3]
        if not boundaries:
            boundaries = [match.start() for match in re.finditer(r"\s+", window)]
        # Un cuvânt foarte lung rămâne întreg, chiar dacă depășește ținta.
        cut = boundaries[-1] if boundaries else remaining.find(" ", max_chars)
        if cut < 0:
            break
        fragments.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    if remaining:
        fragments.append(remaining)
    return fragments


def _synthesize_fragment(text: str) -> bytes:
    try:
        with BytesIO() as audio:
            gTTS(text=text, lang="ro", timeout=(5, 30)).write_to_fp(audio)
            mp3 = audio.getvalue()
    except gTTSError:
        raise SpeechError(
            "gTTS nu a putut genera vocea. Verifică legătura la internet și încearcă din nou."
        ) from None
    if not mp3:
        raise SpeechError("gTTS a returnat audio gol.")
    return mp3


def iter_speech_parts(fragments: Sequence[str]) -> Iterator[bytes]:
    """Pornește în paralel sinteza și livrează fiecare rezultat în ordinea textului."""
    if not fragments:
        return
    if len(fragments) == 1:
        yield _synthesize_fragment(fragments[0])
        return
    workers = ThreadPoolExecutor(max_workers=min(3, len(fragments)))
    try:
        yield from workers.map(_synthesize_fragment, fragments)
    finally:
        workers.shutdown(wait=False, cancel_futures=True)


def synthesize_speech_parts(text: str) -> tuple[bytes, ...]:
    return tuple(iter_speech_parts(split_speech_text(text)))


def synthesize_speech(text: str) -> bytes:
    """Generează un MP3 complet, pentru clientul din terminal."""
    return b"".join(synthesize_speech_parts(text))


def speak_text(text: str) -> None:
    """Redă sincron la ieșirea audio implicită, fără fișiere temporare."""
    if not text.strip():
        return
    player = shutil.which("ffplay")
    if player is None:
        raise SpeechError(
            "Lipsește ffplay. Pe Ubuntu/Debian rulează: sudo apt install ffmpeg. "
            "Poți folosi --no-speech pentru răspunsuri doar în terminal."
        )
    mp3 = synthesize_speech(text)

    try:
        result = subprocess.run(
            [player, "-nodisp", "-autoexit", "-loglevel", "error", "-f", "mp3", "-i", "pipe:0"],
            input=mp3,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=300,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise SpeechError("Redarea audio a durat prea mult și a fost oprită.") from None
    except OSError:
        raise SpeechError("Nu pot porni ffplay. Verifică instalarea ffmpeg.") from None
    # ffplay poate întoarce cod 0 chiar dacă dispozitivul audio nu se deschide.
    if result.returncode != 0 or result.stderr.strip():
        raise SpeechError(
            "Nu am putut reda audio. Verifică ieșirea audio implicită și volumul sistemului."
        )
