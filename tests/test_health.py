def test_health_in_process(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_checkout_happy_path(client, make_user, make_product, add_to_cart):
    user, headers = make_user()
    product = make_product(inventory=3, price=12.5)
    add_to_cart(user, product, 2)
    r = client.post("/api/orders/checkout", headers=headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "created" and body["total_cents"] == 2500
    assert client.get(f"/api/products/{product.id}").json()["inventory"] == 1
