"""FindThat — the local search page.

Run it with the launcher for your system (run.bat, run.command, run.sh) or:

    streamlit run app.py

Everything runs on this computer; the page is served on localhost only.
"""

from __future__ import annotations

import html
from pathlib import Path

import streamlit as st

from app_support import (
    ACCEPTED_UPLOADS, DATA_DIR, import_upload, is_web, load_demo, meta_line,
    open_original, snippet, thumbnail,
)
from ingestion.watcher import Watcher, suggested_folders
from search import voice
from search.answer import answer_question, is_question
from search.enrich import Enricher
from search.retrieval import SearchEngine
from storage.models import SOURCE_LABELS

st.set_page_config(page_title="FindThat", page_icon="🔎", layout="centered")

st.markdown(
    """
    <style>
      .block-container {padding-top: 2.5rem; max-width: 760px;}
      p.ft-brand {font-size: 2.6rem; line-height: 1.1; font-weight: 800; letter-spacing: -0.03em; margin: 0;}
      .ft-brand span {color: #6E56CF;}
      p.ft-kicker {font-size: .75rem; letter-spacing: .12em; text-transform: uppercase;
                  color: #6F6E77; margin: .2rem 0 1.2rem;}
      .ft-meta {color: #6F6E77; font-size: .85rem; margin-top: -.4rem;}
      .ft-why {color: #3A3541; font-size: .85rem; margin: .3rem 0 0;}
      .ft-related {color: #6F6E77; font-size: .8rem; margin: .25rem 0 0;}
      .ft-related a {color: #4B3A9E;}
      .ft-badge {display: inline-block; font-size: .72rem; font-weight: 600;
                 padding: .1rem .5rem; border-radius: 999px; margin-left: .4rem;
                 vertical-align: middle;}
      .ft-strong {background: #E9E2FF; color: #4B3A9E;}
      .ft-good {background: #EEF6EE; color: #2F6B34;}
      .ft-possible {background: #F1F0F4; color: #6F6E77;}
    </style>
    """,
    unsafe_allow_html=True,
)

SOURCES = {"All sources": None, "Screenshots": "screenshot", "History": "history",
           "Files": "file", "Bookmarks": "bookmark"}


@st.cache_resource(show_spinner="Loading the search model (first start takes a moment)…")
def get_engine() -> SearchEngine:
    return SearchEngine(DATA_DIR)


@st.cache_resource
def get_enricher() -> Enricher:
    """Adds Gemini descriptions to watched screenshots in the background, so
    they are searchable from local OCR first (used only with consent)."""
    enricher = Enricher(get_engine())
    enricher.start()
    return enricher


@st.cache_resource(show_spinner="Loading speech recognition (first voice search downloads it)…")
def get_transcriber():
    voice._model()  # load Whisper once per app process
    return lambda audio: voice.transcribe(audio)


@st.cache_data(max_entries=200, show_spinner=False)
def _thumb(path: str, mtime: float) -> bytes | None:
    return thumbnail(path)


def thumbnail_of(path: str) -> bytes | None:
    try:
        return _thumb(path, Path(path).stat().st_mtime)
    except OSError:
        return None


@st.cache_resource
def watcher_state() -> dict:
    """The background watcher outlives page reruns; one per app process."""
    return {"watcher": None, "stop": None, "last": ""}


engine = get_engine()


