import itertools
import os
from datetime import datetime

import pytest
from PIL import Image, ImageDraw, ImageFont

from ingestion import screenshots
from ingestion.screenshots import dominant_colours, process_screenshots


def make_image(path, colour=(128, 0, 200)):
    Image.new("RGB", (200, 100), colour).save(path)
    return path


def fake_ocr(image):
    return "local text"


def fake_vision(png):
    return {
        "title": "Linear",
        "text": "Issue tracking",
        "summary": "A project tool.",
        "topics": ["project management"],
        "objects": [],
        "app_or_website": "Linear",
        "visual_traits": ["dark mode"],
        "visible_dates": ["12 Dec"],
    }


def never_called(png):
    raise AssertionError("image sent to the cloud without consent")


@pytest.fixture(autouse=True)
def no_real_key(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GEMINI_API_KEY"):
            monkeypatch.delenv(name)


def test_without_consent_nothing_goes_to_vision(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(screenshots, "gemini_analyzer", lambda key: never_called)
    result = process_screenshots([make_image(tmp_path / "a.png")], vision=never_called, ocr=fake_ocr)
    item = result.items[0]
    assert (item.title, item.content, item.description) == ("a", "local text", "")
    assert item.source_type == "screenshot"
    assert item.visual_attributes == ["purple"]
    assert not result.warnings


def test_consent_uses_vision(tmp_path):
    result = process_screenshots(
        [make_image(tmp_path / "a.png")], consent=True, vision=fake_vision, ocr=fake_ocr
    )
    item = result.items[0]
    assert item.title == "Linear"
    assert item.content == "Issue tracking"
    assert item.description == "A project tool. Visible dates: 12 Dec"
    assert item.tags == ["project management", "Linear"]
    assert item.visual_attributes == ["purple", "dark mode"]


def test_consent_without_key_stays_local(tmp_path):
    result = process_screenshots([make_image(tmp_path / "a.png")], consent=True, ocr=fake_ocr)
    assert result.items[0].content == "local text"


@pytest.mark.parametrize("reply", [None, [], {}, {"title": "only a title"}])
def test_bad_vision_reply_falls_back(tmp_path, reply):
    path = make_image(tmp_path / "a.png")
    result = process_screenshots([path], consent=True, vision=lambda png: reply, ocr=fake_ocr)
    assert result.items[0].content == "local text"
    assert "vision failed" in result.warnings[str(path)]


def test_ocr_failure_still_indexes(tmp_path):
    def broken(image):
        raise RuntimeError("no engine")

    path = make_image(tmp_path / "a.png")
    result = process_screenshots([path], ocr=broken)
    assert result.items[0].content == ""
    assert result.items[0].visual_attributes == ["purple"]
    assert "OCR failed" in result.warnings[str(path)]


def test_duplicates_and_bad_files(tmp_path):
    first = make_image(tmp_path / "a.png")
    copy = tmp_path / "b.png"
    copy.write_bytes(first.read_bytes())
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    other = tmp_path / "notes.txt"
    other.write_text("hi")
    missing = tmp_path / "missing.png"

    result = process_screenshots([first, copy, broken, other, missing], ocr=fake_ocr)
    assert len(result.items) == 1
    assert result.duplicates == [str(copy)]
    assert set(result.errors) == {str(broken), str(other), str(missing)}

    again = process_screenshots([first], known_ids=[result.items[0].id], ocr=fake_ocr)
    assert not again.items and again.duplicates == [str(first)]


@pytest.mark.parametrize(
    "rgb,name",
    [((0, 0, 0), "black"), ((255, 255, 255), "white"), ((220, 20, 20), "red"), ((20, 60, 220), "blue")],
)
def test_colour_names(rgb, name):
    assert dominant_colours(Image.new("RGB", (10, 10), rgb)) == [name]


def test_real_local_ocr(tmp_path):
    image = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(image).text(
        (30, 60), "Internship requires Python", fill="black", font=ImageFont.load_default(56)
    )
    path = tmp_path / "job.png"
    image.save(path)
    result = process_screenshots([path])
    assert not result.warnings
    content = result.items[0].content.lower()
    assert "internship" in content and "python" in content


@pytest.mark.parametrize("consent", [False, None, "false", "yes", 1])
def test_only_true_counts_as_consent(tmp_path, consent):
    result = process_screenshots(
        [make_image(tmp_path / "a.png")], consent=consent, vision=never_called, ocr=fake_ocr
    )
    assert result.items[0].content == "local text"
    assert not result.warnings


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Screenshot 2026-12-18 103000", "2026-12-18T10:30:00"),
        ("Screenshot_20261218-223015_Chrome", "2026-12-18T22:30:15"),
        ("Screenshot 2026-12-18 at 10.30.00\u202fPM", "2026-12-18T22:30:00"),
        ("Screenshot (2026-12-18)", "2026-12-18T00:00:00"),
    ],
)
def test_timestamp_from_file_name(tmp_path, name, expected):
    path = make_image(tmp_path / f"{name}.png")
    assert process_screenshots([path], ocr=fake_ocr).items[0].timestamp == expected


