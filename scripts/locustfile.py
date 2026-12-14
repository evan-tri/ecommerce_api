"""Load test for the search endpoint. Driven by scripts/bench_search.py, or by hand:

    SEARCH_TERMS_FILE=docs/benchmarks/search_terms.txt \
    locust -f scripts/locustfile.py --headless -u 50 -r 50 -t 30s --host http://localhost:8000
"""

import os
import random

from locust import HttpUser, constant, task

TERMS = [t for t in open(os.environ.get("SEARCH_TERMS_FILE", "docs/benchmarks/search_terms.txt")).read().split() if t]


class Shopper(HttpUser):
    wait_time = constant(0)  # closed loop: each user fires its next request as soon as the last returns

    @task
    def search(self):
        self.client.get("/api/products/search", params={"name": random.choice(TERMS)}, name="/api/products/search")
