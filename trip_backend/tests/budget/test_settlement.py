"""API-тести підтвердження розрахунків."""
import uuid
from decimal import Decimal

from tests.budget.helpers import add_contribution, add_expense, dec, finance_version, overview, settlement, transactions, confirm, reverse_tx, delete_account, three_user_trip
from tests.helpers import join_trip, make_two_user_trip, user_id_of


def test_settlement_exceeds_recommendation_400(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ex", "user_ex")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Оренда", "300.00",
                [{"user_id": oid, "amount": "150.00"}, {"user_id": uid, "amount": "150.00"}],
                paid_from_pool=False, paid_by_user_id=oid)

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    # рекомендований payout орг = 200; спроба взяти більше → 400
    r = confirm(client, trip["id"], org, "bank_payout", None, oid, "200.01", version)
    assert r.status_code == 400, r.text
    # рекомендований repayment = 50; більше → 400
    r = confirm(client, trip["id"], org, "repayment", uid, oid, "50.01", version)
    assert r.status_code == 400, r.text



def test_settlement_same_key_different_params_409(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_sk", "user_sk")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    key = str(uuid.uuid4())

    r1 = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", version, key=key)
    assert r1.status_code == 200, r1.text

    r2 = confirm(client, trip["id"], org, "bank_payout", None, uid, "5.00", version, key=key)
    assert r2.status_code == 409, r2.text
    assert "Ключ ідемпотентності" in r2.json()["detail"]
    assert len(transactions(client, trip["id"], org)) == 1



def test_settlement_with_former_participant(client, auth_headers):
    """Колишній учасник (після leave) залишається учасником розрахунку."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_fm", "user_fm")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    # user виходить із поїздки — стає «колишнім»
    r = client.delete(f"/trips/{trip['id']}/leave", headers=user)
    assert r.status_code == 200, r.text

    st = settlement(client, trip["id"], org)
    payout_user = next(p for p in st["bank_payouts"] if p["user"]["id"] == uid)
    assert payout_user["is_former"] is True

    # організатор виплачує колишньому учаснику
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text

    ov = overview(client, trip["id"], org)
    part = next(p for p in ov["participants"] if p["user"]["id"] == uid)
    assert part["is_former"] is True
    assert dec(part["net"]) == dec("0.00")
    assert dec(overview(client, trip["id"], org)["bank_balance"]) == dec("50.00")



def test_finance_version_bump_semantics(client, auth_headers):
    """finance_version: +1 при кожній успішній зміні, без змін при
    повторних або відхилених операціях."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_fv", "user_fv")
    assert finance_version(trip["id"]) == 1

    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])
    v = finance_version(trip["id"])
    assert v == 4  # 1 + 2 внески + 1 витрата

    st = settlement(client, trip["id"], org)
    assert st["finance_version"] == v

    key = str(uuid.uuid4())
    # відхилена операція (застаріла версія) — версія не змінюється
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", 1, key=key)
    assert r.status_code == 409, r.text
    assert finance_version(trip["id"]) == v

    # успішне підтвердження — +1
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", v, key=key)
    assert r.status_code == 200, r.text
    v1 = finance_version(trip["id"])
    assert v1 == v + 1

    # повторний запит з тим самим ключем — без зміни версії
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", v, key=key)
    assert r.status_code == 200, r.text
    assert finance_version(trip["id"]) == v1

    # reversal — +1
    st = settlement(client, trip["id"], org)
    rrv = reverse_tx(client, trip["id"], org, r.json()["id"], st["finance_version"])
    assert rrv.status_code == 200, rrv.text
    v2 = finance_version(trip["id"])
    assert v2 == v1 + 1

    # повторне скасування — без зміни версії
    rrv2 = reverse_tx(client, trip["id"], org, r.json()["id"], v1)
    assert rrv2.status_code == 200, rrv2.text
    assert finance_version(trip["id"]) == v2


