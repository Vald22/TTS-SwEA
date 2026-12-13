# TTS-SwEA

Captare live de la microfon și transcriere în română prin serverul STT existent.
Fiecare replică este înregistrată în memorie și trimisă la oprire. Nu se creează
fișiere audio pe disc de către client. Serverul poate avea propriul mecanism de
stocare. Aceasta nu este încă transcriere incrementală în timpul vorbirii.

## Structura proiectului

```text
TTS-SwEA/
├── tts_swea/           # Codul aplicației
│   ├── __init__.py
│   ├── __main__.py     # Pornire cu python -m tts_swea
│   ├── cli.py          # Captare, transcriere și bucla conversației
│   ├── gemini.py       # Clientul API Gemini
│   ├── speech.py       # Sinteză gTTS și redare audio
│   ├── web.py          # Serverul interfeței web
│   ├── templates/      # Pagina de chat
│   └── static/         # Stiluri, chat și captare WAV în browser
├── assets/
│   └── audio/
│       └── test.wav    # Fișier audio pentru demonstrații
├── tests/              # Teste automate
├── tts.py              # Pornire cu comenzile existente
├── requirements.txt
├── .env                # Configurare locală, exclusă din Git
├── .env.example        # Exemplu de configurare
├── .gitignore
└── README.md
```

Rulează comenzile de mai jos din rădăcina proiectului. Configurarea `.env` se
încarcă din rădăcina proiectului, inclusiv când programul este lansat din alt
director. Mediul virtual `.venv/` și fișierele cache Python sunt excluse din Git.

## Instalare

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Pe Ubuntu/Debian, dacă lipsește biblioteca PortAudio:

```bash
sudo apt install libportaudio2
```

Pentru redarea răspunsurilor prin gTTS este necesar și `ffplay`, inclus în FFmpeg:

```bash
sudo apt install ffmpeg
```

## Utilizare

### Serverul RobinASR în Docker

Pentru transcrierea în română de la microfon sau din fișiere audio, pornește
serviciul Docker și descarcă imaginea RobinASR pentru CPU.

```bash
sudo systemctl start docker
sudo docker pull racai/robinasr:cpu
```

Apoi pornește containerul din imaginea descărcată.

```bash
sudo docker run --rm --name robinasr \
  -p 127.0.0.1:8888:8888 \
  racai/robinasr:cpu
```

Lasă containerul să ruleze și pornește aplicația într-un alt terminal.
Serverul de transcriere va fi disponibil la `http://127.0.0.1:8888/transcribe`.

Pentru a opri containerul, rulează comanda de mai jos dintr-un alt terminal.
Opțiunea `--rm` face ca Docker să elimine automat containerul după oprire.

```bash
sudo docker stop robinasr
```

### Interfața web

Cu cheia Gemini completată în `.env`, pornește aplicația:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m tts_swea.web
```

Deschide **http://127.0.0.1:5000** în browser.

- Scrie un mesaj și apasă **Enter** sau butonul de trimitere. **Shift + Enter**
  adaugă un rând nou.
- Pentru voce, pornește serverul STT și apasă microfonul. Permite accesul în
  browser, vorbește și apasă din nou pentru oprire și transcriere. Înregistrarea
  se oprește automat după un minut. Textul recunoscut apare în câmpul de mesaj,
  unde îl poți corecta înainte de a apăsa **Trimite** sau **Enter**. Cu
  **Renunță la transcriere** revii la textul scris înainte de dictare.
- Mesajul recunoscut și răspunsul AI apar în aceeași conversație. Răspunsurile
  sunt redate prin gTTS în română, direct în browser, la ieșirea audio aleasă în
  sistem. **Voce activă** comută redarea automată; **Ascultă** reia un răspuns.
  Dacă browserul blochează redarea automată, folosește **Reîncearcă redarea**.
- **Conversație nouă** golește chatul și contextul Gemini.

Trimiterea, microfonul și comenzile conversației sunt blocate cât timp se
generează răspunsul. La o eroare temporară, mesajul este reîncercat automat o
singură dată, după două secunde. Dacă eroarea persistă, mesajul apare marcat
**Mesaj eșuat**, cu detalii și butonul **Reîncearcă mesajul**. Reîncercarea
folosește același identificator și nu dublează mesajele sau răspunsurile deja
generate. Starea de eșec este păstrată și la reîncărcarea paginii.

Cu vocea activă, trimiterea rămâne blocată pe durata generării audio și până
la sfârșitul efectiv al redării. Comutatorul de voce este blocat în acest
interval. Dacă sinteza sau redarea eșuează, chatul arată eroarea și permite
**Reîncearcă redarea**; mesajele noi rămân blocate cât timp vocea este activă.
În această stare poți dezactiva explicit vocea pentru a continua în scris.

Chatul text funcționează și fără serverul STT. Pentru un alt URL de transcriere,
adaugă `STT_URL=http://127.0.0.1:8888/transcribe` în `.env`. Pentru alt port:

