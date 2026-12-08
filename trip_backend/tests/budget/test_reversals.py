"""API-тести скасування транзакцій."""
from tests.budget.helpers import add_contribution, add_expense, dec, overview, settlement, finance_version, transactions, confirm, reverse_tx
from tests.helpers import create_trip, join_trip, make_two_user_trip, user_id_of


def test_reversal_idempotent_no_duplicate(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ri", "user_ri")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    tx_id = r.json()["id"]
    v = finance_version(trip["id"])

    r1 = reverse_tx(client, trip["id"], org, tx_id, v)
    assert r1.status_code == 200, r1.text
    v_after = finance_version(trip["id"])
    assert v_after == v + 1

    # повторне скасування → той самий reversal-запис, без нового рядка
    r2 = reverse_tx(client, trip["id"], org, tx_id, v)
    assert r2.status_code == 200, r2.text
    assert r2.json()["id"] == r1.json()["id"]
    all_tx = transactions(client, trip["id"], org)
    assert len(all_tx) == 2
    assert sum(1 for t in all_tx if t["type"] == "reversal") == 1
    assert finance_version(trip["id"]) == v_after



def test_cannot_reverse_other_trip_transaction(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ot", "user_ot")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])
    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    tx_id = r.json()["id"]

    # інша поїздка того ж організатора: транзакція чужої поїздки → 404
    trip2 = create_trip(client, org)
    v2 = finance_version(trip2["id"])
    r = reverse_tx(client, trip2["id"], org, tx_id, v2)
    assert r.status_code == 404, r.text



def test_reverse_bank_payout_restores_bank(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_rb", "user_rb")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text
    assert dec(overview(client, trip["id"], org)["bank_balance"]) == dec("50.00")

    st = settlement(client, trip["id"], org)
    rrv = reverse_tx(client, trip["id"], org, r.json()["id"], st["finance_version"])
    assert rrv.status_code == 200, rrv.text
    assert rrv.json()["type"] == "reversal"
    assert rrv.json()["reversal_of_id"] == r.json()["id"]
    assert dec(overview(client, trip["id"], org)["bank_balance"]) == dec("100.00")

    st = settlement(client, trip["id"], org)
    assert {p["user"]["id"]: dec(p["amount"]) for p in st["bank_payouts"]} == {oid: dec("50.00"), uid: dec("50.00")}



def test_reversal_full_restoration_of_settlement(client, auth_headers):
    """Після скасування всіх транзакцій рекомендація ідентична початковій."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_fr", "user_fr")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Оренда", "300.00",
                [{"user_id": oid, "amount": "150.00"}, {"user_id": uid, "amount": "150.00"}],
                paid_from_pool=False, paid_by_user_id=oid)

    original = settlement(client, trip["id"], org)
    st = original
    tx_ids = []
    for p in st["bank_payouts"]:
        r = confirm(client, trip["id"], org, "bank_payout", None, p["user"]["id"], p["amount"],
                    st["finance_version"])
        assert r.status_code == 200, r.text
        tx_ids.append(r.json()["id"])
        st = settlement(client, trip["id"], org)
    for t in st["transfers"]:
        r = confirm(client, trip["id"], org, "repayment", t["from_user"]["id"], t["to_user"]["id"],
                    t["amount"], st["finance_version"])
        assert r.status_code == 200, r.text
        tx_ids.append(r.json()["id"])
        st = settlement(client, trip["id"], org)

    # скасовуємо все
    for tx_id in reversed(tx_ids):
        v = settlement(client, trip["id"], org)["finance_version"]
        r = reverse_tx(client, trip["id"], org, tx_id, v)
        assert r.status_code == 200, r.text

    restored = settlement(client, trip["id"], org)
    assert dec(restored["bank_balance"]) == dec(original["bank_balance"])
    assert {p["user"]["id"]: dec(p["amount"]) for p in restored["bank_payouts"]} == \
        {p["user"]["id"]: dec(p["amount"]) for p in original["bank_payouts"]}
    assert [(t["from_user"]["id"], t["to_user"]["id"], dec(t["amount"])) for t in restored["transfers"]] == \
        [(t["from_user"]["id"], t["to_user"]["id"], dec(t["amount"])) for t in original["transfers"]]



# ===========================================================================
# 4. GET /transactions
# ===========================================================================


def test_reversal_permissions(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_pe1", "user_pe1")
    third = auth_headers("third_pe1")
    join_trip(client, trip["id"], third, org)
    user_id_of(client, trip["id"], "third_pe1", org)

    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text
    tx_id = r.json()["id"]
    v = settlement(client, trip["id"], org)["finance_version"]

    # третій учасник не може скасувати чужий підтверджений платіж
    r = reverse_tx(client, trip["id"], third, tx_id, v)
    assert r.status_code == 403, r.text

    # отримувач, який НЕ підтверджував платіж (автор = організатор) → 403
    r = reverse_tx(client, trip["id"], user, tx_id, v)
    assert r.status_code == 403, r.text

    # автор підтвердження (організатор) може скасувати → 200
    r = reverse_tx(client, trip["id"], org, tx_id, v)
    assert r.status_code == 200, r.text



def test_reversal_stale_version_409(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_rv3", "user_rv3")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    tx_id = r.json()["id"]
    stale = st["finance_version"]

    add_contribution(client, trip["id"], "5.00", user)

    r = reverse_tx(client, trip["id"], org, tx_id, stale)
    assert r.status_code == 409, r.text
    assert "Фінансові дані змінилися" in r.json()["detail"]
    assert sum(1 for t in transactions(client, trip["id"], org) if t["type"] == "reversal") == 0



def test_reversal_owner_can_reverse(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ow", "user_ow")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], user, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text
    v = settlement(client, trip["id"], org)["finance_version"]

    # організатор може скасувати платіж, навіть якщо підтвердив його отримувач
    r = reverse_tx(client, trip["id"], org, r.json()["id"], v)
    assert r.status_code == 200, r.text



def test_reverse_repayment_restores_obligation(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_rr", "user_rr")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Оренда", "300.00",
                [{"user_id": oid, "amount": "150.00"}, {"user_id": uid, "amount": "150.00"}],
                paid_from_pool=False, paid_by_user_id=oid)

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "repayment", uid, oid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text

    st = settlement(client, trip["id"], org)
    # борг погашено (transfers немає); виплата з банку організатору лишається
    assert st["transfers"] == []
    assert {p["user"]["id"]: dec(p["amount"]) for p in st["bank_payouts"]} == {oid: dec("200.00")}

    rrv = reverse_tx(client, trip["id"], org, r.json()["id"], st["finance_version"])
    assert rrv.status_code == 200, rrv.text

    # зобов'язання відновлене: знову рекомендується repayment user→org 50
    st = settlement(client, trip["id"], org)
    got = [(t["from_user"]["id"], t["to_user"]["id"], dec(t["amount"])) for t in st["transfers"]]
    assert got == [(uid, oid, dec("50.00"))]



def test_cannot_reverse_reversal(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_rv2", "user_rv2")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    st = settlement(client, trip["id"], org)
    rrv = reverse_tx(client, trip["id"], org, r.json()["id"], st["finance_version"])
    assert rrv.status_code == 200, rrv.text

    v = settlement(client, trip["id"], org)["finance_version"]
    r2 = reverse_tx(client, trip["id"], org, rrv.json()["id"], v)
    assert r2.status_code == 400, r2.text



