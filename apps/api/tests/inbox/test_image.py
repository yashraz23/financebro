"""Screenshot intake (SPEC §7.1 step 1): type and size checks, location data stripped, hashing."""

import io
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, PngImagePlugin

from pipelines.inbox.image import MAX_BYTES, MAX_PIXELS, ImageRejected, clean_image

SECRET = "40.7128N,74.0060W-device-serial-XYZ"


def _png(size: tuple[int, int] = (40, 30), mode: str = "RGB", text: str | None = None) -> bytes:
    image = Image.new(mode, size, (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30))
    info = PngImagePlugin.PngInfo()
    if text:
        info.add_text("Comment", text)
        info.add_itxt("XML:com.adobe.xmp", f"<x:xmpmeta>{text}</x:xmpmeta>")
    out = io.BytesIO()
    image.save(out, format="PNG", pnginfo=info)
    return out.getvalue()


def _jpeg_with_gps(size: tuple[int, int] = (40, 20), orientation: int | None = None) -> bytes:
    image = Image.new("RGB", size, (10, 120, 200))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x0131] = SECRET  # Software (any text tag will do as a marker)
    if orientation is not None:
        exif[0x0112] = orientation
    gps = exif.get_ifd(0x8825)
    gps[1] = "N"
    gps[2] = (40.0, 42.0, 46.0)
    gps[3] = "W"
    gps[4] = (74.0, 0.0, 21.0)
    out = io.BytesIO()
    image.save(
        out,
        format="JPEG",
        exif=exif,
        icc_profile=b"fake-icc-" + SECRET.encode(),
        xmp=f"<x:xmpmeta>{SECRET}</x:xmpmeta>".encode(),
        comment=f"comment {SECRET}".encode(),
    )
    return out.getvalue()


def test_jpeg_location_and_device_data_are_gone() -> None:
    original = _jpeg_with_gps()
    assert SECRET.encode() in original  # the test image really carries it
    cleaned = clean_image(original)
    assert SECRET.encode() not in cleaned.jpeg
    assert b"Exif" not in cleaned.jpeg
    with Image.open(io.BytesIO(cleaned.jpeg)) as out:
        assert out.format == "JPEG"
        assert len(out.getexif()) == 0
        assert "icc_profile" not in out.info
        assert "xmp" not in out.info
        assert "comment" not in out.info
        # No APP1 (EXIF/XMP), APP2 (ICC) or COM segments at all.
        markers = {m for m, _ in getattr(out, "applist", [])}
        assert not markers & {"APP1", "APP2", "COM"}


def test_png_text_and_xmp_chunks_are_gone() -> None:
    original = _png(text=SECRET)
    assert SECRET.encode() in original
    cleaned = clean_image(original)
    assert SECRET.encode() not in cleaned.jpeg
    assert (cleaned.width, cleaned.height) == (40, 30)


def test_phone_rotation_is_applied_before_the_tag_is_dropped() -> None:
    cleaned = clean_image(_jpeg_with_gps(size=(40, 20), orientation=6))  # rotate 90°
    assert (cleaned.width, cleaned.height) == (20, 40)


def test_transparency_is_laid_over_white() -> None:
    cleaned = clean_image(_png(mode="RGBA"))
    with Image.open(io.BytesIO(cleaned.jpeg)) as out:
        assert out.mode == "RGB"


def test_tall_scrolling_screenshots_keep_their_full_size() -> None:
    cleaned = clean_image(_png(size=(1080, 9000)))
    assert (cleaned.width, cleaned.height) == (1080, 9000)


def test_only_one_image_is_decoded_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    import pipelines.inbox.image as module

    monkeypatch.setattr(module, "BUSY_WAIT_SECONDS", 0.01)
    assert module._DECODING.acquire()  # someone else is decoding
    try:
        with pytest.raises(ImageRejected) as caught:
            clean_image(_png())
        assert caught.value.code == "busy"
    finally:
        module._DECODING.release()
    assert clean_image(_png()).width == 40  # and free again afterwards


def test_over_12_megapixels_is_refused() -> None:
    with pytest.raises(ImageRejected) as caught:
        clean_image(_png(size=(4001, MAX_PIXELS // 4000)))
    assert caught.value.code == "too_many_pixels"


def test_same_pixels_give_the_same_fingerprint_in_any_container() -> None:
    image = Image.new("RGB", (64, 64), (1, 2, 3))
    for x in range(64):
        image.putpixel((x, x), (250, 250, 250))
    png, webp = io.BytesIO(), io.BytesIO()
    image.save(png, format="PNG")
    image.save(webp, format="WEBP", lossless=True)
    assert clean_image(png.getvalue()).sha256 == clean_image(webp.getvalue()).sha256
    assert clean_image(png.getvalue()).sha256 != clean_image(_png()).sha256


def test_over_10_mb_is_refused_before_opening() -> None:
    with pytest.raises(ImageRejected) as caught:
        clean_image(b"\x89PNG\r\n\x1a\n" + b"\0" * MAX_BYTES)
    assert caught.value.code == "too_large"


@pytest.mark.parametrize(
    "data",
    [b"GIF89a....", b"%PDF-1.7 ...", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b""],
)
def test_other_types_are_refused_by_content_not_name(data: bytes) -> None:
    with pytest.raises(ImageRejected) as caught:
        clean_image(data)
    assert caught.value.code == "unsupported_type"


def test_truncated_image_is_refused() -> None:
    with pytest.raises(ImageRejected) as caught:
        clean_image(_png()[:60])
    assert caught.value.code == "not_an_image"


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def test_decompression_bomb_is_refused_from_the_header() -> None:
    # A tiny file that claims to be 20000 x 20000 pixels (400 MP).
    header = struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0)
    bomb = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(b"\0" * 100))
        + _chunk(b"IEND", b"")
    )
    assert len(bomb) < 1000
    with pytest.raises(ImageRejected) as caught:
        clean_image(bomb)
    assert caught.value.code == "too_many_pixels"


