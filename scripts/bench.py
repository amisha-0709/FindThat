"""Search latency and quality benchmark.

    python scripts/bench.py                    # 100 / 1,000 / 10,000 items, every embedder installed
    python scripts/bench.py --sizes 100 1000 --embedders model2vec hash
    python scripts/bench.py --out docs/benchmark.md

A corpus of labelled "needle" items (the things a user would look for) is
hidden among generated filler items that reuse the same vocabulary (Python,
React, internships, dates...), so a search has to tell them apart. For each
embedder and corpus size it reports:

* cold start: seconds to import and load the embedding model (new process)
* indexing: items per second
* P50 / P95 search time over every query, per retriever configuration
* Hit@5: share of queries whose right item is in the top five results
* where the time goes, per stage, for the full hybrid search

Configurations: semantic only; semantic + keyword + filters; + entity links.
"""

from __future__ import annotations

import argparse
import random
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from search.hybrid import search  # noqa: E402
from storage.index import Index  # noqa: E402
from storage.models import Item  # noqa: E402

NOW = datetime(2026, 12, 19, 10, 0)
CONFIGS = {
    "semantic only": ("semantic",),
    "semantic + keyword + filters": ("semantic", "keyword"),
    "hybrid + entity links": ("semantic", "keyword", "entity"),
}
EMBEDDERS = {
    "model2vec": "from search.embeddings import Model2VecEmbedder as E",
    "minilm": "from search.embeddings import SentenceTransformerEmbedder as E",
    "hash": "from search.embeddings import HashingEmbedder as E",
}


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat(timespec="seconds")


NEEDLES = [
    Item(id="n_job_shot", source_type="screenshot", title="Screenshot 2026-12-15 at 10.04.12",
         content="AI Engineering Intern · Acme Labs · Bengaluru. Build agents with Python, LangGraph and n8n.",
         visual_attributes=["purple", "white"], timestamp=ago(4)),
    Item(id="n_regression_pdf", parent_id="n_regression", source_type="file",
         title="regression_housing_example.pdf", location="page 2",
         content="Multiple linear regression predicts house prices from area, bedrooms and location.",
         timestamp=ago(60)),
    Item(id="n_hackathon_hist", source_type="history", title="Build for Bharat Hackathon — ₹50,000 prize pool",
         original_reference="https://hack.example/build-for-bharat", timestamp=ago(3)),
    Item(id="n_figma_bm", source_type="bookmark", title="Brutalist portfolio inspiration",
         content="Bold typography, raw grids and monochrome layouts for personal websites.",
         original_reference="https://designs.example/brutalist", timestamp=ago(20)),
    Item(id="n_visa_doc", parent_id="n_visa", source_type="file", title="travel_checklist.docx",
         content="Schengen visa appointment on 14 January. Bring passport photos, bank statements, hotel booking.",
         location="paragraphs 1–3", timestamp=ago(9)),
    Item(id="n_recipe_shot", source_type="screenshot", title="Screenshot 2026-12-18 at 21.30.00",
         content="Paneer butter masala: tomatoes, cashews, butter, kasuri methi. Cook 25 minutes.",
         visual_attributes=["orange"], timestamp=ago(0.5)),
    Item(id="n_kafka_hist", source_type="history", title="Exactly-once delivery in Apache Kafka",
         content="Idempotent producers and transactions give exactly-once semantics.",
         original_reference="https://blog.example/kafka-exactly-once", timestamp=ago(30)),
    Item(id="n_invoice_doc", parent_id="n_invoice", source_type="file", title="invoice_INV-20931.pdf",
         content="Invoice INV-20931 from Northwind Supplies. Total due ₹18,450 by 31 December.",
         location="page 1", timestamp=ago(12)),
    Item(id="n_gym_bm", source_type="bookmark", title="Couch to 5K running plan",
         content="Nine-week beginner running schedule, three sessions a week.",
         original_reference="https://fit.example/c25k", timestamp=ago(45)),
    Item(id="n_react_shot", source_type="screenshot", title="Screenshot 2026-12-17 at 16.20.41",
         content="Error: Hydration failed because the initial UI does not match what was rendered on the server. Next.js",
         visual_attributes=["red", "black"], timestamp=ago(2)),
]

QUERIES = [
    ("AI internship screenshot I saw last week mentioning Python and LangGraph", {"n_job_shot"}),
    ("job building agents with langgraph", {"n_job_shot"}),
    ("that purple job post", {"n_job_shot"}),
    ("house price prediction pdf", {"n_regression_pdf"}),
    ("linear regression example", {"n_regression_pdf"}),
    ("hackathon with 50,000 prize", {"n_hackathon_hist"}),
    ("website about a hackathon this week", {"n_hackathon_hist"}),
    ("portfolio design inspiration bookmark", {"n_figma_bm"}),
    ("monochrome personal website layouts", {"n_figma_bm"}),
    ("what documents do I need for the schengen visa", {"n_visa_doc"}),
    ("visa appointment date", {"n_visa_doc"}),
    ("paneer recipe screenshot from yesterday", {"n_recipe_shot"}),
    ("curry with cashews", {"n_recipe_shot"}),
    ("kafka exactly once", {"n_kafka_hist"}),
    ("article on idempotent producers", {"n_kafka_hist"}),
    ("INV-20931", {"n_invoice_doc"}),
    ("northwind invoice amount", {"n_invoice_doc"}),
    ("beginner running plan", {"n_gym_bm"}),
    ("hydration error screenshot", {"n_react_shot"}),
    ("next.js server render mismatch", {"n_react_shot"}),
]

