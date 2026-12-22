"""Screenshot intake: check, clean and fingerprint an uploaded image (SPEC §7.1 step 1).

- Only PNG, JPEG and WebP, at most 10 MB and 16 megapixels (checked from the header, before
  decoding, so a decompression bomb is refused without being expanded). The browser already
  scales screenshots to 12 MP; tall scrolling screenshots keep their full width.
- The pixels are copied into a fresh image and saved as JPEG, so nothing from the original file
  survives: no EXIF (location, device), no XMP, no ICC profile, no PNG text chunks.
- The fingerprint is a SHA-256 of the cleaned pixels, so the same screenshot sent twice is
  recognised ("already added") whatever container it arrived in.
"""

import hashlib
import io
import warnings
from dataclasses import dataclass
from typing import Literal

from PIL import Image, ImageOps

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 16_000_000  # decoded RGB ~48 MB: safe on a 512 MB server
JPEG_QUALITY = 92

Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's own guard as a backstop to the header check

RejectCode = Literal["too_large", "unsupported_type", "too_many_pixels", "not_an_image"]

MESSAGES: dict[RejectCode, str] = {
    "too_large": "That image is over 10 MB. Try a screenshot instead of a photo.",
    "unsupported_type": "That file isn't a PNG, JPEG or WebP image.",
    "too_many_pixels": "That image is too big to read. Try a screenshot instead.",
    "not_an_image": "That file couldn't be opened as an image.",
}


class ImageRejected(ValueError):
    def __init__(self, code: RejectCode) -> None:
        super().__init__(MESSAGES[code])
        self.code: RejectCode = code


@dataclass(frozen=True)
class CleanImage:
    jpeg: bytes
    width: int
    height: int
    sha256: str  # hex


def sniff(data: bytes) -> Literal["PNG", "JPEG", "WEBP"] | None:
    """The real type from the first bytes; the file name and Content-Type are not trusted."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def clean_image(data: bytes) -> CleanImage:
    if len(data) > MAX_BYTES:
        raise ImageRejected("too_large")
    kind = sniff(data)
    if kind is None:
        raise ImageRejected("unsupported_type")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=[kind]) as probe:
                width, height = probe.size
                if width < 1 or height < 1 or width * height > MAX_PIXELS:
                    raise ImageRejected("too_many_pixels")
                probe.verify()  # structure check without decoding everything
            with Image.open(io.BytesIO(data), formats=[kind]) as opened:
                opened.seek(0)  # animated PNG/WebP: the first frame only
                upright = ImageOps.exif_transpose(opened)  # a phone photo's rotation, then gone
                rgb = _flatten(upright)
    except ImageRejected:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImageRejected("too_many_pixels") from None  # Pillow's own guard, also pre-decode
    except (OSError, SyntaxError, ValueError, EOFError, Warning):
        raise ImageRejected("not_an_image") from None

    fresh = Image.new("RGB", rgb.size, "white")
    fresh.paste(rgb)  # a new image carries no metadata from the original
    digest = hashlib.sha256(f"{fresh.width}x{fresh.height}:".encode() + fresh.tobytes())
    out = io.BytesIO()
    # comment=b"": Pillow copies a source JPEG's COM marker unless told not to.
    fresh.save(out, format="JPEG", quality=JPEG_QUALITY, subsampling=0, comment=b"")
    return CleanImage(out.getvalue(), fresh.width, fresh.height, digest.hexdigest())


def _flatten(image: Image.Image) -> Image.Image:
    """RGB, with any transparency laid over white (screenshots of dark UIs stay dark)."""
    has_alpha = image.mode in ("RGBA", "LA", "PA") or (
        image.mode == "P" and "transparency" in image.info
    )
    if not has_alpha:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    base = Image.new("RGB", rgba.size, "white")
    base.paste(rgba, mask=rgba.getchannel("A"))
    return base
