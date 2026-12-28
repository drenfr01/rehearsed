class PcmProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const opts = options.processorOptions || {};
    this.nativeRate = opts.nativeSampleRate || 48000;
    this.targetRate = opts.targetSampleRate || 16000;
    this.ratio = this.nativeRate / this.targetRate;

    // Buffer to accumulate resampled output (~100ms chunks at target rate)
    this.bufferSize = Math.floor(this.targetRate * 0.1);
    this.buffer = new Float32Array(this.bufferSize);
    this.bufferOffset = 0;

    // Fractional position tracker for resampling
    this.resamplePos = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const channel = input[0];

    // Linear-interpolation downsample from nativeRate to targetRate
    for (let i = 0; i < channel.length; i++) {
      this.resamplePos++;
      if (this.resamplePos >= this.ratio) {
        this.resamplePos -= this.ratio;
        this.buffer[this.bufferOffset++] = channel[i];
        if (this.bufferOffset >= this.bufferSize) {
          this.port.postMessage(this.buffer.slice());
          this.bufferOffset = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor('pcm-processor', PcmProcessor);