def test_settlement_idempotent_replay(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ip", "user_ip")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    key = str(uuid.uuid4())

    r1 = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", version, key=key)
    assert r1.status_code == 200, r1.text
    v_after_first = finance_version(trip["id"])
    assert v_after_first == version + 1

    # повторний запит з тим самим ключем → той самий id, без нової транзакції
    r2 = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", version, key=key)
    assert r2.status_code == 200, r2.text
    assert r2.json()["id"] == r1.json()["id"]
    assert len(transactions(client, trip["id"], org)) == 1
    assert finance_version(trip["id"]) == v_after_first



def test_settlement_in_archived_trip(client, auth_headers):
    """В архівованій поїздці розрахунки (підтвердження і скасування) дозволені."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ar", "user_ar")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    assert client.post(f"/trips/{trip['id']}/archive", headers=org).status_code == 200

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text
    assert r.json()["trip_id"] == trip["id"]
    assert r.json()["type"] == "bank_payout"

    v = settlement(client, trip["id"], org)["finance_version"]
    rrv = reverse_tx(client, trip["id"], org, r.json()["id"], v)
    assert rrv.status_code == 200, rrv.text


# ===========================================================================
# 3. POST /transactions/{id}/reversal
# ===========================================================================


def test_full_bank_payouts_zero_everything(client, auth_headers):
    """bank_payout повністю закриває зобов'язання: bank=0, усі net=0."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_fb", "user_fb")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    assert st["transfers"] == []
    assert {p["user"]["id"]: dec(p["amount"]) for p in st["bank_payouts"]} == {oid: dec("50.00"), uid: dec("50.00")}

    for uid_, amt in ((oid, "50.00"), (uid, "50.00")):
        r = confirm(client, trip["id"], org, "bank_payout", None, uid_, amt, st["finance_version"])
        assert r.status_code == 200, r.text
        st = settlement(client, trip["id"], org)

    ov = overview(client, trip["id"], org)
    assert dec(ov["bank_balance"]) == dec("0.00")
    assert all(dec(p["net"]) == dec("0.00") for p in ov["participants"])
    assert len(transactions(client, trip["id"], org)) == 2



def test_repayment_debtor_cannot_confirm(client, auth_headers):
    """Боржник не може підтвердити власне погашення (лише організатор/отримувач)."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_dt", "user_dt")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Оренда", "300.00",
                [{"user_id": oid, "amount": "150.00"}, {"user_id": uid, "amount": "150.00"}],
                paid_from_pool=False, paid_by_user_id=oid)

    st = settlement(client, trip["id"], org)
    # user — боржник (from_user), підтверджує власний платіж → 403
    r = confirm(client, trip["id"], user, "repayment", uid, oid, "50.00", st["finance_version"])
    assert r.status_code == 403, r.text

    # отримувач (організатор) підтверджує цей самий платіж → 200
    r = confirm(client, trip["id"], org, "repayment", uid, oid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text



def test_settlement_no_recommendation_409(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_nr", "user_nr")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Оренда", "300.00",
                [{"user_id": oid, "amount": "150.00"}, {"user_id": uid, "amount": "150.00"}],
                paid_from_pool=False, paid_by_user_id=oid)

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]

    # зворотний напрямок repayment (не рекомендований) → 409
    r = confirm(client, trip["id"], org, "repayment", oid, uid, "50.00", version)
    assert r.status_code == 409, r.text
    assert "Рекомендований розрахунок" in r.json()["detail"]
    # bank_payout тому, кому нічого не рекомендовано → 409
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "10.00", version)
    assert r.status_code == 409, r.text
    # самому собі (схема-валідація) → 422
    r = confirm(client, trip["id"], org, "repayment", uid, uid, "10.00", version)
    assert r.status_code == 422, r.text



def test_settlement_payload_validation_422(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_vl", "user_vl")
    url = f"/trips/{trip['id']}/budget/settlements"
    version = finance_version(trip["id"])
    key = str(uuid.uuid4())

    payloads = [
        {"type": "gift", "from_user_id": None, "to_user_id": uid, "amount": "10.00",
         "expected_finance_version": version, "idempotency_key": key},
        {"type": "repayment", "from_user_id": uid, "to_user_id": oid, "amount": "0.00",
         "expected_finance_version": version, "idempotency_key": key},
        {"type": "repayment", "from_user_id": uid, "to_user_id": oid, "amount": "-5.00",
         "expected_finance_version": version, "idempotency_key": key},
        {"type": "repayment", "from_user_id": None, "to_user_id": oid, "amount": "10.00",
         "expected_finance_version": version, "idempotency_key": key},
        {"type": "bank_payout", "from_user_id": oid, "to_user_id": uid, "amount": "10.00",
         "expected_finance_version": version, "idempotency_key": key},
        {"type": "repayment", "from_user_id": oid, "to_user_id": oid, "amount": "10.00",
         "expected_finance_version": version, "idempotency_key": key},
        {"type": "bank_payout", "from_user_id": None, "to_user_id": oid, "amount": "10.00",
         "expected_finance_version": version, "idempotency_key": "not-a-uuid"},
        {"type": "bank_payout", "from_user_id": None, "to_user_id": oid, "amount": "10.00",
         "expected_finance_version": 0, "idempotency_key": key},
    ]
    for payload in payloads:
        r = client.post(url, json=payload, headers=org)
        assert r.status_code == 422, (payload, r.text)



def test_partial_payout_updates_recommendation(client, auth_headers):
    org, user, _, trip, oid, uid = three_user_trip(client, auth_headers, "org_pp", "user_pp", "debtor_pp")
    tid = trip["id"]
    debtor_id = user_id_of(client, tid, "debtor_pp", org)
    add_contribution(client, tid, "50.01", org)
    add_contribution(client, tid, "49.99", user)
    add_expense(client, tid, user, "Оренда", "40.00", [{"user_id": debtor_id, "amount": "40.00"}],
                paid_from_pool=False, paid_by_user_id=uid)

    st = settlement(client, tid, org)
    assert dec(st["bank_balance"]) == dec("100.00")
    initial_transfers = st["transfers"]
    assert [(t["from_user"]["id"], t["to_user"]["id"], dec(t["amount"])) for t in initial_transfers] == [
        (debtor_id, uid, dec("40.00")),
    ]

    steps = [
        ([(oid, "50.01"), (uid, "49.99")], "10.01", "89.99"),
        ([(oid, "40.00"), (uid, "49.99")], "40.00", "49.99"),
        ([(uid, "49.99")], "49.99", "0.00"),
    ]
    for expected, amount, remaining in steps:
        assert [(p["user"]["id"], dec(p["amount"])) for p in st["bank_payouts"]] == [
            (user_id, dec(value)) for user_id, value in expected
        ]
        version = st["finance_version"]
        r = confirm(client, tid, org, "bank_payout", None, expected[0][0], amount, version)
        assert r.status_code == 200, r.text
        st = settlement(client, tid, org)
        assert st["finance_version"] == version + 1
        assert dec(st["bank_balance"]) == dec(remaining)
        assert st["transfers"] == initial_transfers

    assert st["bank_payouts"] == []


# ===========================================================================
# 2. POST /settlements — протокол
# ===========================================================================


def test_settlement_permissions(client, auth_headers):
    org_h, user_h, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_pe", "user_pe")
    outsider = auth_headers("outsider_pe")
    third = auth_headers("third_pe")
    join_trip(client, trip["id"], third, org_h)

    add_contribution(client, trip["id"], "100.00", org_h)
    add_contribution(client, trip["id"], "100.00", user_h)
    add_expense(client, trip["id"], org_h, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])
    st = settlement(client, trip["id"], org_h)
    version = st["finance_version"]

    # сторонній не є учасником → 403
    r = confirm(client, trip["id"], outsider, "bank_payout", None, oid, "50.00", version)
    assert r.status_code == 403, r.text
    # третій учасник, але не отримувач → 403
    r = confirm(client, trip["id"], third, "bank_payout", None, oid, "50.00", version)
    assert r.status_code == 403, r.text
    # отримувач підтверджує власну виплату сам → 200
    r = confirm(client, trip["id"], user_h, "bank_payout", None, uid, "50.00", version)
    assert r.status_code == 200, r.text
    st = settlement(client, trip["id"], org_h)
    # організатор підтверджує виплату іншому отримувачу → 200
    r = confirm(client, trip["id"], org_h, "bank_payout", None, oid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text



def test_settlement_stale_version_409(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_sv", "user_sv")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    expense = add_expense(client, trip["id"], org, "Обід", "100.00",
                          [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    stale_version = st["finance_version"]

    r = client.patch(f"/trips/{trip['id']}/budget/expenses/{expense['id']}", json={
        "shares": [{"user_id": oid, "amount": "40.01"}, {"user_id": uid, "amount": "59.99"}],
    }, headers=org)
    assert r.status_code == 200, r.text
    fresh = settlement(client, trip["id"], org)
    assert fresh["finance_version"] == stale_version + 1
    assert fresh["bank_balance"] == st["bank_balance"]
    assert [(p["user"]["id"], dec(p["amount"])) for p in fresh["bank_payouts"]] == [
        (oid, dec("59.99")), (uid, dec("40.01")),
    ]

    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", stale_version)
    assert r.status_code == 409, r.text
    assert "Фінансові дані змінилися" in r.json()["detail"]
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "40.02", fresh["finance_version"])
    assert r.status_code == 400, r.text
    # жодної транзакції не створено, версія не змінилась після відхилення
    assert len(transactions(client, trip["id"], org)) == 0
    assert finance_version(trip["id"]) == stale_version + 1



def test_settlement_with_deleted_user(client, auth_headers):
    """Після soft delete учасника організатор може виплатити йому банк."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_dl", "user_dl")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    assert delete_account(client, user).status_code == 200

    st = settlement(client, trip["id"], org)
    payout_user = next(p for p in st["bank_payouts"] if p["user"]["id"] == uid)
    assert payout_user["is_deleted"] is True

    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["to_user"]["id"] == uid
    assert body["to_user"]["username"].startswith("deleted_")

    tx = next(t for t in transactions(client, trip["id"], org) if t["type"] == "bank_payout")
    assert tx["to_user"]["username"].startswith("deleted_")