@pytest.mark.parametrize("name", ["photo", "order 123202612180000", "scan 2026-13-40"])
def test_timestamp_falls_back_to_modified_time(tmp_path, name):
    path = make_image(tmp_path / f"{name}.png")
    when = datetime(2025, 3, 4, 5, 6, 7)
    os.utime(path, (when.timestamp(), when.timestamp()))
    assert process_screenshots([path], ocr=fake_ocr).items[0].timestamp == when.isoformat()


def test_exif_capture_time_beats_file_name(tmp_path):
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = "2024:05:06 07:08:09"
    path = tmp_path / "IMG_20260101_000000.jpg"
    Image.new("RGB", (20, 20)).save(path, exif=exif)
    assert process_screenshots([path], ocr=fake_ocr).items[0].timestamp == "2024-05-06T07:08:09"


def test_local_ocr_reads_tall_screenshot_once_per_line(tmp_path):
    image = Image.new("RGB", (1080, 5400), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(32)
    # Includes lines sitting on and beside the slice boundaries at 1800 and 3600.
    positions = [100, 900, 1720, 1782, 1850, 2700, 3582, 4500, 5300]
    for number, y in enumerate(positions, start=11):
        draw.text((40, y), f"Meeting agenda entry {number}", fill="black", font=font)
    path = tmp_path / "tall.png"
    image.save(path)
    lines = process_screenshots([path]).items[0].content.splitlines()
    assert [line.split()[-1] for line in lines] == [str(n) for n in range(11, 20)]
    assert all("Meeting" in line for line in lines)


class ApiError(Exception):
    def __init__(self, code, message=""):
        super().__init__(message)
        self.code = code


def fake_gemini(monkeypatch, failures=()):
    """Replace the real client; returns the list of keys tried, in order."""
    tried = []
    failures = dict(failures)

    def build(key):
        def analyze(png):
            tried.append(key)
            if key in failures:
                raise failures[key]
            return fake_vision(png)

        return analyze

    monkeypatch.setattr(screenshots, "gemini_analyzer", build)
    monkeypatch.setattr(screenshots, "_turn", itertools.count())
    return tried


def two_images(tmp_path):
    return [make_image(tmp_path / "a.png"), make_image(tmp_path / "b.png", (0, 0, 0))]


def test_key_slots_in_number_order_without_blanks(monkeypatch):
    for name, value in [("_10", "ten"), ("_2", " two "), ("_1", ""), ("_3", "two"), ("", "plain")]:
        monkeypatch.setenv(f"GEMINI_API_KEY{name}", value)
    assert screenshots.gemini_api_keys() == ["plain", "two", "ten"]


def test_keys_are_used_in_turn_across_batches(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY_1", "one")
    monkeypatch.setenv("GEMINI_API_KEY_2", "two")
    tried = fake_gemini(monkeypatch)
    process_screenshots(two_images(tmp_path), consent=True, ocr=fake_ocr)
    process_screenshots(two_images(tmp_path)[:1], consent=True, ocr=fake_ocr)
    assert tried == ["one", "two", "one"]


@pytest.mark.parametrize(
    "error", [ApiError(429), ApiError(403), ApiError(503), ApiError(400, "API key not valid")]
)
def test_next_key_is_tried_when_one_is_refused(tmp_path, monkeypatch, error):
    monkeypatch.setenv("GEMINI_API_KEY_1", "one")
    monkeypatch.setenv("GEMINI_API_KEY_2", "two")
    tried = fake_gemini(monkeypatch, {"one": error})
    result = process_screenshots(two_images(tmp_path)[:1], consent=True, ocr=fake_ocr)
    assert tried == ["one", "two"]
    assert result.items[0].title == "Linear" and not result.warnings


@pytest.mark.parametrize(
    "failures, expected",
    [
        ({"one": ApiError(429), "two": ApiError(429)}, ["one", "two"]),
        ({"one": ApiError(400, "bad image")}, ["one"]),
        ({"one": ConnectionError("down")}, ["one"]),
    ],
)
def test_falls_back_to_ocr_when_no_key_can_help(tmp_path, monkeypatch, failures, expected):
    monkeypatch.setenv("GEMINI_API_KEY_1", "one")
    monkeypatch.setenv("GEMINI_API_KEY_2", "two")
    tried = fake_gemini(monkeypatch, failures)
    result = process_screenshots(two_images(tmp_path)[:1], consent=True, ocr=fake_ocr)
    assert tried == expected
    assert result.items[0].content == "local text" and result.warnings
