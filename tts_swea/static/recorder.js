export class Recorder {
  constructor() {
    this.chunks = [];
  }

  async start() {
    try {
      this.context = new AudioContext();
      await this.context.resume();
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      await this.context.audioWorklet.addModule("/static/recorder-worklet.js");
      this.node = new AudioWorkletNode(this.context, "pcm-recorder", {
        channelCount: 1, channelCountMode: "explicit",
      });
      this.node.port.onmessage = ({ data }) => {
        if (data.type === "samples") this.chunks.push(data.samples);
        if (data.type === "stopped") this.onStopped?.();
      };
      this.source = this.context.createMediaStreamSource(this.stream);
      this.source.connect(this.node);
      this.node.connect(this.context.destination);
    } catch (error) {
      await this.cancel();
      throw error;
    }
  }

  async stop() {
    const rate = this.context.sampleRate;
    try {
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("Captarea audio nu a putut fi oprită.")), 2000);
        this.onStopped = () => { clearTimeout(timer); resolve(); };
        this.node.port.postMessage("stop");
      });
    } finally {
      await this.cancel();
    }
    const count = this.chunks.reduce((sum, chunk) => sum + chunk.length, 0);
    if (!count) throw new Error("Nu am captat audio. Încearcă o replică mai lungă.");
    const wav = new ArrayBuffer(44 + count * 2);
    const view = new DataView(wav);
    const label = (offset, text) => [...text].forEach((letter, i) => view.setUint8(offset + i, letter.charCodeAt(0)));
    label(0, "RIFF"); view.setUint32(4, 36 + count * 2, true);
    label(8, "WAVE"); label(12, "fmt "); view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    label(36, "data"); view.setUint32(40, count * 2, true);
    let offset = 44;
    for (const chunk of this.chunks) {
      for (const sample of chunk) {
        const value = Math.max(-1, Math.min(1, sample));
        view.setInt16(offset, value < 0 ? value * 32768 : value * 32767, true);
        offset += 2;
      }
    }
    this.chunks = [];
    return new Blob([wav], { type: "audio/wav" });
  }

  async cancel() {
    this.stream?.getTracks().forEach((track) => track.stop());
    this.source?.disconnect();
    this.node?.disconnect();
    if (this.context && this.context.state !== "closed") await this.context.close();
  }
}