def test_partial_bank_payout_then_repayment(client, auth_headers):
    """Частковий bank_payout + repayment закривають зобов'язання з обох боків."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_pb", "user_pb")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Оренда", "300.00",
                [{"user_id": oid, "amount": "150.00"}, {"user_id": uid, "amount": "150.00"}],
                paid_from_pool=False, paid_by_user_id=oid)

    st = settlement(client, trip["id"], org)
    assert dec(st["bank_balance"]) == dec("200.00")
    assert {p["user"]["id"]: dec(p["amount"]) for p in st["bank_payouts"]} == {oid: dec("200.00")}
    got = [(t["from_user"]["id"], t["to_user"]["id"], dec(t["amount"])) for t in st["transfers"]]
    assert got == [(uid, oid, dec("50.00"))]

    r = confirm(client, trip["id"], org, "bank_payout", None, oid, "200.00", st["finance_version"])
    assert r.status_code == 200, r.text
    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "repayment", uid, oid, "20.01", st["finance_version"])
    assert r.status_code == 200, r.text
    st = settlement(client, trip["id"], org)
    assert st["bank_payouts"] == []
    assert [(t["from_user"]["id"], t["to_user"]["id"], dec(t["amount"])) for t in st["transfers"]] == [
        (uid, oid, dec("29.99")),
    ]
    r = confirm(client, trip["id"], org, "repayment", uid, oid, "29.99", st["finance_version"])
    assert r.status_code == 200, r.text

    ov = overview(client, trip["id"], org)
    assert dec(ov["bank_balance"]) == dec("0.00")
    assert all(dec(p["net"]) == dec("0.00") for p in ov["participants"])



def test_settlement_replay_after_reversal(client, auth_headers):
    """Повторний запит з тим самим idempotency_key після reversal повертає
    оригінальну транзакцію з is_reversed=True і НЕ створює нових записів."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_rp", "user_rp")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    key = str(uuid.uuid4())

    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", version, key=key)
    assert r.status_code == 200, r.text
    tx_id = r.json()["id"]

    st = settlement(client, trip["id"], org)
    rrv = reverse_tx(client, trip["id"], org, tx_id, st["finance_version"])
    assert rrv.status_code == 200, rrv.text
    count_after_reversal = len(transactions(client, trip["id"], org))
    v_after_reversal = finance_version(trip["id"])

    for stale in (version, version + 1):
        r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", stale, key=key)
        assert r.status_code == 200, r.text
        assert r.json()["id"] == tx_id
        assert r.json()["is_reversed"] is True

    assert len(transactions(client, trip["id"], org)) == count_after_reversal
    assert finance_version(trip["id"]) == v_after_reversal



