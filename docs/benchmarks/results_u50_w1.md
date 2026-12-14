Products: 50000. Load: 50 concurrent users, 30s each, closed loop, random selective substring terms. 1 uvicorn worker(s); locust and PostgreSQL on the same machine.

| Index | Requests/s | p50 (ms) | p95 (ms) | p99 (ms) | Requests | Failures |
|---|---:|---:|---:|---:|---:|---:|
| none (seq scan) | 332.6 | 140 | 210 | 280 | 9823 | 0 |
| pg_trgm GIN | 325.3 | 140 | 250 | 330 | 9588 | 0 |
