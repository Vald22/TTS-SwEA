const START_BUFFER_SECONDS = 3;
const SCHEDULE_AHEAD_SECONDS = 0.05;

async function* readSpeechStream(stream) {
  if (!stream) throw new Error("Fluxul audio nu este disponibil.");
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  let complete = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) throw new Error("Fluxul audio s-a întrerupt. Reîncearcă redarea.");
      pending += decoder.decode(value, { stream: true });
      let end;
      while ((end = pending.indexOf("\n")) !== -1) {
        const part = JSON.parse(pending.slice(0, end));
        pending = pending.slice(end + 1);
        if (part.error) throw new Error(part.error);
        if (part.done) {
          complete = true;
          return;
        }
        yield part;
      }
    }
  } finally {
    if (!complete) reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export class BufferedSpeechPlayer {
  constructor() {
    this.context = null;
    this.playback = null;
  }

  prime() {
    const Context = globalThis.AudioContext || globalThis.webkitAudioContext;
    if (!Context) return;
    try {
      if (!this.context || this.context.state === "closed") {
        this.context = new Context();
        this.context.onstatechange = () => {
          if (this.playback && this.context.state !== "running") {
            this.stop(new Error("Redarea audio a fost întreruptă. Reîncearcă redarea."));
          }
        };
      }
      // Apelat din gestul utilizatorului, înaintea cererilor către Gemini/gTTS.
      if (this.context.state === "suspended") this.context.resume().catch(() => {});
    } catch {
      this.context = null;
    }
  }

  async play(stream, { onPlaying = () => {}, onBuffering = () => {} } = {}) {
    this.prime();
    if (!this.context) throw new Error("Browserul nu permite redarea audio. Folosește un browser actualizat.");
    if (this.context.state !== "running") {
      throw Object.assign(new Error("Redarea audio necesită un click."), { name: "NotAllowedError" });
    }
    return new Promise((resolve, reject) => {
      const playback = { sources: new Set(), complete: false, resolve, reject };
      this.playback = playback;
      this.schedule(stream, playback, onPlaying, onBuffering).catch((error) => {
        if (this.playback === playback) this.stop(error);
      });
    });
  }

  async schedule(stream, playback, onPlaying, onBuffering) {
    const context = this.context;
    let queued = [];
    let buffered = 0;
    let nextStart = 0;
    let index = 0;
    let gotLast = false;

    const flush = (final) => {
      if (!queued.length) return;
      const needsBuffer = nextStart <= context.currentTime;
      if (needsBuffer && !final && buffered < START_BUFFER_SECONDS) return;
      if (needsBuffer) nextStart = context.currentTime + SCHEDULE_AHEAD_SECONDS;
      for (const { buffer, start, duration } of queued) {
        const source = context.createBufferSource();
        source.buffer = buffer;
        source.connect(context.destination);
        source.onended = () => {
          source.disconnect();
          playback.sources.delete(source);
          if (this.playback !== playback || playback.sources.size) return;
          if (playback.complete) this.finish(playback);
          else if (!gotLast) onBuffering();
        };
        try {
          source.start(nextStart, start / buffer.sampleRate, duration);
        } catch (error) {
          source.disconnect();
          throw error;
        }
        playback.sources.add(source);
        nextStart += duration;
      }
      queued = [];
      buffered = 0;
      if (needsBuffer) onPlaying();
    };

    for await (const part of readSpeechStream(stream)) {
      if (this.playback !== playback) return;
      if (gotLast || typeof part.audio !== "string" || typeof part.last !== "boolean") {
        throw new Error("Aplicația a primit un fragment audio invalid.");
      }
      const bytes = Uint8Array.from(atob(part.audio), (character) => character.charCodeAt(0));
      const buffer = await context.decodeAudioData(bytes.buffer);
      if (this.playback !== playback) return;
      const { start, end } = this.range(buffer, index === 0, part.last);
      const duration = (end - start) / buffer.sampleRate;
      if (!duration) throw new Error("Un fragment vocal nu conține audio utilizabil.");
      queued.push({ buffer, start, duration });
      buffered += duration;
      index += 1;
      gotLast = part.last;
      flush(gotLast);
    }
    if (this.playback !== playback) return;
    if (!gotLast) throw new Error("Răspunsul vocal este incomplet. Reîncearcă redarea.");
    playback.complete = true;
    if (!playback.sources.size) this.finish(playback);
  }

  finish(playback) {
    this.playback = null;
    playback.resolve();
  }

  range(buffer, first, last) {
    if (!buffer.length) return { start: 0, end: 0 };
    // Eliminăm doar liniștea excesivă de la îmbinări, păstrând până la 40 ms
    // din fiecare margine. Pauzele interne ale propozițiilor rămân intacte.
    const padding = Math.round(buffer.sampleRate * 0.04);
    const limit = Math.min(buffer.length, Math.round(buffer.sampleRate * 0.5));
    const data = Array.from({ length: buffer.numberOfChannels }, (_, channel) => buffer.getChannelData(channel));
    const audible = (frame) => data.some((samples) => Math.abs(samples[frame]) > 0.0005);
    let start = 0, end = buffer.length;
    if (!first) {
      while (start < limit && !audible(start)) start += 1;
      start = Math.max(0, start - padding);
    }
    if (!last) {
      while (end > Math.max(start, buffer.length - limit) && !audible(end - 1)) end -= 1;
      end = Math.min(buffer.length, end + padding);
    }
    return { start, end };
  }

  stop(error = new Error("Redarea a fost oprită.")) {
    const playback = this.playback;
    if (!playback) return;
    this.playback = null;
    for (const source of playback.sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    playback.reject(error);
  }

  close() {
    this.stop();
    if (this.context && this.context.state !== "closed") this.context.close().catch(() => {});
  }
}
