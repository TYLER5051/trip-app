def create_trip(client, headers, title="Похід"):
    r = client.post("/trips/", json={"title": title}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def join_trip(client, trip_id, who_headers, org_headers):
    token = client.get(f"/trips/{trip_id}/invite", headers=org_headers).json()["invite_token"]
    r = client.post(f"/trips/invite/{token}", headers=who_headers)
    assert r.status_code == 200, r.text


def trip_detail(client, trip_id, headers):
    r = client.get(f"/trips/{trip_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def owner_id(client, trip_id, headers):
    return trip_detail(client, trip_id, headers)["owner"]["id"]


def user_id_of(client, trip_id, username, headers):
    d = trip_detail(client, trip_id, headers)
    return next(u["id"] for u in d["participants"] if u["username"] == username)


def make_two_user_trip(client, auth_headers, org="org_t", user="user_t"):
    """Створює поїздку «організатор + учасник», повертає їх заголовки та id."""
    org_h = auth_headers(org)
    user_h = auth_headers(user)
    trip = create_trip(client, org_h)
    join_trip(client, trip["id"], user_h, org_h)
    oid = owner_id(client, trip["id"], org_h)
    uid = user_id_of(client, trip["id"], user, org_h)
    return org_h, user_h, trip, oid, uid


def setup_full_trip(client, auth_headers):
    """Поїздка з учасником, 2 категоріями, взяттям речі. Повертає dict id."""
    org = auth_headers("org_p2")
    part = auth_headers("part_p2")

    r = client.post("/trips/", json={"title": "Гори"}, headers=org)
    assert r.status_code == 200, r.text
    trip_id = r.json()["id"]

    token = client.get(f"/trips/{trip_id}/invite", headers=org).json()["invite_token"]
    r = client.post(f"/trips/invite/{token}", headers=part)
    assert r.status_code == 200, r.text

    cat1 = client.post(f"/trips/{trip_id}/categories/", json={"name": "Спорядження"}, headers=org).json()
    cat2 = client.post(f"/trips/{trip_id}/categories/", json={"name": "Харчі"}, headers=org).json()

    item1 = client.post("/items/", json={
        "name": "Намет", "trip_id": trip_id, "category_id": cat1["id"], "quantity": 2
    }, headers=org).json()
    item2 = client.post("/items/", json={
        "name": "Крупа", "trip_id": trip_id, "category_id": cat2["id"], "quantity": 3
    }, headers=part).json()

    r = client.post(f"/items/{item1['id']}/assign", json={"quantity": 1}, headers=part)
    assert r.status_code == 200, r.text

    return {
        "org": org,
        "part": part,
        "trip_id": trip_id,
        "cat_ids": [cat1["id"], cat2["id"]],
        "item_ids": [item1["id"], item2["id"]],
    }