def test_rejection_messages_never_echo_the_file() -> None:
    with pytest.raises(ImageRejected) as caught:
        clean_image(b"not an image " + SECRET.encode())
    assert SECRET not in str(caught.value)


# ---- Too blurry to read (SPEC §2 rule 8; DECISIONS D-019) -------------------------------------


def _text_png(size: tuple[int, int] = (1170, 2532), lines: int = 12, blur: float = 0) -> bytes:
    from PIL import ImageDraw, ImageFilter, ImageFont

    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=44)
    for i in range(lines):
        draw.text((60, 200 + i * 90), f"Corner Cafe   -$23.4{i}", fill="black", font=font)
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_sharp_text_is_read_and_heavily_blurred_text_is_refused() -> None:
    from pipelines.inbox.image import BLUR_LIMIT, sharpness

    sharp = clean_image(_text_png())
    assert (sharpness(sharp.jpeg) or 0) > 60
    with pytest.raises(ImageRejected) as refused:
        clean_image(_text_png(blur=12))
    assert refused.value.code == "too_blurry"
    assert "too blurry" in str(refused.value)
    assert BLUR_LIMIT == 13


def test_a_mostly_empty_but_sharp_screen_is_not_called_blurry() -> None:
    cleaned = clean_image(_text_png(lines=1))  # one line of text on a whole phone screen
    assert cleaned.width == 1170


def test_an_image_with_nothing_on_it_is_left_to_the_reader() -> None:
    from pipelines.inbox.image import sharpness

    blank = clean_image(_png(size=(1170, 2532)))
    assert sharpness(blank.jpeg) is None  # no content: the reader says it isn't financial


# ---- D-021: compression, grain and size can't make an unreadable screen look sharp ----------

EVAL_IMAGES = Path(__file__).resolve().parents[4] / "evals" / "screenshots" / "images"


def _eval(name: str) -> Image.Image:
    with Image.open(EVAL_IMAGES / f"{name}.png") as opened:
        return opened.convert("RGB")


def _as(image: Image.Image, fmt: str = "PNG", quality: int = 92) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, quality=quality) if fmt == "JPEG" else image.save(out, format=fmt)
    return out.getvalue()


def _grain(image: Image.Image, sigma: float) -> Image.Image:
    return Image.merge(
        "RGB",
        [
            ImageChops.add(b, Image.effect_noise(image.size, sigma), 1.0, -128)
            for b in image.split()
        ],
    )


@pytest.mark.parametrize("quality", [85, 75, 60, 50])
def test_jpeg_compression_doesn_t_sneak_a_blurry_screen_past(quality: int) -> None:
    with pytest.raises(ImageRejected):
        clean_image(_as(_eval("b02-list-unreadable"), "JPEG", quality))


@pytest.mark.parametrize("sigma", [3, 5, 8])
def test_camera_grain_doesn_t_sneak_a_blurry_screen_past(sigma: int) -> None:
    with pytest.raises(ImageRejected):
        clean_image(_as(_grain(_eval("b02-list-unreadable"), sigma), "JPEG", 85))
    blurred_list = _eval("m01-list").filter(ImageFilter.GaussianBlur(8))
    with pytest.raises(ImageRejected):
        clean_image(_as(_grain(blurred_list, sigma), "JPEG", 80))


def test_a_small_blurry_screenshot_is_judged_at_full_size() -> None:
    small = _eval("m01-list").resize((390, 844)).filter(ImageFilter.GaussianBlur(4))
    with pytest.raises(ImageRejected):
        clean_image(_as(small))
    clean_image(_as(_eval("m01-list").resize((390, 844))))  # sharp at 1x: fine


def test_sharp_screens_pass_even_with_compression_and_grain() -> None:
    for name in ("m01-list", "p05-detail-dark", "b01-detail-soft-blur"):
        clean_image(_as(_eval(name), "JPEG", 60))
        clean_image(_as(_grain(_eval(name), 6), "JPEG", 75))


def test_text_that_differs_only_in_colour_counts_as_sharp() -> None:
    image = Image.new("RGB", (1170, 2532), (0, 160, 0))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=44)
    for i in range(12):  # red on green of about the same brightness
        draw.text((60, 200 + i * 90), f"Corner Cafe   -$23.4{i}", fill=(255, 64, 0), font=font)
    from pipelines.inbox.image import sharpness

    assert (sharpness(clean_image(_as(image)).jpeg) or 0) >= 40
