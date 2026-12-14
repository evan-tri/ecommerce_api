import pytest


@pytest.fixture
def catalog(make_product):
    return {
        "blue": make_product(name="Blue Widget", price=5, category="Tools"),
        "red": make_product(name="red widget pro", price=15, category="tools"),
        "pct": make_product(name="100% Cotton", price=25, category="Apparel"),
        "und": make_product(name="a_b item", price=35, category="Apparel"),
        "axb": make_product(name="axb item", price=45, category="Misc"),
    }


def names(r):
    assert r.status_code == 200, r.text
    return [p["name"] for p in r.json()]


def test_substring_case_insensitive(client, catalog):
    assert names(client.get("/api/products/search", params={"name": "WIDGET"})) == ["Blue Widget", "red widget pro"]
    assert names(client.get("/api/products/search", params={"name": "dget p"})) == ["red widget pro"]


def test_category_filter(client, catalog):
    assert names(client.get("/api/products/search", params={"category": "tools"})) == ["Blue Widget", "red widget pro"]


def test_price_range(client, catalog):
    r = client.get("/api/products/search", params={"min_price": 15, "max_price": 35})
    assert names(r) == ["red widget pro", "100% Cotton", "a_b item"]


def test_limit_offset(client, catalog):
    assert len(names(client.get("/api/products/search", params={"limit": 2}))) == 2
    assert names(client.get("/api/products/search", params={"limit": 2, "offset": 4})) == ["axb item"]
    assert names(client.get("/api/products/search", params={"limit": 2, "offset": 10})) == []


def test_like_wildcards_literal(client, catalog):
    assert names(client.get("/api/products/search", params={"name": "%"})) == ["100% Cotton"]
    assert names(client.get("/api/products/search", params={"name": "a_b"})) == ["a_b item"]


def test_search_not_shadowed_by_product_id(client, catalog):
    r = client.get("/api/products/search")
    assert r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) == 5
    assert client.get(f"/api/products/{catalog['blue'].id}").json()["name"] == "Blue Widget"
