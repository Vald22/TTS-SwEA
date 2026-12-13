// Teste ale codului real de chat, cu DOM, rețea și audio simulate, fără servicii externe.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { atob } from "node:buffer";
import { ReadableStream } from "node:stream/web";
import { TextDecoder, TextEncoder } from "node:util";
import vm from "node:vm";

class Element {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.dataset = {};
    this.style = {};
    this.attributes = {};
    this.listeners = {};
    this.className = "";
    this.value = "";
    this.disabled = false;
    this.scrollHeight = 40;
    this.classList = { toggle: (name, enabled) => {
      const classes = new Set(this.className.split(" ").filter(Boolean));
      enabled ? classes.add(name) : classes.delete(name);
      this.className = [...classes].join(" ");
    } };
  }
  set textContent(value) { this.text = value; this.children = []; }
  get textContent() { return (this.text || "") + this.children.map((child) => child.textContent).join(""); }
  append(...children) { children.forEach((child) => { child.parent = this; this.children.push(child); }); }
  replaceChildren(...children) { this.text = ""; this.children = []; this.append(...children); }
  replaceWith(child) { this.parent.children[this.parent.children.indexOf(this)] = child; child.parent = this.parent; }
  setAttribute(name, value) { this.attributes[name] = value; }
  focus() { this.focused = true; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  emit(name, event = {}) { if (!this.disabled) return this.listeners[name]?.(event); }
  descendants() { return this.children.flatMap((child) => [child, ...child.descendants()]); }
  querySelector(tag) { return this.descendants().find((child) => child.tag === tag); }
}

const response = (data, status = 200) => ({
  ok: status < 400, status,
  json: async () => JSON.parse(JSON.stringify(data)),
});

const line = (record) => new TextEncoder().encode(`${JSON.stringify(record)}\n`);

