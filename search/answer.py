"""The "generation" step of FindThat's RAG: a short answer from your own
results, with numbered sources.

    from search.answer import answer_question
    reply = answer_question(engine, "when is my visa appointment?", response, consent=True)
    reply.text      # "Your Schengen visa appointment is on 14 January [1]."
    reply.sources   # the results behind [1], [2], ...

Privacy: this is the only step that sends text out, and only when the user
has said yes to it (`consent=True`, the "Answer questions with Gemini"
setting, off by default). What is sent is the question and at most five
short passages (title, source, date, up to 600 characters each) from the
results already found on this computer: never whole files, images, or
anything the privacy exclusions keep out of the index.

The sources are chosen by the local cross-encoder (search/rerank.py) when it
is installed, so the passages sent are the ones that really answer the
question.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from search.ranking import Scored, humanize_age
from search.rerank import load_reranker
from storage.models import SOURCE_LABELS

MAX_SOURCES = 5
PASSAGE_CHARS = 600
MIN_SOURCE_RELEVANCE = 0.02   # reranker score below which a result isn't sent
CACHE_SIZE = 64
NOT_FOUND = "Not in your memory."

QUESTION_START = re.compile(
    r"^(what|when|where|who|whom|which|why|how|is|are|was|were|do|does|did|can|could|"
    r"should|will|would|have|has|had|tell me|show me|list)\b", re.I)

PROMPT = """You answer questions from the user's personal memory: screenshots, \
documents, browser history and bookmarks found on their computer. Use only the \
numbered sources below. Write one to three short sentences, cite every fact with \
its source number like [1] or [2][3], and quote dates, amounts and names exactly. \
If the sources do not answer the question, reply exactly: Not in your memory.

Question: {question}

Sources:
{sources}"""


@dataclass
class Answer:
    text: str
    sources: list[Scored] = field(default_factory=list)  # [1] is sources[0]
    cited: list[int] = field(default_factory=list)       # source numbers the text uses
    model: str = ""

    @property
    def found(self) -> bool:
        return not self.text.lower().startswith("not in your memory")


def is_question(text: str) -> bool:
    """Questions get an answer box by default; other searches on request."""
    text = text.strip()
    return text.endswith("?") or bool(QUESTION_START.match(text))


def passage(hit: Scored, now: datetime | None = None) -> str:
    item = hit.item
    try:
        when = humanize_age(item.dt, now or datetime.now())
    except ValueError:
        when = ""
    where = " · ".join(p for p in (SOURCE_LABELS.get(item.source_type, item.source_type), when,
                                   item.location) if p)
    body = " ".join(" ".join(p for p in (item.description, item.content, ", ".join(item.tags))
                             if p).split())
    if len(body) > PASSAGE_CHARS:
        body = body[: PASSAGE_CHARS - 1].rsplit(" ", 1)[0] + "…"
    return f"{item.title} ({where})\n{body}"


def choose_sources(question: str, results: list[Scored], reranker=None) -> list[Scored]:
    """The results most likely to answer it, best first (at most MAX_SOURCES)."""
    pool = results[: MAX_SOURCES * 2]
    reranker = reranker if reranker is not None else load_reranker()
    if reranker and pool:
        relevance = reranker.scores(question, [passage(h) for h in pool])
        ranked = sorted(zip(pool, relevance), key=lambda pair: pair[1], reverse=True)
        kept = [h for h, r in ranked if r >= MIN_SOURCE_RELEVANCE]
        pool = kept or [h for h, _ in ranked[:2]]
    return pool[:MAX_SOURCES]


def gemini_generate(keys: list[str], model: str | None = None) -> Callable[[str], str]:
    """Plain-text generation with the same keys and rotation as screenshots."""
    from ingestion.screenshots import DEFAULT_MODEL, _worth_another_key

    model = model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL

    def generate(prompt: str) -> str:
        from google import genai
        from google.genai import types

        last: Exception | None = None
        for key in keys:
            try:
                client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=60_000))
                response = client.models.generate_content(
                    model=model, contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.1, max_output_tokens=300))
                return (response.text or "").strip()
            except Exception as exc:
                last = exc
                if not _worth_another_key(exc):
                    raise
        raise last or RuntimeError("no Gemini key")

    generate.model = model  # type: ignore[attr-defined]
    return generate


_cache: OrderedDict[str, Answer] = OrderedDict()


def answer_question(question: str, results: list[Scored], consent: bool,
                    generate: Callable[[str], str] | None = None, reranker=None) -> Answer | None:
    """An answer with sources, or None when not allowed or nothing to go on.

    Raises when Gemini fails, so the page can say why."""
    if consent is not True or not results or not question.strip():
        return None
    sources = choose_sources(question, results, reranker)
    if not sources:
        return None
    key = hashlib.sha256(json.dumps([question.strip().lower(), [h.item.id for h in sources],
                                     [h.item.timestamp for h in sources]]).encode()).hexdigest()
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    if generate is None:
        from ingestion.screenshots import gemini_api_keys

        keys = gemini_api_keys()
        if not keys:
            raise RuntimeError("Add a Gemini key to .env to get written answers.")
        generate = gemini_generate(keys)
    numbered = "\n\n".join(f"[{n}] {passage(h)}" for n, h in enumerate(sources, start=1))
    text = generate(PROMPT.format(question=question.strip(), sources=numbered))
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text)
                    if 1 <= int(n) <= len(sources)})
    if not cited:
        # Only answers built from the user's own items are shown: text that
        # cites none of them may come from the model's general knowledge.
        text = NOT_FOUND
    reply = Answer(text=text, sources=sources, cited=cited,
                   model=getattr(generate, "model", ""))
    _cache[key] = reply
    if len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return reply
