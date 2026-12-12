| Level | Users | Training runs | Requests | Throughput (req/s) | Median / p95 (ms) | Errors | CPU avg / peak | Memory used avg / peak (MB) | API / SuperLink peak (MB) | Instances | Training round (median s) | Est. cost ($/h) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| low | 2 | 0 | 220 | 1.19 | 17 / 319 | 0% | 78% / 100% | 4,000 / 4,141 | 106 / 195 | 1 (aggregator) | – | 0.0393 |
| low | 2 | 0 | 220 | 1.19 | 13 / 135 | 0% | 32% / 62% | 3,444 / 3,615 | 113 / 197 | 1 (aggregator) | – | 0.0393 |
| low | 2 | 0 | 220 | 1.2 | 3 / 124 | 0% | 34% / 67% | 3,449 / 3,540 | 177 / 1,032 | 2 (aggregator + Azure site) | – | 0.0841 |
| normal | 10 | 1 | 1,100 | 5.95 | 4 / 119 | 0% | 70% / 99% | 3,787 / 3,970 | 180 / 1,367 | 2 (aggregator + Azure site) | 19.1 | 0.0892 |
| peak | 50 | 1 | 5,497 | 29.73 | 4 / 55 | 0% | 73% / 100% | 3,959 / 4,108 | 181 / 1,490 | 2 (aggregator + Azure site) | 19.1 | 0.1149 |
| stress | 100 | 0 | 271 | 3.98 | 5,003 / 60,000 | 5.9% | 100% / 100% | 5,037 / 5,613 | 1,711 / 196 | 1 (aggregator) | – | 0.0423 |
| stress | 100 | 0 | 2,663 | 14.14 | 5,620 / 15,562 | 0% | 82% / 99% | 3,485 / 3,579 | 147 / 195 | 1 (aggregator) | – | 0.0533 |
| stress | 100 | 0 | 11,000 | 59.46 | 3 / 25 | 0% | 42% / 77% | 3,461 / 3,615 | 120 / 197 | 1 (aggregator) | – | 0.1022 |

Cost: machines at list price (Oracle A1 2 OCPU + 12 GB; Azure B2s when running; the A1 is Always Free, so the bill for it is $0) plus the requests at Cloudflare Workers Paid's $0.3 per million. Requests a day if sustained: low 102,816, low 102,816, low 103,680, normal 514,080, peak 2,568,672, stress 343,872, stress 1,221,696, stress 5,137,344 (the Workers Free plan allows 100,000).
