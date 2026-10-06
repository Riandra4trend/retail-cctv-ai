/** JPEG decoding for live frames (off the main thread where the browser supports it). */

/** A decoded frame that can be drawn on a canvas; `close()` releases its memory. */
export interface DecodedImage {
  readonly source: CanvasImageSource;
  readonly width: number;
  readonly height: number;
  close(): void;
}

/** Blob parts must be backed by a plain ArrayBuffer; WebSocket payloads always are. */
function blobPart(bytes: Uint8Array): BlobPart {
  return bytes.buffer instanceof ArrayBuffer ? new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength) : bytes.slice();
}

export async function decodeJpeg(bytes: Uint8Array): Promise<DecodedImage> {
  const blob = new Blob([blobPart(bytes)], { type: 'image/jpeg' });
  if (typeof createImageBitmap === 'function') {
    const bitmap = await createImageBitmap(blob);
    return { source: bitmap, width: bitmap.width, height: bitmap.height, close: () => bitmap.close() };
  }
  // Fallback for browsers without createImageBitmap: decode through an <img>.
  const url = URL.createObjectURL(blob);
  try {
    const img = new Image();
    img.decoding = 'async';
    img.src = url;
    await img.decode();
    return { source: img, width: img.naturalWidth, height: img.naturalHeight, close: () => undefined };
  } finally {
    URL.revokeObjectURL(url);
  }
}
