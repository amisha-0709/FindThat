# Search benchmark

Run 2026-12-19 10:00 on `linux`, Python 3.13.18. 20 labelled queries, 10 needle items hidden in generated filler. Times in milliseconds, for `SearchEngine.search`; each query is timed 3x after a warm-up run, with the query embedding included.


## model2vec (`minishlab/potion-base-8M`)

Cold start (import + load + first encode, new process): **0.82 s**

| Items | Index items/s | P50 | P95 | Hit@5 |
|---:|---:|---:|---:|---:|
| 100 | 697 | 2.37 | 2.78 | 20/20 |
| 1,000 | 3,066 | 4.96 | 6.19 | 20/20 |
| 10,000 | 4,020 | 5.51 | 17.07 | 20/20 |

## minilm (`all-MiniLM-L6-v2`)

Cold start (import + load + first encode, new process): **4.84 s**

| Items | Index items/s | P50 | P95 | Hit@5 |
|---:|---:|---:|---:|---:|
| 100 | 311 | 9.82 | 11.26 | 20/20 |
| 1,000 | 356 | 13.93 | 24.69 | 20/20 |
| 10,000 | 338 | 77.51 | 136.05 | 20/20 |

## hash (`hashing-fallback`)

Cold start (import + load + first encode, new process): **0.11 s**

| Items | Index items/s | P50 | P95 | Hit@5 |
|---:|---:|---:|---:|---:|
| 100 | 2,089 | 3.47 | 4.31 | 20/20 |
| 1,000 | 2,790 | 4.50 | 5.54 | 20/20 |
| 10,000 | 2,936 | 5.47 | 15.00 | 20/20 |
