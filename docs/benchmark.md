# Search benchmark

Run 2026-12-19 09:45 on `linux`, Python 3.13.18. 20 labelled queries, 10 needle items hidden in generated filler. Times in milliseconds unless marked; a search is timed 3× after one warm-up run.


## model2vec (`minishlab/potion-base-8M`)

Cold start (import + load + first encode, new process): **0.74 s**

| Items | Index items/s | Configuration | P50 | P95 | Hit@5 |
|---:|---:|---|---:|---:|---:|
| 100 | 689 | semantic only | 0.93 | 1.13 | 19/20 |
| 100 | 689 | semantic + keyword + filters | 1.13 | 1.32 | 20/20 |
| 100 | 689 | hybrid + entity links | 1.20 | 1.73 | 20/20 |
| 1,000 | 3,918 | semantic only | 1.35 | 1.68 | 19/20 |
| 1,000 | 3,918 | semantic + keyword + filters | 1.53 | 2.59 | 20/20 |
| 1,000 | 3,918 | hybrid + entity links | 1.62 | 2.27 | 20/20 |
| 10,000 | 4,175 | semantic only | 1.96 | 3.08 | 19/20 |
| 10,000 | 4,175 | semantic + keyword + filters | 2.22 | 6.70 | 20/20 |
| 10,000 | 4,175 | hybrid + entity links | 2.30 | 8.52 | 20/20 |

Where the time goes (median ms per stage, full hybrid search):

| Items | parse | semantic | keyword | entity | fuse | total |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 0.08 | 0.91 | 0.11 | 0.03 | 0.06 | 1.19 |
| 1,000 | 0.09 | 1.14 | 0.14 | 0.04 | 0.14 | 1.62 |
| 10,000 | 0.09 | 1.52 | 0.18 | 0.05 | 0.44 | 2.30 |

With a repeated query the embedding comes from the cache, so `semantic` drops further.


## minilm (`all-MiniLM-L6-v2`)

Cold start (import + load + first encode, new process): **4.30 s**

| Items | Index items/s | Configuration | P50 | P95 | Hit@5 |
|---:|---:|---|---:|---:|---:|
| 100 | 377 | semantic only | 5.33 | 6.04 | 19/20 |
| 100 | 377 | semantic + keyword + filters | 5.47 | 6.12 | 20/20 |
| 100 | 377 | hybrid + entity links | 5.54 | 6.04 | 20/20 |
| 1,000 | 420 | semantic only | 5.58 | 6.63 | 19/20 |
| 1,000 | 420 | semantic + keyword + filters | 6.00 | 6.61 | 20/20 |
| 1,000 | 420 | hybrid + entity links | 5.93 | 6.80 | 20/20 |
| 10,000 | 394 | semantic only | 65.75 | 135.53 | 18/20 |
| 10,000 | 394 | semantic + keyword + filters | 123.44 | 132.63 | 20/20 |
| 10,000 | 394 | hybrid + entity links | 123.86 | 135.81 | 20/20 |

Where the time goes (median ms per stage, full hybrid search):

| Items | parse | semantic | keyword | entity | fuse | total |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 0.08 | 5.17 | 0.10 | 0.03 | 0.05 | 5.53 |
| 1,000 | 0.08 | 5.39 | 0.11 | 0.03 | 0.09 | 5.90 |
| 10,000 | 0.14 | 122.95 | 0.28 | 0.06 | 0.43 | 123.85 |

With a repeated query the embedding comes from the cache, so `semantic` drops further.


## hash (`hashing-fallback`)

Cold start (import + load + first encode, new process): **0.10 s**

| Items | Index items/s | Configuration | P50 | P95 | Hit@5 |
|---:|---:|---|---:|---:|---:|
| 100 | 2,965 | semantic only | 0.91 | 1.00 | 16/20 |
| 100 | 2,965 | semantic + keyword + filters | 1.03 | 1.14 | 20/20 |
| 100 | 2,965 | hybrid + entity links | 1.05 | 1.29 | 20/20 |
| 1,000 | 2,974 | semantic only | 0.97 | 1.10 | 16/20 |
| 1,000 | 2,974 | semantic + keyword + filters | 1.12 | 2.15 | 20/20 |
| 1,000 | 2,974 | hybrid + entity links | 1.17 | 1.73 | 20/20 |
| 10,000 | 2,979 | semantic only | 1.51 | 2.91 | 16/20 |
| 10,000 | 2,979 | semantic + keyword + filters | 1.78 | 6.58 | 20/20 |
| 10,000 | 2,979 | hybrid + entity links | 1.78 | 7.92 | 20/20 |

Where the time goes (median ms per stage, full hybrid search):

| Items | parse | semantic | keyword | entity | fuse | total |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 0.07 | 0.85 | 0.07 | 0.03 | 0.04 | 1.05 |
| 1,000 | 0.07 | 0.93 | 0.08 | 0.03 | 0.04 | 1.17 |
| 10,000 | 0.08 | 1.41 | 0.13 | 0.04 | 0.05 | 1.78 |

With a repeated query the embedding comes from the cache, so `semantic` drops further.

