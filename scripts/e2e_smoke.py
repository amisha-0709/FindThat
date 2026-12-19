"""End-to-end smoke run with the real local models.

Builds a folder like a person's (a PDF, a Word file, a note, a screenshot with
text, any photos you pass, a Chrome export), lets the watcher index it with
real OCR, CLIP image understanding and Model2Vec, then runs the searches a
person would type and prints what came first and how long each took.

    python scripts/e2e_smoke.py --photo coffee.jpg:coffee --audio question.wav

--photo PATH:WORD  a photo with no text and the word you would search it by
--audio PATH       a speech clip; local Whisper turns it into a search

Gemini answers run only with --answers and a GEMINI_API_KEY (consent given
on the command line). The first run downloads about 500 MB of models.
Exit code 1 if any check fails.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw  # noqa: E402

NONSENSE = ["xylophone repair manual", "capital of peru"]


def _make_folder(root: Path, photos: list[tuple[Path, str]]) -> list[tuple[str, str]]:
    """Write the sample files; returns (query, expected title) pairs."""
    import docx
    import pymupdf

    pdf = pymupdf.open()
    pdf.new_page().insert_textbox(pymupdf.Rect(50, 50, 545, 790),
                                  "Linear regression on housing prices. Mean squared error.", fontsize=11)
    pdf.save(root / "regression_notes.pdf")
    word = docx.Document()
    word.add_paragraph("Schengen visa appointment on 14 January. Bring passport photos.")
    word.save(root / "travel_checklist.docx")
    (root / "stew.txt").write_text("Lentil stew: onions, cumin, red lentils, simmer 25 minutes.")
    shot = Image.new("RGB", (900, 260), "white")
    ImageDraw.Draw(shot).text((30, 100), "AI Engineering Intern - Python, LangGraph - apply by Friday",
                              fill="black", font_size=28)
    shot.save(root / "Screenshot_job_post.png")
    visited = datetime(2026, 12, 16, 20).timestamp() * 1000
    (root / "findthat-export-smoke.json").write_text(json.dumps({"history": [
        {"url": "https://devfolio.example.com/hackathons/build-for-bharat",
         "title": "Build for Bharat Hackathon — ₹50,000 prize pool",
         "lastVisitTime": visited, "visitCount": 4}]}))
    cases = [
        ("regression housing pdf", "regression_notes.pdf"),
        ("when is my visa appointment", "travel_checklist.docx"),
        ("lentil recipe", "stew.txt"),
        ("screenshot of the internship job post", "Screenshot_job_post"),
        ("hackathon prize I saw in chrome", "Build for Bharat Hackathon — ₹50,000 prize pool"),
    ]
    for i, (path, word) in enumerate(photos):
        name = f"IMG_{2031 + i}{path.suffix.lower()}"
        shutil.copy(path, root / name)
        cases.append((f"I have an image with {word} on it", Path(name).stem))
    return cases


def _check(label: str, ok: bool, detail: str, failures: list[str]) -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {label}: {detail}")
    if not ok:
        failures.append(label)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--photo", action="append", default=[], help="PATH:WORD")
    parser.add_argument("--audio", type=Path)
    parser.add_argument("--answers", action="store_true", help="ask Gemini (sends passages to Google)")
    args = parser.parse_args(argv)
    photos = []
    for spec in args.photo:
        path, _, word = spec.rpartition(":")
        photos.append((Path(path), word))

    from ingestion.watcher import Watcher
    from search.rerank import load_reranker
    from search.retrieval import SearchEngine
    from search.vision import get_image_model

    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "Documents"
        root.mkdir()
        cases = _make_folder(root, photos)
        started = time.perf_counter()
        engine = SearchEngine(None, background_backfill=False)
        print(f"Models: text {engine.embedder.name}, image "
              f"{'on' if engine.images else 'OFF'}, rerank {'on' if engine.reranker else 'off'}")
        watcher = Watcher([root], on_index=engine.index, on_remove=engine.remove,
                          state_path=Path(tmp) / "state.json", settle_seconds=0)
        report = watcher.scan()
        print(f"Indexed {report.items} items from {len(report.indexed)} files "
              f"in {time.perf_counter() - started:.1f} s; errors: {report.errors or 'none'}")
        _check("image model loaded", get_image_model() is not None, "CLIP via fastembed", failures)

        print("\nSearches")
        for query, expected in cases:
            response = engine.search(query)
            top = response.results[0] if response.results else None
            got = top.item.title if top else "(nothing)"
            why = " · ".join(top.reasons[:2]) if top else ""
            _check(query, got == expected, f"{got} [{response.timings.get('total', 0):.0f} ms] {why}", failures)
        for query in NONSENSE:
            response = engine.search(query)
            _check(query, not response.results, f"{len(response.results)} results, "
                   f"{len(response.hidden)} closest offered", failures)

        print("\nChanges")
        note = root / "stew.txt"
        note.write_text("Mango lassi: yoghurt, mango pulp, cardamom.")
        time.sleep(1.1)
        note.touch()
        watcher.scan()
        found = [r.item.title for r in engine.search("mango lassi").results[:1]]
        _check("edited file re-indexed", found == ["stew.txt"], str(found), failures)
        (root / "travel_checklist.docx").unlink()
        watcher.scan()
        gone = "travel_checklist.docx" not in [r.item.title for r in engine.search("visa appointment").results]
        _check("deleted file removed", gone, "visa search no longer finds it", failures)

        if args.audio:
            print("\nVoice")
            from search.voice import transcribe
            begun = time.perf_counter()
            text = transcribe(args.audio.read_bytes())
            _check("whisper transcript", bool(text.strip()),
                   f"{text!r} in {time.perf_counter() - begun:.1f} s", failures)

        print("\nAnswer sources (reranker)")
        from search.answer import choose_sources
        question = "what do I need to cook lentils?"
        results = engine.search("lentil stew").results + engine.search(question).results
        sources = choose_sources(question, results, load_reranker())
        print("  picked:", [s.item.title for s in sources] or "(none)")
        if args.answers:
            from ingestion.screenshots import gemini_api_keys
            from search.answer import answer_question, gemini_generate
            keys = gemini_api_keys()
            answer = answer_question(question, results, consent=True, generate=gemini_generate(keys)) \
                if keys else None
            _check("gemini answer", bool(answer and answer.cited),
                   answer.text if answer else "no GEMINI_API_KEY", failures)

    print(f"\n{'All checks passed' if not failures else f'{len(failures)} failed: ' + ', '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
