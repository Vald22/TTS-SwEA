# from gtts import gTTS

# text='Ceau! Eu sunt Vlad!'
# tts=gTTS(text=text, lang='ro')
# tts.save('salut.mp3')

from pathlib import Path
import requests

cale_audio = Path(__file__).with_name("inregistrare.wav")

with cale_audio.open("rb") as audio:
    raspuns = requests.post(
        "http://127.0.0.1:8888/transcribe",
        files={"file": ("inregistrare.wav", audio, "audio/wav")},
        timeout=300,
    )

raspuns.raise_for_status()
rezultat = raspuns.json()

if rezultat.get("status") == "OK":
    print("Text recunoscut:", rezultat["transcription"])
else:
    print("Eroare:", rezultat.get("message", rezultat))