# --- sidebar: add data, watch folders, privacy ------------------------------
with st.sidebar:
    st.subheader("Add to your memory")
    consent = st.checkbox(
        "Describe screenshots with Gemini (sends images to Google)",
        value=False,
        help="Off: screenshots are read with local OCR and never leave this computer.",
    )
    answers = st.checkbox(
        "Answer questions with Gemini (sends your question and short passages from the "
        "top results to Google)",
        value=engine.db.get_setting("answer_consent", False) is True,
        help="Off: nothing about your searches leaves this computer.",
    )
    if answers != (engine.db.get_setting("answer_consent", False) is True):
        engine.db.set_setting("answer_consent", answers)
    uploads = st.file_uploader(
        "Chrome exports, documents or screenshots",
        type=[e.lstrip(".") for e in ACCEPTED_UPLOADS],
        accept_multiple_files=True,
    )
    if uploads and st.button("Index these files", type="primary", use_container_width=True):
        with st.spinner("Reading and indexing…"):
            for up in uploads:
                report = import_upload(engine, up.name, up.getvalue(), screenshot_consent=consent)
                for name, err in report.errors.items():
                    st.error(f"{name}: {err}")
                for name, warn in report.warnings.items():
                    st.warning(f"{name}: {warn}")
                if report.files:
                    st.success(f"{up.name}: {report.indexed} items")

    st.divider()
    st.subheader("Watch folders")
    state = watcher_state()
    default_folders = "\n".join(str(p) for p in suggested_folders())
    folders_text = st.text_area("One folder per line", value=default_folders, height=90,
                                disabled=state["watcher"] is not None)
    if state["watcher"] is None:
        if st.button("Start watching", use_container_width=True):
            folders = [f for f in folders_text.splitlines() if f.strip() and Path(f).expanduser().is_dir()]
            if not folders:
                st.error("None of those folders exist.")
            else:
                watcher = Watcher(folders, on_index=engine.index, on_remove=engine.remove,
                                  state_path=DATA_DIR / "watch_state.json",
                                  screenshot_consent=consent,
                                  enrich=get_enricher().submit if consent else None)

                def remember(report, state=state):
                    if report.changed:
                        state["last"] = report.summary()

                _, stop = watcher.start(interval=10, on_report=remember)
                state.update(watcher=watcher, stop=stop)
                st.rerun()
    else:
        st.caption("Watching for new files every 10 seconds."
                   + (f" Last change: {state['last']}." if state["last"] else ""))
        if st.button("Stop watching", use_container_width=True):
            state["stop"].set()
            state.update(watcher=None, stop=None)
            st.rerun()

    st.divider()
    st.subheader("Privacy")
    exclusions = st.text_area(
        "Never index (one per line)", value="\n".join(engine.exclusions),
        placeholder="*bank*\nmedical", height=80,
        help="Matches web addresses, file paths and titles. Plain words match anywhere; "
             "* and ? are wildcards.",
    )
    if st.button("Save exclusions", use_container_width=True):
        patterns = [p.strip() for p in exclusions.splitlines() if p.strip()]
        removed = engine.set_exclusions(patterns)
        st.success(f"Saved. Removed {removed} matching items.")
    with st.expander("Delete everything"):
        st.write("Removes the whole index from this computer. Your original files stay.")
        if st.button("Delete the index", type="secondary"):
            engine.clear()
            st.success("Index deleted.")
    st.caption("Your index lives in the data/ folder on this computer. "
               "Nothing is uploaded unless you tick the Gemini box above.")


# --- main: search -----------------------------------------------------------
st.markdown('<p class="ft-brand">FindThat<span>.</span></p>'
            '<p class="ft-kicker">Your personal digital memory</p>', unsafe_allow_html=True)

counts = engine.counts()
if sum(counts.values()) == 0:
    st.info("Your memory is empty. Add files from the sidebar, or try the sample data.")
    if st.button("Load sample data", type="primary"):
        with st.spinner("Indexing the sample history, bookmarks and documents…"):
            report = load_demo(engine)
        st.success(report.summary())
        st.rerun()

# Voice first: speak, check the words, search. The recording stays in memory,
# is read on this computer (Whisper) and is dropped once it is transcribed.
st.session_state.setdefault("query", "")
st.session_state.setdefault("voice_round", 0)
if voice.available():
    recording = st.audio_input("Say what you're looking for",
                               key=f"voice-{st.session_state.voice_round}")
    if recording is not None:
        try:
            with st.spinner("Listening…"):
                heard = get_transcriber()(recording.getvalue())
        except Exception as exc:  # model download or decoding failed
            st.error(f"Couldn't understand the recording ({exc}). Type your search instead.")
            st.session_state.voice_round += 1  # drop the clip so reruns don't retry it
        else:
            st.session_state.query = heard
            st.session_state.voice_round += 1  # a fresh recorder: the clip is gone
            if not heard:
                st.warning("Didn't catch any words. Try again, a little closer to the mic.")
            st.rerun()

query = st.text_input("What are you trying to remember?", key="query",
                      placeholder="That website about AI agents I saw last week",
                      help="Voice searches land here first, so you can fix a word before searching.")
choice = st.segmented_control("Source", list(SOURCES), default="All sources",
                              label_visibility="collapsed")


def draw_quick(items) -> None:
    """Stage one: keyword matches, before ranking is done."""
    st.caption("Refining…")
    for item in items:
        with st.container(border=True):
            st.markdown(f"<p style='margin:0'><b>{html.escape(item.title)}</b></p>"
                        f"<p class='ft-meta'>{html.escape(meta_line(item))}</p>",
                        unsafe_allow_html=True)


