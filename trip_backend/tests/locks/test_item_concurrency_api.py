import threading

from fastapi.testclient import TestClient

import main
from tests.items.helpers import create_item, setup_hardening_trip as setup_trip

def test_concurrent_assign_single_slot_single_winner(client, auth_headers):
    trip_id, cat1, cat2, org, u1, u2 = setup_trip(client, auth_headers)
    item = create_item(client, org, trip_id, cat1, "Палатка", quantity=1)

    results = {}
    barrier = threading.Barrier(2)

    def try_assign(headers, key):
        with TestClient(main.app) as c:
            barrier.wait(timeout=5)
            results[key] = c.post(f"/items/{item['id']}/assign", headers=headers).status_code

    t1 = threading.Thread(target=try_assign, args=(u1, "u1"))
    t2 = threading.Thread(target=try_assign, args=(u2, "u2"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert sorted(results.values()) == [200, 400]


def test_concurrent_quantity_update_vs_assign_invariant(client, auth_headers):
    """Інваріант «розібрано <= quantity» не ламається при одночасних
    update_item(quantity) та assign_item: with_for_update серіалізує обидва
    запити на рядку речі, тож рівно один переможе, інший отримає 400,
    а в кінцевому стані сума призначень не перевищує quantity."""
    trip_id, cat1, cat2, org, u1, u2 = setup_trip(client, auth_headers)
    item = create_item(client, org, trip_id, cat1, "Каремат", quantity=5)

    results = {}
    barrier = threading.Barrier(2)

    def try_patch_quantity():
        with TestClient(main.app) as c:
            barrier.wait(timeout=5)
            results["patch"] = c.patch(
                f"/items/{item['id']}",
                json={"quantity": 1},
                headers=org,
            ).status_code

    def try_assign():
        with TestClient(main.app) as c:
            barrier.wait(timeout=5)
            results["assign"] = c.post(
                f"/items/{item['id']}/assign",
                json={"quantity": 5},
                headers=u1,
            ).status_code

    t1 = threading.Thread(target=try_patch_quantity)
    t2 = threading.Thread(target=try_assign)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    # quantity=1 і assign=5 несумісні: хто першим став на лок — виграє (200),
    # другий обов'язково відхиляється (400). Обидва успішними бути не можуть.
    assert {results["patch"], results["assign"]} == {200, 400}

    # Пост-перевірка збереженого стану: quantity >= суми призначень.
    items_data = client.get(f"/trips/{trip_id}/items/?limit=100", headers=org).json()["items"]
    fresh = next(i for i in items_data if i["id"] == item["id"])
    assigned = sum(a["quantity"] for a in fresh["assignments"])
    assert fresh["quantity"] >= assigned
    fresh = next(i for i in items_data if i["id"] == item["id"])
    assigned = sum(a["quantity"] for a in fresh["assignments"])
    assert fresh["quantity"] >= assigned

def test_concurrent_delete_vs_assign_consistency(client, auth_headers):
    """Рядковий лок (FOR UPDATE) серіалізує delete/assign:
    - якщо першим устигає delete  -> assign отримує 404 (річ уже немає);
    - якщо першим устигає assign  -> delete успішно видаляє річ, а в історію
      записуються item_unassigned (за кожного учасника) та item_deleted.
    Неприпустимі ні 500, ні хибне 400 «Ви вже взяли цю річ»."""
    trip_id, cat1, cat2, org, u1, u2 = setup_trip(client, auth_headers)
    item = create_item(client, org, trip_id, cat1, "Дощовик", quantity=1)

    results = {}
    barrier = threading.Barrier(2)

    def try_delete():
        with TestClient(main.app) as c:
            barrier.wait(timeout=5)
            results["delete"] = c.delete(f"/items/{item['id']}", headers=org).status_code

    def try_assign():
        with TestClient(main.app) as c:
            barrier.wait(timeout=5)
            results["assign"] = c.post(
                f"/items/{item['id']}/assign",
                json={"quantity": 1},
                headers=u1,
            ).status_code

    t1 = threading.Thread(target=try_delete)
    t2 = threading.Thread(target=try_assign)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    d, a = results["delete"], results["assign"]
    assert d == 200, f"delete має завжди проходити (item існує): {d}"
    assert a in (200, 404), f"assign: 404 якщо річ видалено, інакше 200, отримано {a}"

    # Річ у будь-якому разі видалена
    items_data = client.get(f"/trips/{trip_id}/items/?limit=100", headers=org).json()
    assert all(i["id"] != item["id"] for i in items_data["items"])

    acts = client.get(f"/trips/{trip_id}/activities?limit=50", headers=org).json()["items"]
    deleted = [x for x in acts if x["action"] == "item_deleted"]
    assert len(deleted) == 1, acts

    if a == 200:
        # assign устиг: у історії має бути рівно один item_unassigned — від того,
        # хто видаляв, з деталями призначення (не від того, хто брав річ).
        unassigned = [x for x in acts if x["action"] == "item_unassigned"]
        assert len(unassigned) == 1, acts
        assert unassigned[0]["details"]["quantity"] == 1
        assert unassigned[0]["details"]["name"] == "Дощовик"