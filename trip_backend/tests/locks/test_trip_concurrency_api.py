import threading

from fastapi.testclient import TestClient

import main


def test_concurrent_join_same_invite_multiple_users(client, auth_headers):
    """Інвайт-токен багаторазовий: два різні користувачі можуть приєднатися одночасно."""
    org = auth_headers("org_join")
    trip = client.post("/trips/", json={"title": "Трек"}, headers=org).json()
    token = client.get(f"/trips/{trip['id']}/invite", headers=org).json()["invite_token"]
    u1 = auth_headers("join_one")
    u2 = auth_headers("join_two")

    results = {}
    barrier = threading.Barrier(2)

    def try_join(headers, key):
        with TestClient(main.app) as c:
            barrier.wait(timeout=5)
            results[key] = c.post(f"/trips/invite/{token}", headers=headers).status_code

    t1 = threading.Thread(target=try_join, args=(u1, "u1"))
    t2 = threading.Thread(target=try_join, args=(u2, "u2"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert sorted(results.values()) == [200, 200]