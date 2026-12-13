import { Recorder } from "./recorder.js";
import { BufferedSpeechPlayer } from "./audio-player.js";

const $ = (id) => document.getElementById(id);
const input = $("message");
let messages = [];
let phase = "loading";
let voiceEnabled = true;
let recorder = null;
let recordingTimer;
let draftBeforeDictation = null;
const audioPlayer = new BufferedSpeechPlayer();
let playbackVersion = 0;
let pendingSpeech = null;
let speechRequest = null;
const hasMicrophone = Boolean(navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode);

const statusText = {
  loading: "Se deschide conversația…", idle: "Scrie un mesaj sau folosește microfonul.",
  opening: "Permite accesul la microfon în browser…", recording: "Te ascult…",
  transcribing: "Se transcrie mesajul tău…", thinking: "Asistentul pregătește un răspuns…",
  retrying: "Răspunsul a eșuat. Reîncerc automat mesajul…",
  speaking: "Se pregătește răspunsul vocal…",
  "speech-error": "Redarea a eșuat. Reîncearcă vocea sau dezactivează modul vocal pentru a continua.",
};

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", `#${name}`);
  svg.append(use);
  svg.setAttribute("aria-hidden", "true");
  return svg;
}

function showError(message = "") {
  $("error").textContent = message;
  $("error").hidden = !message;
}

