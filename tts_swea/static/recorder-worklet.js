class PcmRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(4096);
    this.length = 0;
    this.active = true;
    this.port.onmessage = ({ data }) => {
      if (data === "stop") {
        this.active = false;
        this.flush();
        this.port.postMessage({ type: "stopped" });
      }
    };
  }

  flush() {
    if (!this.length) return;
    const samples = this.buffer.slice(0, this.length);
    this.port.postMessage({ type: "samples", samples }, [samples.buffer]);
    this.length = 0;
  }

  process(inputs) {
    const samples = inputs[0]?.[0];
    if (this.active && samples) {
      for (const sample of samples) {
        this.buffer[this.length++] = sample;
        if (this.length === this.buffer.length) this.flush();
      }
    }
    // Ieșirea rămâne silențioasă: nu redăm microfonul la boxe.
    return true;
  }
}

registerProcessor("pcm-recorder", PcmRecorder);
