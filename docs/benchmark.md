# Search benchmark

Run 2026-12-19 11:04 on `linux`, Python 3.13.18. 115 labelled queries (60 exact, 26 paraphrase, 8 time, 11 source, 5 group, 5 photo) and 15 queries with no right answer, over 39 needle items hidden in generated filler. Times in milliseconds for `SearchEngine.search`, each query timed 3x after a warm-up, with the query embedding included. "Empty" counts no-answer queries that correctly showed nothing; "Junk" is the average number of results they showed.


## model2vec (`minishlab/potion-base-8M`), full pipeline

Cold start (import + load + first encode, new process): **0.69 s**. Image model: on; reranker: off.

| Items · index/s | P50 | P95 | Hit@5 | MRR | P@5 | exact | paraphrase | time | source | group | photo | Empty | Junk |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 · 433 | 2.7 | 10.7 | 107/115 | 0.89 | 0.92 | 60/60 | 19/26 | 8/8 | 11/11 | 4/5 | 5/5 | 12/15 | 0.5 |
| 1,000 · 2,400 | 5.5 | 15.2 | 100/115 | 0.86 | 0.87 | 58/60 | 18/26 | 7/8 | 9/11 | 3/5 | 5/5 | 12/15 | 0.8 |
| 10,000 · 3,853 | 5.6 | 46.9 | 100/115 | 0.85 | 0.87 | 58/60 | 18/26 | 7/8 | 9/11 | 3/5 | 5/5 | 12/15 | 0.8 |

## minilm (`all-MiniLM-L6-v2`), full pipeline

Cold start (import + load + first encode, new process): **4.16 s**. Image model: on; reranker: off.

| Items · index/s | P50 | P95 | Hit@5 | MRR | P@5 | exact | paraphrase | time | source | group | photo | Empty | Junk |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 · 238 | 7.3 | 35.3 | 107/115 | 0.92 | 0.92 | 59/60 | 20/26 | 8/8 | 11/11 | 4/5 | 5/5 | 13/15 | 0.4 |
| 1,000 · 364 | 10.2 | 27.0 | 102/115 | 0.88 | 0.88 | 58/60 | 19/26 | 7/8 | 10/11 | 3/5 | 5/5 | 13/15 | 0.7 |
| 10,000 · 343 | 115.5 | 139.5 | 102/115 | 0.88 | 0.88 | 58/60 | 19/26 | 7/8 | 10/11 | 3/5 | 5/5 | 13/15 | 0.7 |

## hash (`hashing-fallback`), full pipeline

Cold start (import + load + first encode, new process): **0.05 s**. Image model: on; reranker: off.

| Items · index/s | P50 | P95 | Hit@5 | MRR | P@5 | exact | paraphrase | time | source | group | photo | Empty | Junk |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 · 747 | 2.6 | 9.3 | 91/115 | 0.78 | 0.78 | 57/60 | 8/26 | 8/8 | 10/11 | 3/5 | 5/5 | 14/15 | 0.1 |
| 1,000 · 2,253 | 5.3 | 40.1 | 89/115 | 0.78 | 0.77 | 57/60 | 8/26 | 8/8 | 9/11 | 2/5 | 5/5 | 13/15 | 0.1 |
| 10,000 · 2,908 | 7.4 | 46.4 | 88/115 | 0.77 | 0.76 | 57/60 | 8/26 | 7/8 | 9/11 | 2/5 | 5/5 | 13/15 | 0.2 |

## What each stage adds (model2vec, 10,000 items)

| Stages | P50 | P95 | Hit@5 | MRR | P@5 | exact | paraphrase | time | source | group | photo | Empty | Junk |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Vector only | 4.6 | 5.3 | 91/115 | 0.78 | 0.79 | 54/60 | 17/26 | 6/8 | 7/11 | 2/5 | 5/5 | 0/15 | 10.0 |
| + keywords (FTS5 / BM25) | 5.1 | 16.4 | 101/115 | 0.86 | 0.88 | 58/60 | 19/26 | 7/8 | 9/11 | 3/5 | 5/5 | 0/15 | 10.0 |
| + entity links | 5.1 | 16.2 | 101/115 | 0.86 | 0.88 | 58/60 | 19/26 | 7/8 | 9/11 | 3/5 | 5/5 | 0/15 | 10.0 |
| + image model (CLIP) | 5.4 | 48.3 | 101/115 | 0.86 | 0.88 | 58/60 | 19/26 | 7/8 | 9/11 | 3/5 | 5/5 | 0/15 | 10.0 |
| + cross-encoder rerank | 107.2 | 138.9 | 101/115 | 0.86 | 0.88 | 58/60 | 19/26 | 7/8 | 9/11 | 3/5 | 5/5 | 0/15 | 10.0 |
| + relevance gate | 110.0 | 139.2 | 100/115 | 0.86 | 0.87 | 58/60 | 18/26 | 7/8 | 9/11 | 3/5 | 5/5 | 12/15 | 0.8 |
| Full pipeline as shipped (rerank off) | 5.6 | 48.2 | 100/115 | 0.85 | 0.87 | 58/60 | 18/26 | 7/8 | 9/11 | 3/5 | 5/5 | 12/15 | 0.8 |

Time per stage, full pipeline (mean ms): parse 0.0, semantic 1.4, keyword 1.3, entities 0.2, image 3.3, score 6.6, fusion 0.2, rerank 0.0, total 13.0

Notes: photos are found even with "Vector only" because the CLIP labels
("coffee", "cat"...) are added to a picture's tags when it is indexed, so every
retriever can match them; the picture retriever is what ranks a photo by its
look when the words don't match a label. The reranker is measured here but off
in the app: at this size it finds nothing more and adds about 100 ms.