_TOPICS = [
    ("Python", "data pipeline", "pandas dataframe cleanup"), ("React", "component", "state and props"),
    ("internship", "application", "cover letter and resume"), ("travel", "itinerary", "flights and hotels"),
    ("cooking", "recipe", "onions garlic and rice"), ("finance", "budget", "monthly expenses and savings"),
    ("cricket", "match", "scorecard and highlights"), ("music", "playlist", "lo-fi beats for focus"),
    ("Docker", "container", "compose file and volumes"), ("SQL", "query", "joins and indexes"),
    ("design", "landing page", "colours and fonts"), ("fitness", "workout", "squats and push-ups"),
    ("machine learning", "model", "training loss and accuracy"), ("news", "article", "elections and markets"),
    ("shopping", "cart", "headphones and a laptop stand"), ("startup", "pitch deck", "market size and traction"),
]
_SITES = ["medium.example", "news.example", "shop.example", "docs.example", "youtube.example", "wiki.example"]


def filler(n: int, seed: int = 7) -> list[Item]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        a, b, c = rng.sample(_TOPICS, 3)
        source = rng.choice(["screenshot", "file", "history", "bookmark"])
        title = f"{a[0].title()} {a[1]} {rng.randint(1, 999)}"
        content = f"Notes on {a[0]} {a[1]}: {a[2]}. Also {b[0]} {b[1]} and {c[2]}."
        ref = f"https://{rng.choice(_SITES)}/{a[0].lower().replace(' ', '-')}/{i}" \
            if source in ("history", "bookmark") else ""
        out.append(Item(id=f"f{i}", source_type=source, title=title, content=content,
                        original_reference=ref, timestamp=ago(rng.uniform(0, 180)),
                        visual_attributes=[rng.choice(["blue", "white", "grey", "green"])]
                        if source == "screenshot" else []))
    return out


def cold_start(name: str) -> float | None:
    code = f"import time; t=time.perf_counter(); {EMBEDDERS[name]}; E().encode(['warm']); print(time.perf_counter()-t)"
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600,
                             cwd=Path(__file__).resolve().parents[1])
        return float(out.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError, subprocess.SubprocessError):
        return None


def make_embedder(name: str):
    namespace: dict = {}
    exec(EMBEDDERS[name], namespace)  # noqa: S102 - fixed strings above
    return namespace["E"]()


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def run(sizes: list[int], embedders: list[str], repeats: int) -> str:
    lines = [f"# Search benchmark\n\nRun {datetime.now():%Y-%m-%d %H:%M} on `{sys.platform}`, "
             f"Python {sys.version.split()[0]}. {len(QUERIES)} labelled queries, "
             f"{len(NEEDLES)} needle items hidden in generated filler. Times in milliseconds "
             f"unless marked; a search is timed {repeats}× after one warm-up run.\n"]
    for name in embedders:
        try:
            embedder = make_embedder(name)
        except Exception as exc:  # not installed here
            lines.append(f"\n## {name}\n\nSkipped: {type(exc).__name__}: {exc}\n")
            continue
        start = cold_start(name)
        lines.append(f"\n## {name} (`{embedder.name}`)\n")
        lines.append(f"Cold start (import + load + first encode, new process): "
                     f"**{start:.2f} s**\n" if start is not None else "Cold start: not measured\n")
        lines.append("| Items | Index items/s | Configuration | P50 | P95 | Hit@5 |")
        lines.append("|---:|---:|---|---:|---:|---:|")
        stage_rows = []
        for size in sizes:
            items = NEEDLES + filler(max(0, size - len(NEEDLES)))
            index = Index(None, embedder=embedder, make_thumbnails=False)
            t = time.perf_counter()
            index.upsert(items)
            rate = len(items) / (time.perf_counter() - t)
            for label, retrievers in CONFIGS.items():
                times, hits = [], 0
                stages: dict[str, list[float]] = {}
                for query, wanted in QUERIES:
                    search(index, query, k=5, now=NOW, retrievers=retrievers)  # warm-up (fills query cache)
                    index._query_cache.clear()  # time the query embedding too
                    for _ in range(repeats):
                        index._query_cache.clear()
                        r = search(index, query, k=5, now=NOW, retrievers=retrievers)
                        times.append(r.timings["total"])
                        for stage, ms in r.timings.items():
                            stages.setdefault(stage, []).append(ms)
                    hits += bool(wanted & {x.item.id for x in r.results})
                lines.append(f"| {size:,} | {rate:,.0f} | {label} | {pct(times, 50):.2f} | "
                             f"{pct(times, 95):.2f} | {hits}/{len(QUERIES)} |")
                if retrievers == CONFIGS["hybrid + entity links"]:
                    stage_rows.append((size, {s: statistics.median(v) for s, v in stages.items()}))
            index.db.close()
        lines.append("\nWhere the time goes (median ms per stage, full hybrid search):\n")
        names = ["parse", "semantic", "keyword", "entity", "fuse", "total"]
        lines.append("| Items | " + " | ".join(names) + " |")
        lines.append("|---:|" + "---:|" * len(names))
        for size, st in stage_rows:
            lines.append(f"| {size:,} | " + " | ".join(f"{st.get(n, 0):.2f}" for n in names) + " |")
        lines.append("\nWith a repeated query the embedding comes from the cache, so `semantic` drops further.\n")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10000])
    ap.add_argument("--embedders", nargs="+", default=list(EMBEDDERS), choices=list(EMBEDDERS))
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--out", type=Path, help="also write the report to this Markdown file")
    args = ap.parse_args(argv)
    report = run(args.sizes, args.embedders, args.repeats)
    print(report)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