```bash
python -m tts_swea.web --port 5001
```

Interfața este destinată demonstrației locale. Microfonul din browser necesită
`localhost`/`127.0.0.1` sau HTTPS. Cheia API rămâne pe server. Conversațiile sunt
separate prin sesiunea browserului și sunt păstrate numai în RAM (maximum 32 de
conversații, câte 100 de mesaje afișate). Reîncărcarea paginii păstrează conversația
cât timp serverul și sesiunea rămân active; repornirea serverului golește istoricul.
Înregistrările WAV și răspunsurile MP3 sunt prelucrate în memorie.
În interfața web nu este necesar `ffplay`; acesta este folosit doar pentru CLI.

### Viteza răspunsurilor

Modelul implicit este `gemini-3.5-flash-lite`, pentru latență redusă și conversații
demonstrative, cu acces gratuit în limitele proiectului. Acesta își păstrează
nivelul nativ minim de raționament. Răspunsurile sunt cerute în 1–3 propoziții
scurte; dacă ceri detalii, modelul poate răspunde pe larg.

Pentru sarcini complexe, poți reveni la modelul mai puternic și îi poți regla
nivelul de raționament în `.env`, apoi reporni serverul:

```dotenv
GEMINI_MODEL=gemini-3.8-flash
GEMINI_THINKING_LEVEL=medium
```

Pentru `gemini-3.8-flash`, aplicația folosește `low` dacă nu configurezi această
variabilă. Sunt acceptate `low`, `medium`, `high` și `auto` (setarea nativă a modelului).
Această opțiune se aplică numai modelului `gemini-3.8-flash`; alte modele își
păstrează configurația nativă. Reducerea nivelului de raționament poate afecta
răspunsurile la probleme complexe. Bugetul maxim de ieșire nu este redus, pentru
a evita tăierea răspunsului înainte de generarea textului.

Interfața web generează în paralel până la trei fragmente de voce și le trimite
pe măsură ce sunt gata, în ordinea textului. Browserul pornește când are cel
puțin trei secunde de audio pregătit sau a primit ultimul fragment. Fragmentele
sunt programate consecutiv pe același ceas audio. Dacă un fragment întârzie și
bufferul se golește, redarea reia după ce acumulează din nou suficient audio.

Ultimele 4 răspunsuri audio complete sunt păstrate în memoria fiecărei conversații, în
limita a 4 MiB. La **Ascultă**, un MP3 păstrat este refolosit fără un nou apel
gTTS. **Conversație nouă** golește și acest cache. Prima sinteză necesită în
continuare acces la serviciul gTTS.

Răspunsurile HTTP de transcriere și de generare a textului includ antetul
`Server-Timing`, cu timpii `stt` și `gemini`.
Timpii depind și de conexiunea la internet, serviciile externe și lungimea
răspunsurilor. Blocarea trimiterii până la terminarea redării rămâne activă.

### Terminal

Pornește serverul tău STT care expune `POST http://127.0.0.1:8888/transcribe`, apoi:

```bash
python tts.py
```

1. Apasă **Enter** pentru a deschide microfonul.
2. Vorbește după mesajul „Înregistrez...”.
3. Apasă din nou **Enter** pentru oprire și trimitere către STT.
4. Textul recunoscut apare în terminal. Repetă pentru următoarea replică.
5. Introdu **q** la începutul unei replici sau apasă **Ctrl+C** pentru ieșire.
   Ctrl+C în timpul captării închide microfonul și anulează replica curentă.

Captarea folosește microfonul implicit, mono PCM pe 16 biți, la frecvența lui
implicită. Alege alt microfon cu ID-ul sau numele din lista dispozitivelor:

```bash
python tts.py --list-devices
python tts.py --device 2
python tts.py --device "numele microfonului"
python tts.py --url http://127.0.0.1:8888/transcribe
```

Poți folosi în continuare fișierele existente:

