// Toate fragmentele sunt decodate înainte de pornire și redate într-un singur buffer.
// Rețeaua și sinteza nu mai pot introduce goluri între fragmente după pornire.
export class BufferedSpeechPlayer {
  constructor() {
    this.context = null;
    this.source = null;
    this.finished = null;
  }

  prime() {
    const Context = globalThis.AudioContext || globalThis.webkitAudioContext;
    if (!Context) return;
    try {
      if (!this.context || this.context.state === "closed") {
        this.context = new Context();
        this.context.onstatechange = () => {
          if (this.source && this.context.state !== "running") {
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

  async play(segments, onPlaying = () => {}) {
    this.prime();
    if (!this.context) throw new Error("Browserul nu permite redarea audio. Folosește un browser actualizat.");
    if (this.context.state !== "running") {
      throw Object.assign(new Error("Redarea audio necesită un click."), { name: "NotAllowedError" });
    }
    if (!Array.isArray(segments) || !segments.length) throw new Error("Răspunsul vocal este gol.");

    const buffers = await Promise.all(segments.map(async (encoded) => {
      const binary = atob(encoded);
      const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
      return this.context.decodeAudioData(bytes.buffer);
    }));
    const ranges = buffers.map((buffer, index) => this.range(buffer, index, buffers.length));
    const frames = ranges.reduce((sum, range) => sum + range.end - range.start, 0);
    if (!frames) throw new Error("Răspunsul vocal nu conține audio utilizabil.");
    const channels = Math.max(...buffers.map((buffer) => buffer.numberOfChannels));
    const combined = this.context.createBuffer(channels, frames, this.context.sampleRate);
    let offset = 0;
    buffers.forEach((buffer, index) => {
      const { start, end } = ranges[index];
      for (let channel = 0; channel < channels; channel += 1) {
        const samples = buffer.getChannelData(Math.min(channel, buffer.numberOfChannels - 1));
        combined.getChannelData(channel).set(samples.subarray(start, end), offset);
      }
      offset += end - start;
    });

    return new Promise((resolve, reject) => {
      const source = this.context.createBufferSource();
      this.source = source;
      this.finished = { resolve, reject };
      source.buffer = combined;
      source.connect(this.context.destination);
      source.onended = () => {
        source.disconnect();
        this.source = null;
        this.finished = null;
        resolve();
      };
      try {
        source.start();
        onPlaying();
      } catch (error) {
        source.disconnect();
        this.source = null;
        this.finished = null;
        reject(error);
      }
    });
  }

  range(buffer, index, count) {
    if (!buffer.length) return { start: 0, end: 0 };
    // Eliminăm doar liniștea excesivă de la îmbinări, păstrând până la 40 ms
    // din fiecare margine. Pauzele interne ale propozițiilor rămân intacte.
    const padding = Math.round(buffer.sampleRate * 0.04);
    const limit = Math.min(buffer.length, Math.round(buffer.sampleRate * 0.5));
    const data = Array.from({ length: buffer.numberOfChannels }, (_, channel) => buffer.getChannelData(channel));
    const audible = (frame) => data.some((samples) => Math.abs(samples[frame]) > 0.0005);
    let start = 0, end = buffer.length;
    if (index > 0) {
      while (start < limit && !audible(start)) start += 1;
      start = Math.max(0, start - padding);
    }
    if (index < count - 1) {
      while (end > Math.max(start, buffer.length - limit) && !audible(end - 1)) end -= 1;
      end = Math.min(buffer.length, end + padding);
    }
    return { start, end };
  }

  stop(error = new Error("Redarea a fost oprită.")) {
    if (!this.source) return;
    this.source.onended = null;
    this.source.stop();
    this.source.disconnect();
    this.source = null;
    this.finished?.reject(error);
    this.finished = null;
  }

  close() {
    this.stop();
    if (this.context && this.context.state !== "closed") this.context.close().catch(() => {});
  }
}
