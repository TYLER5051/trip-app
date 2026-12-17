"""
Валідація PATCH /trips/{id} (регресія п.3 аудиту):
  - назва коротша за 3 символи або довша за 100 → 422;
  - пробільна назва → 422 (str_strip_whitespace);
  - коректна назва застосовується (з тримінгом пробілів),
    дати патчаться незалежно від назви.
"""


from tests.helpers import setup_full_trip


def create_trip(client, headers, title):
    r = client.post("/trips/", json={"title": title}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_update_trip_response_fresh_after_commit(client, auth_headers):
    """Регресія expire_on_commit=False: PATCH title/дати віддає оновлене
    значення + не втрачає завантажені зв'язки (owner/participants)."""
    data = setup_full_trip(client, auth_headers)
    trip_id, org = data["trip_id"], data["org"]

    r = client.patch(f"/trips/{trip_id}", json={"title": "Гори-2026"}, headers=org)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Гори-2026", body
    assert body["owner"] is not None, "owner не мав загубитися після commit"


def test_patch_title_too_short_rejected(client, auth_headers):
    org = auth_headers("title_short")
    trip = create_trip(client, org, "Похід")

    r = client.patch(f"/trips/{trip['id']}", json={"title": "аб"}, headers=org)
    assert r.status_code == 422


def test_patch_title_too_long_rejected(client, auth_headers):
    org = auth_headers("title_long")
    trip = create_trip(client, org, "Похід")

    r = client.patch(f"/trips/{trip['id']}", json={"title": "л" * 101}, headers=org)
    assert r.status_code == 422


def test_patch_title_whitespace_only_rejected(client, auth_headers):
    org = auth_headers("title_blank")
    trip = create_trip(client, org, "Похід")

    r = client.patch(f"/trips/{trip['id']}", json={"title": "   "}, headers=org)
    assert r.status_code == 422


def test_patch_title_valid_is_trimmed_and_applied(client, auth_headers):
    org = auth_headers("title_ok")
    trip = create_trip(client, org, "Похід")

    r = client.patch(f"/trips/{trip['id']}", json={"title": "   Великий похід   "}, headers=org)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Великий похід"

    r = client.patch(f"/trips/{trip['id']}", json={"title": "private-title\x00marker"}, headers=org)
    assert r.status_code == 422
    error, = r.json()["detail"]
    assert set(error) == {"loc", "type", "msg"}
    assert error["loc"] == ["body", "title"]
    assert error["type"] == "value_error"
    assert "private-title" not in r.text


def test_patch_title_alongside_dates(client, auth_headers):
    org = auth_headers("title_dates")
    trip = create_trip(client, org, "Похід")

    r = client.patch(
        f"/trips/{trip['id']}",
        json={"title": "Нова назва", "start_date": "2026-07-01"},
        headers=org,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Нова назва"
    assert body["start_date"] == "2026-07-01"