def draw_answer(question: str, results) -> None:
    """The generation step: Gemini answers from the top results, with sources."""
    try:
        with st.spinner("Writing an answer from your results…"):
            reply = answer_question(question, results, consent=True)
    except Exception as exc:
        st.warning(f"No written answer: {exc}")
        return
    if reply is None:
        return
    numbers = reply.cited  # "Not in your memory." cites nothing, so lists nothing
    links = []
    for n in numbers:
        item = reply.sources[n - 1].item
        label = html.escape(f"[{n}] {item.title[:60]}")
        ref = item.original_reference
        links.append(f"<a href='{html.escape(ref, quote=True)}' target='_blank' rel='noopener'>"
                     f"{label}</a>" if is_web(ref) else label)
    with st.container(border=True):
        st.markdown(f"<p style='margin:0'>{html.escape(reply.text)}</p>" +
                    (f"<p class='ft-related'>Sources: {' · '.join(links)}</p>" if links else ""),
                    unsafe_allow_html=True)


def draw_related(item) -> None:
    related = engine.related(item.id)
    if not related:
        return
    links = []
    for other in related:
        label = html.escape(other.title if len(other.title) <= 48 else other.title[:47] + "…")
        ref = other.original_reference
        links.append(f"<a href='{html.escape(ref, quote=True)}' target='_blank' rel='noopener'>{label}</a>"
                     if is_web(ref) else label)
    st.markdown("<p class='ft-related'>Related: " + " · ".join(links) + "</p>",
                unsafe_allow_html=True)


def draw_result(hit, keywords) -> None:
    item = hit.item
    badge = {"Strong match": "ft-strong", "Good match": "ft-good"}.get(hit.strength, "ft-possible")
    esc = html.escape  # titles and text come from web pages and files: never render them
    with st.container(border=True):
        image = thumbnail_of(item.original_reference) if item.source_type == "screenshot" else None
        body = st.container()
        if image:
            pic, body = st.columns([1, 2.4])
            pic.image(image, use_container_width=True)
        title = f"<b>{esc(item.title)}</b>"
        if is_web(item.original_reference):  # pages open in one click, like the desktop app
            title = (f"<a href='{esc(item.original_reference, quote=True)}' target='_blank' "
                     f"rel='noopener'>{title}</a>")
        body.markdown(f"<p style='margin:0'>{title}"
                      f"<span class='ft-badge {badge}'>{hit.strength}</span></p>"
                      f"<p class='ft-meta' style='margin-top:.1rem'>{esc(meta_line(item))}</p>",
                      unsafe_allow_html=True)
        text = snippet(item, keywords)
        if text:
            body.markdown(f"<p style='margin:.2rem 0'>{esc(text)}</p>", unsafe_allow_html=True)
        body.markdown("<p class='ft-why'>Why: " + esc(" · ".join(hit.reasons)) + "</p>",
                      unsafe_allow_html=True)
        with body:
            draw_related(item)
        col_open, col_remove, _ = st.columns([1.3, 1.6, 2])
        ref = item.original_reference
        if is_web(ref):
            col_open.link_button("Open original", ref, use_container_width=True)
        elif ref and col_open.button("Open original", key=f"open-{item.id}", use_container_width=True):
            if not open_original(ref):
                st.warning("The original file is no longer there.")
        if col_remove.button("Remove from index", key=f"rm-{item.id}", use_container_width=True,
                             help="Remove from the search index (the original stays)"):
            engine.remove_with_related(item.id)
            st.rerun()


if query.strip():
    source = SOURCES.get(choice or "All sources")
    results_area = st.empty()
    quick = engine.quick_search(query, source_filter=source)
    if quick:  # shows at once; replaced by the ranked list below
        with results_area.container():
            draw_quick(quick)
    response = engine.search(query, source_filter=source)
    with results_area.container():
        n = len(response.results)
        note = f"{n} potential match{'es' if n != 1 else ''} · {response.elapsed_ms:.0f} ms"
        if "date" in response.relaxed_filters:
            note += " · nothing from that time, showing the closest dates"
        if not n:
            note = "Nothing matches well." if response.hidden else "Nothing matches yet."
            note += " Try other words you remember, or another source."
        st.caption(note)
        if n and answers and is_question(query):
            draw_answer(query, response.results)
        for hit in response.results:
            draw_result(hit, response.query.keywords)
        if not n and response.hidden:
            with st.expander("The closest anyway"):
                for hit in response.hidden:
                    draw_result(hit, response.query.keywords)

st.divider()
cols = st.columns(4)
for col, (source, label) in zip(cols, [("screenshot", "Screenshots"), ("file", "Files"),
                                       ("history", "History"), ("bookmark", "Bookmarks")]):
    col.metric(label, counts.get(source, 0))
