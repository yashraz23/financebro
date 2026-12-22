// Screenshots are prepared in the browser before they leave the phone (SPEC §7.1 step 1):
// - redrawn onto a canvas and saved as JPEG, so location data and every other bit of metadata
//   stays on the device (the server strips it again anyway);
// - scaled to at most 12 megapixels, keeping tall scrolling screenshots at full width;
// - kept under 3.5 MB so the request fits the hosting limit (Vercel: 4.5 MB per request).

export const MAX_SOURCE_BYTES = 10 * 1024 * 1024;
export const MAX_PIXELS = 12_000_000;
export const MAX_UPLOAD_BYTES = 3_500_000;
const QUALITIES = [0.92, 0.85, 0.75, 0.6];

export class PrepError extends Error {}

/** The size to draw at: unchanged when small enough, otherwise scaled to fit MAX_PIXELS. */
export function targetSize(width: number, height: number, maxPixels = MAX_PIXELS) {
  const scale = Math.min(1, Math.sqrt(maxPixels / (width * height)));
  return { width: Math.max(1, Math.floor(width * scale)), height: Math.max(1, Math.floor(height * scale)) };
}

export function checkSource(file: Blob): void {
  if (file.size > MAX_SOURCE_BYTES) {
    throw new PrepError("That image is over 10 MB. Try a screenshot instead of a photo.");
  }
  if (file.type && !file.type.startsWith("image/")) {
    throw new PrepError("That file isn't an image. Upload a screenshot or a photo of a receipt.");
  }
}

function toBlob(canvas: HTMLCanvasElement, quality: number): Promise<Blob | null> {
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
}

export async function prepareImage(file: Blob): Promise<Blob> {
  checkSource(file);
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    throw new PrepError("That image couldn't be opened. Try a PNG or JPEG screenshot.");
  }
  let { width, height } = targetSize(bitmap.width, bitmap.height);
  try {
    for (let attempt = 0; attempt < 3; attempt++) {
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new PrepError("This browser can't prepare images. Try another browser.");
      ctx.fillStyle = "#ffffff"; // transparent parts become white, as on the server
      ctx.fillRect(0, 0, width, height);
      ctx.drawImage(bitmap, 0, 0, width, height);
      for (const quality of QUALITIES) {
        const blob = await toBlob(canvas, quality);
        if (blob && blob.size <= MAX_UPLOAD_BYTES) return blob;
      }
      width = Math.floor(width * 0.7);
      height = Math.floor(height * 0.7);
    }
  } finally {
    bitmap.close();
  }
  throw new PrepError("That image is too detailed to send. Try a smaller screenshot.");
}