```bash
python tts.py --file assets/audio/test.wav
```

Contractul serverului rămâne același: upload multipart în câmpul `file`, cu audio
WAV, și răspuns JSON `{"status": "OK", "transcription": "textul recunoscut"}`.
`transcribe_audio(audio, url)` întoarce textul recunoscut. Opțional, acesta este
trimis către Gemini pentru un răspuns în terminal, redat automat la ieșirea audio
implicită prin gTTS în limba română.

Captarea folosește [`sounddevice.RawInputStream`](https://python-sounddevice.readthedocs.io/en/latest/api/raw-streams.html),
care permite prelucrarea audio fără NumPy.

## Gemini API

1. Intră în [Google AI Studio](https://aistudio.google.com/apikey) cu contul Google.
2. Selectează **Create API key** și creează/alege un proiect marcat **Free**.
   Abonamentul din aplicația Gemini nu înlocuiește cheia API. Cota API este
   asociată proiectului cheii, iar un proiect cu facturare activată poate genera
   costuri. Pentru demonstrația gratuită folosește un proiect Free.
3. Copiază `.env.example` în `.env` dacă fișierul local nu există deja:

   ```bash
   cp -n .env.example .env
   ```

4. Editează `.env` local și completează `GEMINI_API_KEY` cu cheia generată.
   Fișierul este exclus din Git. Nu pune cheia în cod sau în conversații.
   `GEMINI_MODEL=gemini-3.5-flash-lite` este modelul implicit; îl poți schimba cu
   un model disponibil în proiectul tău. Variabilele deja exportate în terminal
   au prioritate față de `.env`.
5. Actualizează dependențele și verifică API-ul independent de microfon/STT:

   ```bash
   python -m pip install -r requirements.txt
   python tts.py --prompt "Salut! Explică în două propoziții ce este inteligența artificială."
   ```

Pornește serverul STT și apoi conversația de la microfon:

```bash
python tts.py --gemini
```

Poți porni aceeași aplicație și cu `python -m tts_swea --gemini`.

După fiecare transcriere, răspunsul Gemini apare în terminal și este rostit în
română prin gTTS (`lang="ro"`). Redarea se termină înainte de următoarea captare;
microfonul rămâne închis în timpul răspunsului. MP3-ul este generat în memorie și
trimis către `ffplay`, fără fișiere audio temporare. Se folosește ieșirea audio
implicită a sistemului; selectează boxele dorite în setările de sunet.
gTTS necesită internet și trimite textul răspunsului către serviciul Google
Translate pentru sinteză; nu necesită o cheie API suplimentară.
O eroare de sinteză sau redare este afișată, iar conversația continuă cu text.

Textul transcris și contextul ultimelor maximum 10 schimburi reușite sunt trimise către Google;
clientul păstrează istoricul numai în memorie, până la închiderea programului.
Clientul trimite audio numai către serverul STT configurat.
Replicile goale nu sunt trimise către Gemini. O eroare API este afișată, iar
următoarea replică poate fi înregistrată fără repornirea programului.

Alte exemple:

```bash
python tts.py --gemini --file assets/audio/test.wav
python tts.py --gemini --model gemini-3.5-flash-lite
python tts.py --gemini --no-speech
```

`--prompt` și `--file --gemini` redau și ele răspunsul vocal. Adaugă
`--no-speech` la orice comandă Gemini pentru a primi doar text.

Fără `--gemini`, programul face doar transcriere. `--prompt` activează Gemini
direct. La HTTP 429 așteaptă și verifică limitele proiectului în AI Studio;
programul nu reîncearcă automat și nu activează facturarea.

Referințe: [chei API](https://ai.google.dev/gemini-api/docs/api-key),
[modele și nivel gratuit](https://ai.google.dev/gemini-api/docs/pricing),
[facturare și cote](https://ai.google.dev/gemini-api/docs/billing).

## Verificare

```bash
python -m unittest discover -s tests -v
```

Testele pentru blocarea interfeței, reîncercări și finalizarea redării folosesc
DOM, rețea și audio simulate. Cu Node.js disponibil, le poți rula fără pachete
suplimentare:

```bash
node --input-type=module -e 'const {runFrontendTests} = await import("./tests/frontend_chat.mjs"); console.log(await runFrontendTests());'
```

Testele simulează microfonul, serverele și playerul audio. Verificarea reală a
conversației necesită microfon, ieșire audio, internet și serverul STT pornit.