function speechResponse(segments = ["bXAz"]) {
  return {
    ...response({}),
    body: new ReadableStream({ start(controller) {
      segments.forEach((audio, index) => {
        controller.enqueue(line({ audio, last: index === segments.length - 1 }));
      });
      controller.enqueue(line({ done: true }));
      controller.close();
    } }),
  };
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

async function drain() { for (let i = 0; i < 30; i += 1) await Promise.resolve(); }

function success(body) {
  const human = { id: "human", request_id: body.request_id, role: "user", text: body.text, status: "sent", created_at: "2026-12-13T12:00:00Z" };
  const assistant = { id: "reply", request_id: body.request_id, role: "assistant", text: "Bună ziua!", created_at: human.created_at };
  return response({ messages: [human, assistant], reply: assistant });
}

async function setup(options = {}) {
  const root = new Element();
  const elements = {};
  for (const id of ["message", "send", "new-chat", "record", "voice-toggle", "status", "thinking",
    "chat-form", "conversation", "messages", "welcome", "error", "discard-transcript"]) {
    elements[id] = new Element();
    root.append(elements[id]);
  }
  elements["voice-toggle"].append(new Element("svg"), new Element("span"), new Element("span"));
  const suggestion = new Element("button");
  suggestion.dataset.prompt = "Salut";
  root.append(suggestion);
  const document = {
    getElementById: (id) => elements[id],
    createElement: (tag) => new Element(tag),
    createElementNS: (namespace, tag) => Object.assign(new Element(tag), { namespaceURI: namespace }),
    createTextNode: (text) => { const node = new Element("text"); node.textContent = text; return node; },
    querySelectorAll: (selector) => root.descendants().filter((element) => selector.split(", ").some((part) =>
      part === "[data-prompt]" ? "prompt" in element.dataset : element.className.split(" ").includes(part.slice(1)))),
  };
  const requests = [], timers = [], audios = [];
  const state = { audioBlocked: false };
  const contexts = [], decoded = [];
  class AudioBuffer {
    constructor(channels = 1, frames = 10, sampleRate = 1000) {
      this.numberOfChannels = channels;
      this.length = frames;
      this.sampleRate = sampleRate;
      this.data = Array.from({ length: channels }, () => new Float32Array(frames).fill(0.5));
    }
    getChannelData(channel) { return this.data[channel]; }
  }
  class AudioContext {
    constructor() {
      this.state = state.audioBlocked ? "suspended" : "running";
      this.sampleRate = 1000;
      this.currentTime = 0;
      this.destination = {};
      contexts.push(this);
    }
    async resume() { if (!state.audioBlocked) this.state = "running"; }
    async close() { this.state = "closed"; }
    async decodeAudioData(bytes) {
      const marker = new Uint8Array(bytes)[0];
      decoded.push(marker);
      return options.decode ? options.decode(marker) : new AudioBuffer();
    }
    createBuffer(channels, frames, rate) { return new AudioBuffer(channels, frames, rate); }
    createBufferSource() {
      const context = this;
      const source = {
        started: false, connect() {}, disconnect() {}, stop() {},
        start(when, offset, duration) { this.started = true; Object.assign(this, { when, offset, duration }); },
        finish() { this.onended?.(); },
        fail() { context.state = "interrupted"; context.onstatechange?.(); },
      };
      audios.push(source);
      return source;
    }
  }
  const context = vm.createContext({
    document, navigator: { mediaDevices: { getUserMedia() {} } },
    window: { AudioWorkletNode: class {}, addEventListener() {} },
    crypto: { randomUUID }, AudioContext, atob, TextDecoder,
    Recorder: class {
      async start() {}
      async stop() { return "wav"; }
      async cancel() {}
    },
    FormData: class {
      append(name, value, filename) { this.audio = { name, value, filename }; }
    },
    AbortController: class { abort() {} },
    setTimeout: (callback, delay) => { timers.push({ callback, delay }); },
    setInterval() {},
    clearInterval() {},
    fetch: async (path, request = {}) => {
      if (path === "/api/transcribe") {
        requests.push({ path, body: request.body });
        return options.transcribe ? options.transcribe() : response({ text: "Buna dimineata" });
      }
      const body = request.body ? JSON.parse(request.body) : null;
      requests.push({ path, body });
      if (path === "/api/chat") return options.chat ? options.chat(body) : success(body);
      if (path === "/api/speech") return options.speech ? options.speech(body) : speechResponse();
      return response({ messages: options.messages || [] });
    },
  });
  const code = (await readFile(new URL("../tts_swea/static/chat.js", import.meta.url), "utf8"))
    .replace(/^import .*;\n/gm, "");
  const playerCode = (await readFile(new URL("../tts_swea/static/audio-player.js", import.meta.url), "utf8"))
    .replace("export class BufferedSpeechPlayer", "class BufferedSpeechPlayer");
  await vm.runInContext(`(async () => { ${playerCode}\n${code}\n globalThis.app = {
    sendMessage, playReply, get phase() { return phase; }, get messages() { return messages; },
    get voiceEnabled() { return voiceEnabled; }, get pendingSpeech() { return pendingSpeech; },
    get player() { return audioPlayer; }
  }; })()`, context);
  return { app: context.app, elements, document, requests, timers, audios, state, suggestion, contexts, decoded, AudioBuffer };
}

export async function runFrontendTests() {
  const passed = [];
  async function check(name, run) { await run(); passed.push(name); }

  await check("Dictarea rămâne în câmpul de mesaj până la confirmare și trimite textul corectat", async () => {
    const ui = await setup();
    ui.elements["voice-toggle"].emit("click");
    await ui.elements.record.emit("click");
    await ui.elements.record.emit("click");
    assert.deepEqual(ui.requests.map(({ path }) => path), ["/api/conversation", "/api/transcribe"]);
    assert.equal(ui.app.messages.length, 0);
    assert.equal(ui.elements.message.value, "Buna dimineata");
    assert.equal(ui.elements.message.disabled, false);
    assert.equal(ui.elements.send.disabled, false);
    assert.equal(ui.elements["discard-transcript"].hidden, false);
    ui.elements.message.value = "Bună dimineața!";
    await ui.elements["chat-form"].emit("submit", { preventDefault() {} });
    assert.equal(ui.requests.at(-1).path, "/api/chat");
    assert.equal(ui.requests.at(-1).body.text, "Bună dimineața!");
    assert.equal(ui.elements["discard-transcript"].hidden, true);
  });

  await check("Renunțarea la transcriere restaurează textul scris anterior", async () => {
    const ui = await setup();
    ui.elements.message.value = "Text scris anterior.";
    await ui.elements.record.emit("click");
    await ui.elements.record.emit("click");
    assert.equal(ui.elements.message.value, "Text scris anterior.\nBuna dimineata");
    ui.elements["discard-transcript"].emit("click");
    assert.equal(ui.elements.message.value, "Text scris anterior.");
    assert.equal(ui.elements["discard-transcript"].hidden, true);
    assert.equal(ui.requests.some(({ path }) => path === "/api/chat"), false);
  });

  await check("O eroare de transcriere păstrează textul scris și afișează eroarea", async () => {
    const ui = await setup({ transcribe: () => response({ error: "Nu am recunoscut nicio replică." }, 422) });
    ui.elements.message.value = "Întrebarea mea";
    await ui.elements.record.emit("click");
    await ui.elements.record.emit("click");
    assert.equal(ui.elements.message.value, "Întrebarea mea");
    assert.equal(ui.elements.error.textContent, "Nu am recunoscut nicio replică.");
    assert.equal(ui.elements["discard-transcript"].hidden, true);
    assert.equal(ui.requests.some(({ path }) => path === "/api/chat"), false);
  });

  await check("Send se activează pentru text valid și se blochează pe durata trimiterii", async () => {
    const model = deferred();
    const ui = await setup({ chat: () => model.promise });
    ui.elements["voice-toggle"].emit("click");
    assert.equal(ui.elements.send.disabled, true);
    ui.elements.message.value = "   ";
    ui.elements.message.emit("input");
    assert.equal(ui.elements.send.disabled, true);
    ui.elements.message.value = "Salut";
    ui.elements.message.emit("input");
    assert.equal(ui.elements.send.disabled, false);
    ui.elements["chat-form"].emit("submit", { preventDefault() {} });
    assert.equal(ui.app.phase, "thinking");
    assert.equal(ui.elements.send.disabled, true);
    assert.equal(ui.requests.filter((item) => item.path === "/api/chat").length, 1);
    model.resolve(success(ui.requests.at(-1).body));
    await drain();
    assert.equal(ui.app.phase, "idle");
    assert.equal(ui.elements.send.disabled, true);
    ui.elements.message.value = "Următorul mesaj";
    ui.elements.message.emit("input");
    assert.equal(ui.elements.send.disabled, false);
  });

  await check("Prompt nou blocat până la răspunsul modelului", async () => {
    const model = deferred();
    const ui = await setup({ chat: () => model.promise });
    ui.elements["voice-toggle"].emit("click");
    const sending = ui.app.sendMessage("Salut");
    assert.equal(ui.app.phase, "thinking");
    for (const id of ["message", "send", "record", "new-chat", "voice-toggle"]) assert.equal(ui.elements[id].disabled, true, id);
    await ui.app.sendMessage("Al doilea mesaj");
    ui.suggestion.emit("click");
    assert.equal(ui.requests.filter((item) => item.path === "/api/chat").length, 1);
    model.resolve(success(ui.requests.at(-1).body));
    await sending;
    assert.equal(ui.app.phase, "idle");
    assert.equal(ui.elements.message.disabled, false);
  });

  await check("Blocarea acoperă sinteza audio și întreaga redare", async () => {
    const speech = deferred();
    const ui = await setup({ speech: () => speech.promise });
    const sending = ui.app.sendMessage("Salut");
    await drain();
    assert.equal(ui.app.phase, "speaking");
    assert.equal(ui.elements["voice-toggle"].disabled, true);
    ui.elements["voice-toggle"].listeners.click();
    assert.equal(ui.app.voiceEnabled, true);
    await ui.app.sendMessage("În timpul sintezei");
    speech.resolve(speechResponse());
    await drain();
    assert.equal(ui.audios.length, 1);
    assert.equal(ui.app.phase, "speaking");
    await ui.app.sendMessage("În timpul redării");
    assert.equal(ui.requests.filter((item) => item.path === "/api/chat").length, 1);
    ui.audios[0].finish();
    await sending;
    assert.equal(ui.app.phase, "idle");
    assert.equal(ui.elements.message.disabled, false);
  });

  await check("Eroarea vocală păstrează blocarea și permite reîncercarea", async () => {
    let attempts = 0;
    const ui = await setup({ speech: () => ++attempts === 1 ? response({ error: "Voce indisponibilă" }, 502) : speechResponse() });
    await ui.app.sendMessage("Salut");
    assert.equal(ui.app.phase, "speech-error");
    assert.equal(ui.elements.message.disabled, true);
    await ui.app.sendMessage("Prea devreme");
    const listen = ui.document.querySelectorAll(".listen-button")[0];
    assert.equal(listen.disabled, false);
    assert.match(listen.textContent, /Reîncearcă redarea/);
    const retry = listen.emit("click");
    await drain();
    ui.audios[0].finish();
    await retry;
    assert.equal(ui.app.phase, "idle");
    assert.equal(ui.requests.filter((item) => item.path === "/api/chat").length, 1);
  });

  await check("Eroarea playerului nu permite un prompt nou", async () => {
    const ui = await setup();
    const sending = ui.app.sendMessage("Salut");
    await drain();
    ui.audios[0].fail();
    await sending;
    assert.equal(ui.app.phase, "speech-error");
    assert.equal(ui.elements.message.disabled, true);
    assert.match(ui.elements.error.textContent, /Redarea audio/);
  });

  await check("Autoplay blocat oferă recuperare fără blocare permanentă", async () => {
    const ui = await setup();
    ui.state.audioBlocked = true;
    await ui.app.sendMessage("Salut");
    assert.equal(ui.app.phase, "speech-error");
    assert.equal(ui.elements.message.disabled, true);
    ui.elements["voice-toggle"].emit("click");
    assert.equal(ui.app.voiceEnabled, false);
    assert.equal(ui.app.phase, "idle");
    assert.equal(ui.app.pendingSpeech, null);
  });

  await check("Eroarea temporară declanșează o singură reîncercare cu același ID", async () => {
    let attempts = 0;
    const ui = await setup({ chat: (body) => ++attempts === 1 ? response({ error: "Temporar" }, 502) : success(body) });
    ui.elements["voice-toggle"].emit("click");
    const sending = ui.app.sendMessage("Salut");
    await drain();
    assert.equal(ui.app.phase, "retrying");
    assert.equal(ui.elements.message.disabled, true);
    assert.equal(ui.timers[0].delay, 2000);
    await ui.app.sendMessage("Nu încă");
    ui.timers.shift().callback();
    await sending;
    const calls = ui.requests.filter((item) => item.path === "/api/chat");
    assert.equal(calls.length, 2);
    assert.equal(calls[0].body.request_id, calls[1].body.request_id);
    assert.equal(ui.app.messages.length, 2);
    assert.equal(ui.app.phase, "idle");
    assert.equal(ui.elements.error.hidden, true);
  });

  await check("Eșecul persistent este vizibil și reîncercarea manuală nu dublează mesajul", async () => {
    let attempts = 0;
    const ui = await setup({ chat: (body) => ++attempts <= 2 ? response({ error: "Model indisponibil" }, 502) : success(body) });
    ui.elements["voice-toggle"].emit("click");
    const sending = ui.app.sendMessage("Salut");
    await drain();
    ui.timers.shift().callback();
    await sending;
    assert.equal(ui.app.messages[0].status, "failed");
    assert.match(ui.elements.messages.textContent, /Mesaj eșuat/);
    assert.match(ui.elements.messages.textContent, /Model indisponibil/);
    assert.equal(ui.timers.length, 0);
    const retry = ui.document.querySelectorAll(".retry-button")[0];
    assert.equal(retry.disabled, false);
    await retry.emit("click");
    const calls = ui.requests.filter((item) => item.path === "/api/chat");
    assert.equal(calls.length, 3);
    assert.equal(new Set(calls.map((item) => item.body.request_id)).size, 1);
    assert.equal(ui.app.messages.length, 2);
  });

  await check("Erorile de validare nu sunt reîncercate automat", async () => {
    const ui = await setup({ chat: () => response({ error: "Mesaj invalid" }, 400) });
    await ui.app.sendMessage("Salut");
    assert.equal(ui.app.phase, "idle");
    assert.equal(ui.app.messages[0].status, "failed");
    assert.equal(ui.timers.length, 0);
  });

  await check("Mesajul eșuat restaurat după refresh păstrează butonul de reîncercare", async () => {
    const ui = await setup({ messages: [{ id: "saved", request_id: "saved-request", role: "user", text: "Salut", status: "failed", error: "Temporar" }] });
    ui.elements["voice-toggle"].emit("click");
    await ui.document.querySelectorAll(".retry-button")[0].emit("click");
    assert.equal(ui.requests.find((item) => item.path === "/api/chat").body.request_id, "saved-request");
    assert.equal(ui.app.messages.length, 2);
  });

  await check("Redarea începe cu audio în avans și programează următoarele fragmente fără goluri", async () => {
    let controller;
    const body = new ReadableStream({ start(value) { controller = value; } });
    const ui = await setup({
      speech: () => ({ ...response({}), body }),
      decode: () => new ui.AudioBuffer(1, 2000),
    });
    const sending = ui.app.sendMessage("Un răspuns în trei fragmente");
    const first = line({ audio: "AQ==", last: false });
    controller.enqueue(first.subarray(0, 10));
    controller.enqueue(first.subarray(10));
    await drain();
    assert.equal(ui.audios.length, 0);
    controller.enqueue(line({ audio: "Ag==", last: false }));
    await drain();
    assert.deepEqual(ui.decoded, [1, 2]);
    assert.equal(ui.audios.length, 2);
    assert.equal(ui.audios[1].when, ui.audios[0].when + ui.audios[0].duration);
    assert.equal(ui.elements.send.disabled, true);
    ui.contexts[0].currentTime = 2.2;
    ui.audios[0].finish();
    controller.enqueue(line({ audio: "Aw==", last: true }));
    controller.enqueue(line({ done: true }));
    controller.close();
    await drain();
    assert.deepEqual(ui.decoded, [1, 2, 3]);
    assert.equal(ui.audios[2].when, ui.audios[1].when + ui.audios[1].duration);
    ui.audios[1].finish();
    assert.equal(ui.app.phase, "speaking");
    ui.audios[2].finish();
    await sending;
    assert.equal(ui.app.phase, "idle");
  });

  await check("O întârziere între fragmente reface bufferul fără să deblocheze chatul", async () => {
    let controller;
    const body = new ReadableStream({ start(value) { controller = value; } });
    const ui = await setup({ speech: () => ({ ...response({}), body }), decode: () => new ui.AudioBuffer(1, 4000) });
    const sending = ui.app.sendMessage("Salut");
    controller.enqueue(line({ audio: "AQ==", last: false }));
    await drain();
    assert.equal(ui.audios.length, 1);
    ui.contexts[0].currentTime = 5;
    ui.audios[0].finish();
    assert.match(ui.elements.status.textContent, /Se încarcă următorul fragment/);
    assert.equal(ui.elements.message.disabled, true);
    controller.enqueue(line({ audio: "Ag==", last: true }));
    controller.enqueue(line({ done: true }));
    controller.close();
    await drain();
    assert.equal(ui.audios[1].when, 5.05);
    ui.audios[1].finish();
    await sending;
    assert.equal(ui.app.phase, "idle");
  });

  await check("Liniștea excesivă de la îmbinări este redusă, pauzele interne rămân", async () => {
    const ui = await setup();
    const buffer = new ui.AudioBuffer(1, 400);
    buffer.getChannelData(0).fill(0);
    buffer.getChannelData(0).fill(0.5, 100, 150);
    buffer.getChannelData(0).fill(0.5, 200, 300);
    const range = ui.app.player.range(buffer, false, false);
    assert.equal(range.start, 60);
    assert.equal(range.end, 340);
    assert.equal(buffer.getChannelData(0).slice(range.start, range.end).filter((value) => value === 0).length, 130);
  });

  await check("Un fragment audio invalid oprește pregătirea fără redare parțială", async () => {
    const ui = await setup({
      speech: () => speechResponse(["AQ==", "Ag=="]),
      decode: async (marker) => {
        if (marker === 2) throw new Error("Fragment audio invalid");
        return new ui.AudioBuffer();
      },
    });
    await ui.app.sendMessage("Salut");
    assert.equal(ui.audios.length, 0);
    assert.equal(ui.app.phase, "speech-error");
    assert.equal(ui.elements.message.disabled, true);
    assert.match(ui.elements.error.textContent, /Fragment audio invalid/);
  });
  return passed;
}
