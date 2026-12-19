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
* P50 / P95 search time over every query (query embedding included: the
  query cache is cleared before each timed search)
* Hit@5: share of queries with a right item in the top five results
* MRR: mean of 1 / rank of the first right item (0 past rank 10)
* P@5: right items in the top five / min(5, number of right items), so a
  query with one right answer scores 1.0 when it is found, and "my invoices"
  (three right answers) only when all three are
* Hit@5 per query kind (exact words, paraphrase, time, source, group)

The cases are in scripts/bench_cases.py.

Before the fast-search change, search scanned and scored every item on each
query: 24.8 ms at 1,000 items and 247.8 ms at 10,000 (hashing embedder, on the
earlier 20-query set), so it grew linearly with the index.
"""

from __future__ import annotations

import argparse
import random
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from search import embeddings  # noqa: E402
from search.retrieval import SearchEngine  # noqa: E402
from storage.models import Item  # noqa: E402
from scripts.bench_cases import NEEDLES, NOW, QUERIES, ago  # noqa: E402

EMBEDDERS = {
    "model2vec": "from search.embeddings import Model2VecEmbedder as E",
    "minilm": "from search.embeddings import SentenceTransformerEmbedder as E",
    "hash": "from search.embeddings import HashingEmbedder as E",
}
ENV = {"model2vec": "model2vec", "minilm": "minilm", "hash": "hash"}
KINDS = ["exact", "paraphrase", "time", "source", "group"]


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
    code = (f"import time; t=time.perf_counter(); {EMBEDDERS[name]}; E().encode(['warm']); "
            "print(time.perf_counter()-t)")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             timeout=600, cwd=Path(__file__).resolve().parents[1])
        return float(out.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError, subprocess.SubprocessError):
        return None


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def open_engine(name: str) -> SearchEngine:
    os.environ["FINDTHAT_EMBEDDER"] = ENV[name]
    embeddings.get_embedder.cache_clear()
    engine = SearchEngine(None)
    expected = {"hash": "hashing-fallback"}.get(name)
    if expected and engine.embedder.name != expected:
        raise RuntimeError(f"got {engine.embedder.name}")
    if name != "hash" and engine.embedder.name == "hashing-fallback":
        raise RuntimeError(f"{name} is not installed")
    return engine


def run(sizes: list[int], embedders: list[str], repeats: int) -> str:
    lines = [f"# Search benchmark\n\nRun {datetime.now():%Y-%m-%d %H:%M} on `{sys.platform}`, "
             f"Python {sys.version.split()[0]}. {len(QUERIES)} labelled queries "
             f"({', '.join(f'{sum(k == q[2] for q in QUERIES)} {k}' for k in KINDS)}), "
             f"{len(NEEDLES)} needle items hidden in generated filler. Times in milliseconds, "
             f"for `SearchEngine.search`; each query is timed {repeats}x after a warm-up run, "
             "with the query embedding included.\n"]
    for name in embedders:
        try:
            engine = open_engine(name)
        except Exception as exc:  # not installed here
            lines.append(f"\n## {name}\n\nSkipped: {exc}\n")
            continue
        start = cold_start(name)
        lines.append(f"\n## {name} (`{engine.embedder.name}`)\n")
        lines.append(f"Cold start (import + load + first encode, new process): **{start:.2f} s**\n"
                     if start is not None else "Cold start: not measured\n")
        lines.append("| Items | Index items/s | P50 | P95 | Hit@5 | MRR | P@5 | "
                     + " | ".join(KINDS) + " |")
        lines.append("|---:" * (7 + len(KINDS)) + "|")
        for size in sizes:
            engine = open_engine(name)
            items = NEEDLES + filler(max(0, size - len(NEEDLES)))
            t = time.perf_counter()
            engine.index(items)
            rate = len(items) / (time.perf_counter() - t)
            times, hit5, rr, p5 = [], [], [], []
            by_kind: dict[str, list[bool]] = {k: [] for k in KINDS}
            for query, wanted, kind in QUERIES:
                engine.search(query, limit=10, now=NOW)  # warm-up
                for _ in range(repeats):
                    engine._query_cache.clear()
                    r = engine.search(query, limit=10, now=NOW)
                    times.append(r.elapsed_ms)
                ranked = [x.item.id for x in r.results]
                first = next((n for n, i in enumerate(ranked, 1) if i in wanted), None)
                hit5.append(bool(first and first <= 5))
                rr.append(1 / first if first else 0.0)
                p5.append(len(wanted & set(ranked[:5])) / min(5, len(wanted)))
                by_kind[kind].append(hit5[-1])
            kinds = " | ".join(f"{sum(v)}/{len(v)}" for v in by_kind.values())
            lines.append(f"| {size:,} | {rate:,.0f} | {pct(times, 50):.2f} | {pct(times, 95):.2f} "
                         f"| {sum(hit5)}/{len(QUERIES)} | {statistics.mean(rr):.2f} "
                         f"| {statistics.mean(p5):.2f} | {kinds} |")
            engine.db.conn.close()
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sizes", type=int, nargs="+", default=[100, 1000, 10000])
    ap.add_argument("--embedders", nargs="+", default=list(EMBEDDERS), choices=list(EMBEDDERS))
    ap.add_argument("--repeats", type=int, default=3)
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
