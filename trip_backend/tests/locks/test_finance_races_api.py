from decimal import Decimal

import pytest

import models
from database import SessionLocal
from routers import budget
from tests.budget.helpers import (
    add_contribution, add_expense, confirm, dec, delete_account, finance_version,
    overview, reverse_tx, transactions,
)
from tests.helpers import make_two_user_trip, trip_detail
from tests.locks.lock_harness import assert_outcome, check_state, locked_requests


@pytest.mark.parametrize("operation", [
    "confirm_settlement", "create_contribution", "create_expense", "update_expense",
    "reverse_transaction", "transfer_owner_and_confirm",
])
def test_finance_lock_order(client, auth_headers, locked_requests, operation):
    org, member, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}"
    add_contribution(client, tid, "100.00", org)
    add_contribution(client, tid, "100.00", member)
    lunch = add_expense(client, tid, org, "Обід", "100.00", [
        {"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"},
    ])
    if operation == "update_expense":
        original = add_expense(client, tid, org, "Квитки", "10.00", [
            {"user_id": oid, "amount": "10.00"},
        ], paid_from_pool=False, paid_by_user_id=oid)
    if operation == "reverse_transaction":
        paid = confirm(client, tid, member, "bank_payout", None, uid, "50.00", finance_version(tid))
        assert paid.status_code == 200, paid.text
        original_tx = paid.json()["id"]
    version = finance_version(tid)
    before_overview = overview(client, tid, org)
    is_transfer = operation == "transfer_owner_and_confirm"
    with SessionLocal() as db:
        user = db.get(models.User, uid)
        username, token_version = user.username, user.token_version

    def snapshot():
        with SessionLocal() as db:
            return {
                "contributions": [tuple(row) for row in db.query(
                    models.Contribution.user_id, models.Contribution.amount,
                ).filter_by(trip_id=tid).order_by(models.Contribution.id)],
                "expenses": [(row.id, row.name, row.amount, row.paid_from_pool, row.paid_by_user_id,
                              sorted((s.user_id, s.amount) for s in row.shares))
                             for row in db.query(models.Expense).filter_by(trip_id=tid).order_by(models.Expense.id)],
                "transactions": [tuple(row) for row in db.query(
                    models.FinancialTransaction.type, models.FinancialTransaction.to_user_id,
                    models.FinancialTransaction.amount, models.FinancialTransaction.created_by_id,
                    models.FinancialTransaction.reversal_of_id,
                ).filter_by(trip_id=tid).order_by(models.FinancialTransaction.id)],
                "activity": [tuple(row) for row in db.query(models.Activity.action, models.Activity.user_id)
                             .filter_by(trip_id=tid).order_by(models.Activity.id)],
            }

    before = snapshot()
    amount = Decimal("10.00")

    def finance(api):
        if operation == "create_contribution":
            return api.post(f"{url}/budget/contributions", json={"amount": str(amount)}, headers=member)
        if operation == "create_expense":
            return api.post(f"{url}/budget/expenses", headers=org, json={
                "name": "Квитки", "amount": str(amount), "paid_from_pool": True,
                "shares": [{"user_id": uid, "amount": str(amount)}],
            })
        if operation == "update_expense":
            return api.patch(f"{url}/budget/expenses/{original['id']}", headers=org, json={
                "paid_by_user_id": uid, "shares": [{"user_id": uid, "amount": str(amount)}],
            })
        if operation == "reverse_transaction":
            return reverse_tx(api, tid, member, original_tx, version)
        return confirm(api, tid, org, "bank_payout", None, uid, "50.00", version)

    def account(api):
        if is_transfer:
            return api.patch(f"{url}/transfer-owner", json={"new_owner_id": uid}, headers=org)
        return delete_account(api, member)

    results = locked_requests(finance, account, hold=(budget, "lock_trip"))
    financial, disposition = results

    def final_state():
        expected = before
        bank_delta = Decimal(0)
        if financial.status == 200:
            body = financial.response.json()
            if operation == "create_contribution":
                expected["contributions"].append((uid, amount))
                expected["activity"].append(("contribution_added", uid))
                bank_delta = amount
            elif operation == "create_expense":
                assert body["id"] != lunch["id"]
                expected["expenses"].append((body["id"], "Квитки", amount, True, None, [(uid, amount)]))
                expected["activity"].append(("expense_added", oid))
                bank_delta = -amount
            elif operation == "update_expense":
                assert body["id"] == original["id"]
                expected["expenses"][-1] = (original["id"], "Квитки", amount, False, uid, [(uid, amount)])
                expected["activity"].append(("expense_updated", oid))
            elif operation == "reverse_transaction":
                expected["transactions"].append(("reversal", None, Decimal(50), uid, original_tx))
                bank_delta = Decimal(50)
            else:
                expected["transactions"].append(("bank_payout", uid, Decimal(50), oid, None))
                bank_delta = Decimal(-50)
        assert snapshot() == expected
        assert finance_version(tid) == version + (financial.status == 200) + (disposition.status == 200)
        current = overview(client, tid, org)
        bank = dec(current["bank_balance"])
        assert bank == dec(before_overview["bank_balance"]) + bank_delta >= 0
        assert sum(dec(p["net"]) for p in current["participants"]) == bank
        detail = trip_detail(client, tid, org)
        transferred = is_transfer and disposition.status == 200
        deleted = not is_transfer and disposition.status == 200
        assert detail["owner"]["id"] == (uid if transferred else oid)
        assert {p["id"] for p in detail["participants"]} == ({oid} if transferred else set() if deleted else {uid})
        me = client.get("/users/me", headers=member)
        assert me.status_code == (401 if deleted else 200), me.text
        assert client.get(f"{url}/budget", headers=member).status_code == (401 if deleted else 200)
        with SessionLocal() as db:
            user = db.get(models.User, uid)
            assert user.is_deleted is deleted
            assert user.token_version == token_version + deleted
            if deleted:
                assert user.hashed_password is None and user.deleted_at is not None
                assert user.username != username
        if transferred:
            denied = client.patch(f"{url}/transfer-owner", json={"new_owner_id": oid}, headers=org)
            assert denied.status_code == 403, denied.text
        if operation == "reverse_transaction":
            payment = next(tx for tx in transactions(client, tid, org) if tx["id"] == original_tx)
            assert payment["is_reversed"] is (financial.status == 200)

    assert_outcome(results, (200, 200), check_state(final_state))


