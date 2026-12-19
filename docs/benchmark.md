# Search benchmark

Run 2026-12-19 10:19 on `linux`, Python 3.13.18. 110 labelled queries (60 exact, 26 paraphrase, 8 time, 11 source, 5 group), 36 needle items hidden in generated filler. Times in milliseconds, for `SearchEngine.search`; each query is timed 3x after a warm-up run, with the query embedding included.


## model2vec (`minishlab/potion-base-8M`)

Cold start (import + load + first encode, new process): **1.00 s**

| Items | Index items/s | P50 | P95 | Hit@5 | MRR | P@5 | exact | paraphrase | time | source | group |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 520 | 3.52 | 4.41 | 106/110 | 0.91 | 0.96 | 60/60 | 23/26 | 8/8 | 11/11 | 4/5 |
| 1,000 | 3,177 | 5.16 | 7.73 | 96/110 | 0.86 | 0.87 | 58/60 | 19/26 | 7/8 | 9/11 | 3/5 |
| 10,000 | 3,859 | 5.64 | 20.76 | 95/110 | 0.85 | 0.86 | 58/60 | 18/26 | 7/8 | 9/11 | 3/5 |

## minilm (`all-MiniLM-L6-v2`)

Cold start (import + load + first encode, new process): **5.75 s**

| Items | Index items/s | P50 | P95 | Hit@5 | MRR | P@5 | exact | paraphrase | time | source | group |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 247 | 9.40 | 12.05 | 106/110 | 0.95 | 0.96 | 59/60 | 24/26 | 8/8 | 11/11 | 4/5 |
| 1,000 | 166 | 18.78 | 24.98 | 103/110 | 0.91 | 0.93 | 59/60 | 23/26 | 7/8 | 11/11 | 3/5 |
| 10,000 | 253 | 121.99 | 139.65 | 100/110 | 0.89 | 0.90 | 58/60 | 22/26 | 7/8 | 10/11 | 3/5 |

## hash (`hashing-fallback`)

Cold start (import + load + first encode, new process): **0.10 s**

| Items | Index items/s | P50 | P95 | Hit@5 | MRR | P@5 | exact | paraphrase | time | source | group |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 2,718 | 2.70 | 4.09 | 102/110 | 0.88 | 0.92 | 60/60 | 18/26 | 8/8 | 11/11 | 5/5 |
| 1,000 | 2,930 | 5.66 | 14.93 | 97/110 | 0.85 | 0.88 | 59/60 | 17/26 | 8/8 | 9/11 | 4/5 |
| 10,000 | 2,820 | 7.72 | 27.21 | 94/110 | 0.82 | 0.85 | 58/60 | 15/26 | 8/8 | 9/11 | 4/5 |
