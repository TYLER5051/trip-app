"""
Тести профілю користувача.

  - GET /users/me без токена → 401;
  - GET /users/me повертає username та лічильники: створені поїздки,
    участь (приєднані, але не власні) та доручені речі;
  - PATCH /users/me/password: невірний старий пароль → 400, вірний → зміна;
  - GET /trips/?role=owned|joined фільтрує список поїздок для табів профілю.
"""


import jwt
import pytest
from sqlalchemy import event

import auth
from database import engine


def _user_id(client, headers):
    return client.get("/users/me", headers=headers).json()["id"]


def create_trip(client, headers, title="Похід"):
    r = client.post("/trips/", json={"title": title}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def join_by_invite(client, org_headers, guest_headers, trip_id):
    token = client.get(f"/trips/{trip_id}/invite", headers=org_headers).json()["invite_token"]
    r = client.post(f"/trips/invite/{token}", headers=guest_headers)
    assert r.status_code == 200, r.text


def get_me(client, headers=None):
    r = client.get("/users/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_me_requires_auth(client):
    assert client.get("/users/me").status_code == 401


def test_me_returns_username_and_zero_counts(client, auth_headers):
    headers = auth_headers("traveller")
    data = get_me(client, headers)

    assert data["username"] == "traveller"
    assert data["owned_trips_count"] == 0
    assert data["participating_trips_count"] == 0
    assert data["assigned_items_count"] == 0
    assert data["total_items_count"] == 0
    assert data["packed_items_count"] == 0


def test_me_counts_owned_and_participating(client, auth_headers):
    org = auth_headers("org")
    guest = auth_headers("guest")

    create_trip(client, org, "Моя поїздка 1")
    create_trip(client, org, "Моя поїздка 2")
    guest_trip = create_trip(client, guest, "Чужа поїздка")
    join_by_invite(client, guest, org, guest_trip["id"])

    data = get_me(client, org)
    assert data["owned_trips_count"] == 2
    assert data["participating_trips_count"] == 1
    assert data["assigned_items_count"] == 0


def test_me_counts_assigned_items(client, auth_headers):
    org = auth_headers("org")
    trip = create_trip(client, org)

    cat = client.post(
        f"/trips/{trip['id']}/categories/", json={"name": "Спорядження"}, headers=org
    )
    assert cat.status_code == 200, cat.text

    item = client.post(
        "/items/",
        json={"name": "Палатка", "quantity": 2, "trip_id": trip["id"], "category_id": cat.json()["id"]},
        headers=org,
    )
    assert item.status_code == 200, item.text

    assert client.post(f"/items/{item.json()['id']}/assign", headers=org).status_code == 200

    data = get_me(client, org)
    assert data["assigned_items_count"] == 1


def test_me_change_password(client, auth_headers):
    old_password = " old pass " + "ї" * 117 + " "
    new_password = " new pass " + "ї" * 117 + " "
    headers = auth_headers("traveller", password=old_password)

    r = client.patch(
        "/users/me/password",
        json={"old_password": old_password + " ", "new_password": new_password},
        headers=headers,
    )
    assert r.status_code == 422
    assert [(error["loc"], error["type"]) for error in r.json()["detail"]] == [
        (["body", "old_password"], "string_too_long")
    ]

    r = client.patch(
        "/users/me/password",
        json={"old_password": old_password.strip(), "new_password": new_password},
        headers=headers,
    )
    assert r.status_code == 400

    r = client.patch(
        "/users/me/password",
        json={"old_password": old_password, "new_password": new_password},
        headers=headers,
    )
    assert r.status_code == 200
    new_token = r.json()["access_token"]
    assert new_token  # бекенд повертає свіжий токен (token_version інкрементовано)

    # Інвалідація всіх старих сесій: старий токен більше не дійсний.
    old_headers = {"Authorization": headers["Authorization"]}
    assert client.get("/users/me", headers=old_headers).status_code == 401

    # Новий токен із відповіді на зміну пароля — дійсний.
    fresh_headers = {"Authorization": f"Bearer {new_token}"}
    assert client.get("/users/me", headers=fresh_headers).status_code == 200

    # Старий пароль більше не працює, новий — працює.
    assert client.post(
        "/login", data={"username": "traveller", "password": old_password}
    ).status_code == 401
    assert client.post(
        "/login", data={"username": "traveller", "password": new_password.strip()}
    ).status_code == 401
    assert client.post(
        "/login", data={"username": "traveller", "password": new_password}
    ).status_code == 200


@pytest.mark.parametrize(
    ("new_password", "error_type"), [("a" * 7, "string_too_short"), ("ї" * 129, "string_too_long")],
    ids=["7-characters", "129-characters"],
)
def test_me_change_password_rejects_new_password_outside_length_limits(client, auth_headers, new_password, error_type):
    headers = auth_headers("traveller")
    r = client.patch(
        "/users/me/password",
        json={"old_password": "password123", "new_password": new_password},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert [(error["loc"], error["type"]) for error in r.json()["detail"]] == [
        (["body", "new_password"], error_type)
    ]


def test_trips_role_filter(client, auth_headers):
    org = auth_headers("org")
    guest = auth_headers("guest")

    owned = [create_trip(client, org, f"Власна {i}") for i in (1, 2)]
    guest_trip = create_trip(client, guest, "Чужа")
    join_by_invite(client, guest, org, guest_trip["id"])

    res = client.get("/trips/", headers=org, params={"role": "owned"}).json()
    assert res["total"] == 2
    assert sorted(t["id"] for t in res["items"]) == sorted(t["id"] for t in owned)

    res = client.get("/trips/", headers=org, params={"role": "joined"}).json()
    assert res["total"] == 1
    assert [t["id"] for t in res["items"]] == [guest_trip["id"]]

    assert client.get("/trips/", headers=org, params={"role": "admin"}).status_code == 422

def _patch_me(client, headers, **payload):
    return client.patch("/users/me", json=payload, headers=headers)


def test_me_patch_requires_auth(client):
    assert client.patch("/users/me", json={}).status_code == 401


def _add_category_item(client, headers, trip_id, name, assign_headers=None, *, quantity=1):
    # Категорія «Спорядження» унікальна в межах поїздки (trip_id, name);
    # перевикористовуємо наявну, щоб можна було додати кілька речей в одну поїздку.
    cats = client.get(f"/trips/{trip_id}/categories/", headers=headers).json()
    cat = next((c for c in cats if c["name"] == "Спорядження"), None)
    if cat is None:
        r = client.post(
            f"/trips/{trip_id}/categories/", json={"name": "Спорядження"}, headers=headers
        )
        assert r.status_code == 200, r.text
        cat = r.json()
    item = client.post(
        "/items/",
        json={"name": name, "trip_id": trip_id, "category_id": cat["id"], "quantity": quantity},
        headers=headers,
    )
    assert item.status_code == 200, item.text
    if assign_headers is not None:
        r = client.post(f"/items/{item.json()['id']}/assign", headers=assign_headers)
        assert r.status_code == 200, r.text
    return item.json()


def test_me_packing_stats_aggregate(client, auth_headers):
    org = auth_headers("org")
    guest = auth_headers("guest")
    helper = auth_headers("helper")

    owned = create_trip(client, org, "Власна")
    guest_trip = create_trip(client, guest, "Гостьова")
    join_by_invite(client, guest, org, guest_trip["id"])
    join_by_invite(client, guest, helper, guest_trip["id"])

    # Власна поїздка: 2 речі — одна взята оргом, одна вільна.
    _add_category_item(client, org, owned["id"], "Палатка")
    _add_category_item(client, org, owned["id"], "Плитка", assign_headers=org)

    # Гостьова поїздка: одна спільна річ та одна, взята лише helper.
    shared = _add_category_item(client, guest, guest_trip["id"], "Каремат", assign_headers=helper, quantity=3)
    r = client.post(f"/items/{shared['id']}/assign", json={"quantity": 2}, headers=org)
    assert r.status_code == 200, r.text
    _add_category_item(client, guest, guest_trip["id"], "Рюкзак", assign_headers=helper)

    data = get_me(client, org)
    # total = всі речі в поїздках (власні + приєднані).
    assert data["total_items_count"] == 4
    # packed = речі з БУДЬ-ЯКИМ призначенням (навіть чужим).
    assert data["packed_items_count"] == 3
    # призначені саме оргу — окрема метрика.
    assert data["assigned_items_count"] == 2


def get_assigned_items(client, headers):
    r = client.get("/users/me/assigned-items", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_assigned_items_requires_auth(client):
    assert client.get("/users/me/assigned-items").status_code == 401


def test_assigned_items_empty_for_new_user(client, auth_headers):
    headers = auth_headers("traveller")
    assert get_assigned_items(client, headers) == {"items": [], "total": 0}


def test_assigned_items_aggregates_across_trips(client, auth_headers):
    org = auth_headers("org")
    guest = auth_headers("guest")

    own = create_trip(client, org, "Власна поїздка")
    guest_trip = create_trip(client, guest, "Чужа поїздка")
    join_by_invite(client, guest, org, guest_trip["id"])

    own_item = _add_category_item(client, org, own["id"], "Палатка", assign_headers=org)
    guest_item = _add_category_item(client, guest, guest_trip["id"], "Каремат", assign_headers=org)

    # Річ, узята іншим учасником, і вільна річ у мій список не потрапляють.
    _add_category_item(client, guest, guest_trip["id"], "Плитка", assign_headers=guest)
    _add_category_item(client, org, own["id"], "Спальник")

    def measure(expected):
        statements = []

        def record_sql(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", record_sql)
        try:
            data = get_assigned_items(client, org)
        finally:
            event.remove(engine, "before_cursor_execute", record_sql)

        assert data["total"] == len(expected)
        assert [item["id"] for item in data["items"]] == [item["id"] for item, _, _ in expected]
        for actual, (item, trip, author) in zip(data["items"], expected):
            assert actual["trip"] == {"id": trip["id"], "title": trip["title"]}
            assert actual["name"] == item["name"]
            assert actual["quantity"] == item["quantity"]
            assert actual["category"] == item["category"]
            assert actual["category"]["created_by"]["username"] == author
            assert [(a["user"]["username"], a["quantity"]) for a in actual["assignments"]] == [("org", 1)]
        return len(statements)

    expected = [(own_item, own, "org"), (guest_item, guest_trip, "guest")]
    small = measure(expected)
    for index in range(3):
        username = f"category_author_{index}"
        author = auth_headers(username)
        trip = create_trip(client, author, f"Поїздка {index}")
        join_by_invite(client, author, org, trip["id"])
        item = _add_category_item(client, author, trip["id"], f"Річ {index}", assign_headers=org)
        expected.append((item, trip, username))

    large = measure(expected)
    assert 0 < small == large, f"GET /users/me/assigned-items SQL: 2 items = {small}; 5 items = {large}"


def test_assigned_items_removed_after_unassign(client, auth_headers):
    org = auth_headers("org")
    trip = create_trip(client, org)
    item = _add_category_item(client, org, trip["id"], "Палатка", assign_headers=org)

    assert get_assigned_items(client, org)["total"] == 1

    r = client.delete(f"/items/{item['id']}/assign", headers=org)
    assert r.status_code == 200, r.text
    assert get_assigned_items(client, org) == {"items": [], "total": 0}


def test_me_packing_stats_excludes_foreign_trips(client, auth_headers):
    org = auth_headers("org")
    foreign = auth_headers("foreign")
    foreign_trip = create_trip(client, foreign, "Чужа мені")
    _add_category_item(client, foreign, foreign_trip["id"], "Своя річ", assign_headers=foreign)

    data = get_me(client, org)
    assert data["total_items_count"] == 0
    assert data["packed_items_count"] == 0
    assert data["assigned_items_count"] == 0


def test_me_change_username_issues_new_token(client, auth_headers):
    headers = auth_headers("old_username")
    r = _patch_me(client, headers, username="new_username", current_password="password123")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["username"] == "new_username"
    assert "access_token" in data

    # Новий токен коректний і містить оновлений username та збережений token_version.
    payload = jwt.decode(data["access_token"], auth.SECRET_KEY, algorithms=[auth.ALGORITHM])
    assert payload["sub"] == str(_user_id(client, headers))
    assert payload["ver"] == 1
    assert payload["username"] == "new_username"

    # Новий токен працює. Старий також лишається валідним:
    # sub=user.id не змінився, ver не інкрементувався — тому користувача
    # зміна username НЕ «розлогінює» (це бажана поведінка).
    new_headers = {"Authorization": f"Bearer {data['access_token']}"}
    assert client.get("/users/me", headers=new_headers).status_code == 200
    assert client.get("/users/me", headers=headers).status_code == 200

    # Старий логін не працює, новий — працює.
    assert client.post(
        "/login", data={"username": "old_username", "password": "password123"}
    ).status_code == 401
    assert client.post(
        "/login", data={"username": "new_username", "password": "password123"}
    ).status_code == 200


def test_me_change_username_cyrillic_ok(client, auth_headers):
    headers = auth_headers("traveller")
    r = _patch_me(client, headers, username=" Олександр ", current_password="password123")
    assert r.status_code == 200, r.text
    assert get_me(client, headers)["username"] == "Олександр"


def test_me_change_username_requires_current_password(client, auth_headers):
    headers = auth_headers("traveller")
    r = _patch_me(client, headers, username="new_username")
    assert r.status_code == 400
    assert "поточний пароль" in r.json()["detail"]


def test_me_change_username_wrong_current_password(client, auth_headers):
    password = " " + "ї" * 62 + " " + "ї" * 63 + " "
    headers = auth_headers("traveller", password=password)
    r = _patch_me(client, headers, username="new_username", current_password=password + " ")
    assert r.status_code == 422
    assert [(error["loc"], error["type"]) for error in r.json()["detail"]] == [
        (["body", "current_password"], "string_too_long")
    ]

    r = _patch_me(client, headers, username="new_username", current_password=password.strip())
    assert r.status_code == 400
    assert r.json()["detail"] == "Невірний поточний пароль"

    r = _patch_me(client, headers, username="new_username", current_password=password)
    assert r.status_code == 200, r.text
    assert r.json()["username"] == "new_username"


def test_me_change_username_too_short_rejected(client, auth_headers):
    headers = auth_headers("traveller")
    r = _patch_me(client, headers, username="ab", current_password="password123")
    assert r.status_code == 422


def test_me_change_username_invalid_chars_rejected(client, auth_headers):
    headers = auth_headers("traveller")
    # Пробіл усередині заборонений.
    assert _patch_me(client, headers, username="new user", current_password="password123").status_code == 422
    # Символ @ заборонений.
    assert _patch_me(client, headers, username="nov@y", current_password="password123").status_code == 422
    # Дефіс та підкреслення — дозволені.
    assert _patch_me(client, headers, username="new_-login", current_password="password123").status_code == 200


def test_me_change_username_conflict(client, auth_headers):
    auth_headers("first")
    headers = auth_headers("second")
    r = _patch_me(client, headers, username="first", current_password="password123")
    assert r.status_code == 400
    assert r.json()["detail"] == "Користувач із таким ім'ям вже існує"


def test_me_update_avatar_color(client, auth_headers):
    headers = auth_headers("traveller")
    r = _patch_me(client, headers, avatar_color=" #42b883 ")
    assert r.status_code == 200, r.text

    me = get_me(client, headers)
    assert me["avatar_color"] == "#42b883"


def test_me_invalid_avatar_color_rejected(client, auth_headers):
    headers = auth_headers("traveller")
    r = _patch_me(client, headers, avatar_color="blue")
    assert r.status_code == 422


def test_me_empty_patch_is_noop(client, auth_headers):
    headers = auth_headers("traveller")
    assert _patch_me(client, headers).status_code == 200
    me = get_me(client, headers)
    assert me["username"] == "traveller"
    assert me["avatar_color"] is None


def test_avatar_color_exposed_in_trip_user_responses(client, auth_headers):
    # Колір аватара потрапляє у відповіді, де користувач виступає
    # як owner або participant (UserResponse), щоб фронтенд міг його рендерити.
    org = auth_headers("org")
    guest = auth_headers("guest")

    _patch_me(client, org, avatar_color="#e74c3c")
    trip = create_trip(client, org, "Поїздка з кольором")
    join_by_invite(client, org, guest, trip["id"])

    trip = client.get(f"/trips/{trip['id']}", headers=org).json()
    assert trip["owner"]["avatar_color"] == "#e74c3c"
    assert "avatar_color" in trip["owner"]

    guest_avatar = next(
        p["avatar_color"] for p in trip["participants"] if p["username"] == "guest"
    )
    assert guest_avatar is None