def test_overview_holds_trip_lock_through_expense_balance_calculation(client, auth_headers, locked_requests):
    owner, _, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}/budget"
    add_contribution(client, tid, "100.00", owner)
    expense = add_expense(client, tid, owner, "Обід", "40.00", [{"user_id": oid, "amount": "40.00"}])
    before = overview(client, tid, owner)
    version = finance_version(tid)

    def read(api):
        return api.get(f"{url}/overview", headers=owner)

    def edit(api):
        return api.patch(f"{url}/expenses/{expense['id']}", headers=owner, json={
            "amount": "60.01", "shares": [{"user_id": uid, "amount": "60.01"}],
        })

    results = locked_requests(read, edit, hold=(budget, "compute_balances"))
    assert_outcome(results, (200, 200))
    assert results[0].response.json() == before
    assert finance_version(tid) == version + 1

    after = overview(client, tid, owner)
    assert dec(before["bank_balance"]) == dec("60.00")
    assert dec(after["bank_balance"]) == dec("39.99")
    assert dec(after["total_expenses"]) == dec("60.01")
    assert {p["user"]["id"]: (dec(p["share_costs"]), dec(p["net"])) for p in after["participants"]} == {
        oid: (dec("0.00"), dec("100.00")),
        uid: (dec("60.01"), dec("-60.01")),
    }


def test_password_change_precedes_post_lock_finance_authorization(client, auth_headers, locked_requests):
    owner, member, trip, _, _ = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    add_contribution(client, tid, "100.00", owner)
    before = overview(client, tid, owner)
    version = finance_version(tid)

    def create(api):
        return api.post(f"/trips/{tid}/budget/contributions", headers=member, json={"amount": "10.00"})

    def change_password(api):
        return api.patch("/users/me/password", headers=member, json={
            "old_password": "password123", "new_password": "newpassword123",
        })

    finance, password, password_finished_first = locked_requests(
        create, change_password, hold=(budget, "lock_trip"), allow_second_to_finish=True,
    )

    def state():
        assert password_finished_first
        assert finance.response.headers.get("WWW-Authenticate") == "Bearer"
        assert overview(client, tid, owner) == before
        assert finance_version(tid) == version

    assert_outcome((finance, password), (401, 200), check_state(state))