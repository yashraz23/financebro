"""Screenshot intake: check, clean and fingerprint an uploaded image (SPEC §7.1 step 1).

- Only PNG, JPEG and WebP, at most 10 MB and 12 megapixels (checked from the header, before
  decoding, so a decompression bomb is refused without being expanded). The browser scales
  screenshots to 12 MP before sending; tall scrolling screenshots keep their full width.
- Only one image is decoded at a time in this process (a 12 MP image needs well over 100 MB
  while it is converted, and the free server has 512 MB); others wait briefly, then get "busy".
- The decoded pixels are saved as a new JPEG with every piece of metadata dropped: no EXIF
  (location, device), XMP, ICC profile, comment or PNG text survives.
- The fingerprint is a SHA-256 of that cleaned JPEG. The encoder is deterministic, so the same
  pixels give the same fingerprint whatever container they arrived in ("already added").
- An image too blurry to read is refused before any model sees it (SPEC §2 rule 8: say "I don't
  know" over guessing). On blurred text the reader confidently makes up amounts and names, so the
  user types those instead. Measured on the cleaned JPEG; the limit was set from real reads of the
  evaluation screens (DECISIONS D-019).
"""

import hashlib
import io
import threading
import warnings
from dataclasses import dataclass
from typing import Literal

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 12_000_000
JPEG_QUALITY = 92
BUSY_WAIT_SECONDS = 20.0
_DECODING = threading.BoundedSemaphore(1)

Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's own guard as a backstop to the header check

RejectCode = Literal[
    "too_large", "unsupported_type", "too_many_pixels", "not_an_image", "busy", "too_blurry"
]

# Sharpness (see sharpness()), calibrated on 144 real reads of blurred, compressed and grainy
# screens (D-021): every misread scored 13 or less; nothing clearly readable does.
BLUR_LIMIT = 13
SHARPNESS_WIDTH = 900
_EDGE_FLOOR = 10  # weaker edges are smoothed-out noise or empty background, not content
_SMOOTH = 1.5  # Gaussian radius before finding edges: removes JPEG blocks and grain
_FLAT = 2  # colour standard deviation below this: a blank image, not a blurry one

MESSAGES: dict[RejectCode, str] = {
    "too_large": "That image is over 10 MB. Try a screenshot instead of a photo.",
    "unsupported_type": "That file isn't a PNG, JPEG or WebP image.",
    "too_many_pixels": "That image is too big to read. Try a screenshot instead.",
    "not_an_image": "That file couldn't be opened as an image.",
    "busy": "Lots of screenshots are being read right now. Try again in a moment.",
    "too_blurry": (
        "That screenshot is too blurry to read safely. Try a sharper one, or add it by hand."
    ),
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
    if not _DECODING.acquire(timeout=BUSY_WAIT_SECONDS):
        raise ImageRejected("busy")
    try:
        return _clean(data)
    finally:
        _DECODING.release()


def _clean(data: bytes) -> CleanImage:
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

    rgb.info = {}  # nothing from the original file's metadata can be written back out
    out = io.BytesIO()
    # comment=b"": Pillow copies a source JPEG's COM marker unless told not to.
    rgb.save(out, format="JPEG", quality=JPEG_QUALITY, subsampling=0, comment=b"")
    jpeg = out.getvalue()
    score = sharpness(jpeg)
    if score is not None and score < BLUR_LIMIT:
        raise ImageRejected("too_blurry")
    return CleanImage(jpeg, rgb.width, rgb.height, hashlib.sha256(jpeg).hexdigest())


def sharpness(jpeg: bytes) -> int | None:
    """How crisp the image's content is (D-019, D-021): the 95th percentile of edge strength
    (0-255) among pixels with any edge, measured at exactly SHARPNESS_WIDTH (smaller images are
    scaled up too, so a blur is judged against the text it hides), after a light smoothing that
    takes out JPEG blocks and camera grain (they used to look like sharp edges), on whichever
    colour channel has the strongest edge (red text on green is readable). Sharp text scores
    40-255; text blurred past reading 0-12. 0 when there is content but no edge at all; None
    when the image is flat (nothing to read)."""
    with Image.open(io.BytesIO(jpeg)) as opened:
        rgb = opened.convert("RGB")
    if rgb.width != SHARPNESS_WIDTH:
        height = max(1, round(rgb.height * SHARPNESS_WIDTH / rgb.width))
        rgb = rgb.resize((SHARPNESS_WIDTH, height), Image.Resampling.LANCZOS)
    if max(ImageStat.Stat(rgb).stddev) < _FLAT:
        return None
    edges: Image.Image | None = None
    for band in rgb.split():
        found = band.filter(ImageFilter.GaussianBlur(_SMOOTH)).filter(ImageFilter.FIND_EDGES)
        edges = found if edges is None else ImageChops.lighter(edges, found)
    assert edges is not None
    if edges.width > 6 and edges.height > 6:
        edges = edges.crop((3, 3, edges.width - 3, edges.height - 3))  # the filter marks the border
    counts = edges.histogram()[_EDGE_FLOOR:]
    total = sum(counts)
    if total == 0:
        return 0
    running = 0
    for offset, count in enumerate(counts):
        running += count
        if running * 20 >= total * 19:
            return offset + _EDGE_FLOOR
    return 255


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