function resizeInput() {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 140)}px`;
}

function updateControls() {
  const idle = phase === "idle";
  input.disabled = !idle;
  $("send").disabled = !idle || !input.value.trim();
  $("discard-transcript").hidden = !idle || draftBeforeDictation === null;
  $("new-chat").disabled = !idle;
  $("voice-toggle").disabled = !idle && phase !== "speech-error";
  $("record").disabled = !hasMicrophone || (!idle && phase !== "recording");
  $("record").classList.toggle("recording", phase === "recording");
  $("record").replaceChildren(icon(phase === "recording" ? "stop" : "mic"));
  const recordLabel = phase === "recording" ? "Oprește înregistrarea și transcrie" : "Înregistrează un mesaj vocal";
  $("record").setAttribute("aria-label", recordLabel);
  $("record").title = hasMicrophone ? recordLabel : "Microfonul necesită un browser compatibil pe localhost sau HTTPS.";
  input.placeholder = phase === "recording" ? "Te ascult… apasă din nou pe microfon pentru oprire." : "Scrie un mesaj…";
  document.querySelectorAll("[data-prompt], .retry-button").forEach((button) => { button.disabled = !idle; });
  document.querySelectorAll(".listen-button").forEach((button) => {
    button.disabled = !idle && !(phase === "speech-error" && button.dataset.messageId === pendingSpeech?.id);
  });
}

function setPhase(value) {
  phase = value;
  $("status").textContent = value === "idle" && draftBeforeDictation !== null
    ? "Verifică transcrierea înainte de trimitere."
    : statusText[value];
  $("status").dataset.phase = value;
  $("thinking").hidden = value !== "thinking" && value !== "retrying";
  $("chat-form").setAttribute("aria-busy", String(!["idle", "speech-error"].includes(value)));
  updateControls();
}

function scrollToEnd() {
  $("conversation").scrollTop = $("conversation").scrollHeight;
}

function renderMessages() {
  $("messages").replaceChildren();
  $("welcome").hidden = messages.length > 0;
  for (const message of messages) {
    const human = message.role === "user";
    const row = document.createElement("article");
    row.className = `message ${human ? "user" : "assistant"}${message.status === "failed" ? " failed" : ""}`;
    const avatar = document.createElement("span");
    avatar.className = `avatar ${human ? "user-avatar" : "assistant-avatar"}`;
    avatar.setAttribute("aria-hidden", "true");
    human ? avatar.textContent = "Tu" : avatar.append(icon("spark"));
    const body = document.createElement("div");
    body.className = "message-body";
    const meta = document.createElement("div");
    meta.className = "message-meta";
    const author = document.createElement("strong");
    author.textContent = human ? "Tu" : "Asistent";
    const time = document.createElement("span");
    time.textContent = ({ failed: "Mesaj eșuat", pending: "Se trimite…", retrying: "Se reîncearcă…" })[message.status]
      || new Date(message.created_at).toLocaleTimeString("ro-RO", { hour: "2-digit", minute: "2-digit" });
    meta.append(author, time);
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubble.textContent = message.text;
    body.append(meta, bubble);
    if (human && ["failed", "retrying"].includes(message.status)) {
      const notice = document.createElement("p");
      notice.className = "message-error";
      notice.textContent = message.status === "retrying"
        ? "Răspunsul a eșuat. Reîncerc automat…"
        : `Mesajul a eșuat. ${message.error || "Încearcă din nou."}`;
      body.append(notice);
      if (message.status === "failed") {
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "retry-button";
        retry.textContent = "Reîncearcă mesajul";
        retry.addEventListener("click", () => sendMessage(message.text, { retryMessage: message }));
        body.append(retry);
      }
    }
    if (!human) {
      const listen = document.createElement("button");
      listen.type = "button";
      listen.className = "listen-button";
      listen.dataset.messageId = message.id;
      const waiting = pendingSpeech?.id === message.id && phase === "speech-error";
      listen.append(icon("volume"), document.createTextNode(waiting ? "Reîncearcă redarea" : "Ascultă"));
      listen.addEventListener("click", () => playReply(message));
      body.append(listen);
    }
    row.append(avatar, body);
    $("messages").append(row);
  }
  updateControls();
  scrollToEnd();
}

async function request(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const error = new Error(data.error || "Cererea nu a reușit. Încearcă din nou.");
    error.status = response.status;
    throw error;
  }
  return response;
}

async function postJson(path, data, signal) {
  return request(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data), signal,
  });
}

function stopPlayback() {
  playbackVersion += 1;
  speechRequest?.abort();
  speechRequest = null;
  audioPlayer.stop();
}

async function playReply(message, continueTurn = false) {
  if (phase !== "idle" && !(phase === "speech-error" && pendingSpeech?.id === message.id)
      && !(continueTurn && ["thinking", "retrying"].includes(phase))) return;
  showError();
  stopPlayback();
  audioPlayer.prime();
  const version = playbackVersion;
  speechRequest = new AbortController();
  pendingSpeech = message;
  setPhase("speaking");
  renderMessages();
  try {
    const response = await postJson("/api/speech", { message_id: message.id, format: "stream" }, speechRequest.signal);
    if (version !== playbackVersion) return;
    await audioPlayer.play(response.body, {
      onPlaying: () => { $("status").textContent = "Se redă răspunsul… Așteaptă terminarea redării pentru următorul mesaj."; },
      onBuffering: () => { $("status").textContent = "Se încarcă următorul fragment audio…"; },
    });
    if (version !== playbackVersion) return;
    stopPlayback();
    pendingSpeech = null;
    setPhase("idle");
    renderMessages();
  } catch (error) {
    if (version !== playbackVersion) return;
    stopPlayback();
    setPhase("speech-error");
    renderMessages();
    showError(error.name === "NotAllowedError"
      ? "Browserul a oprit redarea automată. Apasă «Reîncearcă redarea» sub răspuns."
      : (error.message || "Vocea nu este disponibilă acum. Reîncearcă redarea."));
  }
}

async function sendMessage(text, { retryMessage = null, fromComposer = false } = {}) {
  text = text.trim();
  if (phase !== "idle" || !text) return;
  if (text.length > 4000) { showError("Mesajul poate avea maximum 4.000 de caractere."); return; }
  showError();
  if (voiceEnabled) audioPlayer.prime();
  if (fromComposer) {
    draftBeforeDictation = null;
    input.value = "";
    resizeInput();
  }
  const pending = retryMessage || {
    id: crypto.randomUUID(), request_id: crypto.randomUUID(), role: "user", text,
    created_at: new Date().toISOString(),
  };
  pending.status = "pending";
  delete pending.error;
  if (!retryMessage) messages.push(pending);
  setPhase("thinking");
  renderMessages();
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const response = await postJson("/api/chat", { text, request_id: pending.request_id });
      const data = await response.json();
      messages = data.messages;
      showError();
      // Trimiterea rămâne blocată între răspunsul text și finalul redării.
      renderMessages();
      if (voiceEnabled) await playReply(data.reply, true);
      else { setPhase("idle"); renderMessages(); }
      return;
    } catch (error) {
      pending.error = error.message || "Nu pot contacta aplicația. Verifică legătura.";
      if (attempt === 0 && (!error.status || error.status >= 500 || error.status === 429)) {
        pending.status = "retrying";
        setPhase("retrying");
        renderMessages();
        showError(`${pending.error} Reîncerc automat în două secunde.`);
        await new Promise((resolve) => setTimeout(resolve, 2000));
      } else {
        pending.status = "failed";
        setPhase("idle");
        renderMessages();
        showError("Mesajul a eșuat. Apasă «Reîncearcă mesajul» pentru a-l retrimite.");
        return;
      }
    }
  }
}

async function startRecording() {
  if (phase !== "idle") return;
  showError();
  if (voiceEnabled) audioPlayer.prime();
  setPhase("opening");
  recorder = new Recorder();
  try {
    await recorder.start();
    const start = Date.now();
    setPhase("recording");
    recordingTimer = setInterval(() => {
      const seconds = Math.floor((Date.now() - start) / 1000);
      $("status").textContent = `Înregistrez · 0:${String(seconds).padStart(2, "0")} / 1:00 · Apasă microfonul pentru oprire.`;
      if (seconds >= 60) finishRecording();
    }, 250);
  } catch (error) {
    recorder = null;
    setPhase("idle");
    showError(error.name === "NotAllowedError"
      ? "Accesul la microfon este blocat. Permite-l din setările browserului sau scrie mesajul."
      : "Nu pot deschide microfonul. Verifică dispozitivul și permisiunile browserului.");
  }
}

async function finishRecording() {
  if (phase !== "recording") return;
  clearInterval(recordingTimer);
  setPhase("transcribing");
  try {
    const audio = await recorder.stop();
    recorder = null;
    const form = new FormData();
    form.append("audio", audio, "replica.wav");
    const response = await request("/api/transcribe", { method: "POST", body: form });
    const data = await response.json();
    const transcript = typeof data.text === "string" ? data.text.trim() : "";
    if (!transcript) throw new Error("Nu am recunoscut nicio replică. Încearcă din nou.");
    draftBeforeDictation ??= input.value;
    const separator = input.value && !input.value.endsWith("\n") ? "\n" : "";
    input.value += separator + transcript;
    resizeInput();
    setPhase("idle");
    input.focus();
  } catch (error) {
    await recorder?.cancel();
    recorder = null;
    setPhase("idle");
    showError(error.message || "Nu am putut transcrie replica. Încearcă din nou.");
  }
}

function submitDraft(event) {
  event.preventDefault();
  return sendMessage(input.value, { fromComposer: true });
}

$("chat-form").addEventListener("submit", submitDraft);
input.addEventListener("input", () => { resizeInput(); updateControls(); });
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    submitDraft(event);
  }
});
$("discard-transcript").addEventListener("click", () => {
  if (phase !== "idle" || draftBeforeDictation === null) return;
  input.value = draftBeforeDictation;
  draftBeforeDictation = null;
  showError();
  resizeInput();
  setPhase("idle");
  input.focus();
});
document.querySelectorAll("[data-prompt]").forEach((button) => button.addEventListener("click", () => sendMessage(button.dataset.prompt)));
$("record").addEventListener("click", () => phase === "recording" ? finishRecording() : startRecording());
$("voice-toggle").addEventListener("click", () => {
  if (phase !== "idle" && phase !== "speech-error") return;
  voiceEnabled = !voiceEnabled;
  $("voice-toggle").setAttribute("aria-pressed", String(voiceEnabled));
  $("voice-toggle").querySelector("svg").replaceWith(icon(voiceEnabled ? "volume" : "muted"));
  $("voice-toggle").querySelector("span").textContent = voiceEnabled ? "Voce activă" : "Voce oprită";
  if (!voiceEnabled && phase === "speech-error") {
    stopPlayback();
    pendingSpeech = null;
    showError();
    setPhase("idle");
    renderMessages();
  }
});
$("new-chat").addEventListener("click", async () => {
  if (phase !== "idle") return;
  showError();
  setPhase("loading");
  try {
    await postJson("/api/conversation/reset", {});
    messages = [];
    draftBeforeDictation = null;
    input.value = "";
    resizeInput();
    renderMessages();
  } catch (error) { showError(error.message); }
  finally { setPhase("idle"); }
});
window.addEventListener("pagehide", () => { clearInterval(recordingTimer); recorder?.cancel(); stopPlayback(); audioPlayer.close(); });

try {
  const response = await request("/api/conversation");
  messages = (await response.json()).messages;
  renderMessages();
} catch { showError("Nu pot încărca conversația. Verifică serverul și reîncarcă pagina."); }
finally { setPhase("idle"); }
