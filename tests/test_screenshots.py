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
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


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
