Products: 50000. Load: 50 concurrent users, 30s each, closed loop, random selective substring terms. 4 uvicorn worker(s); locust, API and PostgreSQL on one machine.

| Index | Requests/s | p50 (ms) | p95 (ms) | p99 (ms) | Requests | Failures |
|---|---:|---:|---:|---:|---:|---:|
| none (seq scan) | 359.7 | 84 | 370 | 980 | 10583 | 0 |
| pg_trgm GIN | 850.0 | 43 | 81 | 160 | 25018 | 0 |
