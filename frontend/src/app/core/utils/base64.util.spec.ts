import {
  base64ToUint8Array,
  blobToBase64,
  concatUint8Arrays,
  uint8ArrayToBase64,
} from './base64.util';

describe('base64.util', () => {
  it('round-trips arbitrary byte buffers through base64', () => {
    const input = new Uint8Array([0, 1, 2, 127, 128, 254, 255]);
    const encoded = uint8ArrayToBase64(input);
    expect(Array.from(base64ToUint8Array(encoded))).toEqual(Array.from(input));
  });

  it('encodes a Blob to base64', async () => {
    const blob = new Blob([new Uint8Array([65, 66, 67])], { type: 'application/octet-stream' });
    expect(await blobToBase64(blob)).toBe(btoa('ABC'));
  });

  it('concatenates multiple Uint8Array chunks in order', () => {
    const merged = concatUint8Arrays([
      new Uint8Array([1, 2]),
      new Uint8Array([3]),
      new Uint8Array([4, 5]),
    ]);
    expect(Array.from(merged)).toEqual([1, 2, 3, 4, 5]);
  });
});
