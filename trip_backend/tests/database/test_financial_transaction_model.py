"""Модельні тести FinancialTransaction: валідні вставки, CHECK-, unique- та FK-обмеження, RESTRICT/CASCADE."""
from decimal import Decimal
from uuid import uuid4
from sqlalchemy import delete, update
import models
from tests.database.helpers import (
    make_trip,
    make_transaction,
    make_user,
    assert_execute_fails,
    assert_integrity,
)

def test_insert_repayment_roundtrip(db_session):
    org = make_user(db_session, "org_r")
    alice = make_user(db_session, "alice_r")
    trip = make_trip(db_session, org)
    key = uuid4()

    tx = make_transaction(db_session, trip, "repayment", amount="50.25",
                          from_user=alice, to_user=org, created_by=org, idem=key)

    assert tx.type == "repayment"
    assert tx.amount == Decimal("50.25")
    assert tx.idempotency_key == key
    assert tx.created_at is not None
    assert tx.from_user.username == "alice_r"
    assert tx.to_user.username == "org_r"
    assert tx.created_by.username == "org_r"
    assert tx.trip.id == trip.id
    assert tx.reversal_of_id is None


def test_insert_bank_payout_roundtrip(db_session):
    org = make_user(db_session, "org_b")
    alice = make_user(db_session, "alice_b")
    trip = make_trip(db_session, org)

    tx = make_transaction(db_session, trip, "bank_payout", amount="100.00",
                          from_user=None, to_user=alice, created_by=org)

    assert tx.type == "bank_payout"
    assert tx.amount == Decimal("100.00")
    assert tx.from_user_id is None
    assert tx.to_user_id == alice.id
    assert tx.idempotency_key is not None


def test_insert_reversal_roundtrip(db_session):
    org = make_user(db_session, "org_v")
    alice = make_user(db_session, "alice_v")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)

    rev = make_transaction(db_session, trip, "reversal", amount=orig.amount,
                           reversal_of=orig, created_by=org, idem=None)

    assert rev.type == "reversal"
    assert rev.amount == Decimal("10.00")
    assert rev.from_user_id is None
    assert rev.to_user_id is None
    assert rev.reversal_of_id == orig.id
    assert rev.idempotency_key is None

def test_amount_zero_rejected(db_session):
    org = make_user(db_session, "org_z")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("0"),
                                     to_user_id=org.id, created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_amount_positive")


def test_amount_negative_rejected(db_session):
    org = make_user(db_session, "org_n")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("-5.00"),
                                     to_user_id=org.id, created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_amount_positive")


def test_unknown_type_rejected(db_session):
    org = make_user(db_session, "org_t")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="gift", amount=Decimal("10.00"),
                                     to_user_id=org.id, created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_correct")


def test_repayment_without_from_rejected(db_session):
    org = make_user(db_session, "org_f")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="repayment", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=org.id,
                                     created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_repayment_without_to_rejected(db_session):
    org = make_user(db_session, "org_to")
    alice = make_user(db_session, "alice_to")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="repayment", amount=Decimal("10.00"),
                                     from_user_id=alice.id, to_user_id=None,
                                     created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_bank_payout_with_from_rejected(db_session):
    org = make_user(db_session, "org_bpf")
    alice = make_user(db_session, "alice_bpf")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("10.00"),
                                     from_user_id=alice.id, to_user_id=org.id,
                                     created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_bank_payout_without_to_rejected(db_session):
    org = make_user(db_session, "org_bpt")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=None,
                                     created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")



def test_repayment_with_reversal_of_rejected(db_session):
    org = make_user(db_session, "org_rv")
    alice = make_user(db_session, "alice_rv")
    trip = make_trip(db_session, org)
    other = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="repayment", amount=Decimal("10.00"),
                                     from_user_id=alice.id, to_user_id=org.id,
                                     created_by_id=org.id, reversal_of_id=other.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_bank_payout_with_reversal_of_rejected(db_session):
    org = make_user(db_session, "org_bpv")
    alice = make_user(db_session, "alice_bpv")
    trip = make_trip(db_session, org)
    other = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("10.00"),
                                     to_user_id=alice.id, created_by_id=org.id,
                                     reversal_of_id=other.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_reversal_without_reversal_of_rejected(db_session):
    org = make_user(db_session, "org_rev")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="reversal", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=None, created_by_id=org.id)
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_reversal_with_from_rejected(db_session):
    org = make_user(db_session, "org_rf")
    alice = make_user(db_session, "alice_rf")
    trip = make_trip(db_session, org)
    other = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="reversal", amount=Decimal("10.00"),
                                     from_user_id=alice.id, to_user_id=None,
                                     created_by_id=org.id, reversal_of_id=other.id)
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_reversal_with_to_rejected(db_session):
    org = make_user(db_session, "org_rt")
    alice = make_user(db_session, "alice_rt")
    trip = make_trip(db_session, org)
    other = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="reversal", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=alice.id,
                                     created_by_id=org.id, reversal_of_id=other.id)
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_type_fields")


def test_repayment_self_rejected(db_session):
    org = make_user(db_session, "org_self")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="repayment", amount=Decimal("10.00"),
                                     from_user_id=org.id, to_user_id=org.id,
                                     created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_repayment_check")


def test_repayment_without_idempotency_key_rejected(db_session):
    org = make_user(db_session, "org_nk")
    alice = make_user(db_session, "alice_nk")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="repayment", amount=Decimal("10.00"),
                                     from_user_id=alice.id, to_user_id=org.id,
                                     created_by_id=org.id, idempotency_key=None)
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_idempotency_required")


def test_bank_payout_without_idempotency_key_rejected(db_session):
    org = make_user(db_session, "org_nkb")
    alice = make_user(db_session, "alice_nkb")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=alice.id,
                                     created_by_id=org.id, idempotency_key=None)
    db_session.add(tx)
    assert_integrity(db_session, "ck_financial_transactions_idempotency_required")


def test_self_reference_rejected(db_session):
    org = make_user(db_session, "org_sr")
    alice = make_user(db_session, "alice_sr")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)

    assert_execute_fails(
        db_session,
        update(models.FinancialTransaction)
        .where(models.FinancialTransaction.id == orig.id)
        .values(type="reversal", from_user_id=None, to_user_id=None,
                reversal_of_id=orig.id, idempotency_key=None),
        "ck_financial_transactions_no_self_reversal",
    )


# ============ FK: невідомі ключі ============

def test_unknown_trip_rejected(db_session):
    org = make_user(db_session, "org_fk_t")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=999999, type="bank_payout", amount=Decimal("10.00"),
                                     to_user_id=org.id, created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "financial_transactions_trip_id_fkey")


def test_unknown_from_user_rejected(db_session):
    org = make_user(db_session, "org_fk_f")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="repayment", amount=Decimal("10.00"),
                                     from_user_id=999999, to_user_id=org.id,
                                     created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "financial_transactions_from_user_id_fkey")


def test_unknown_to_user_rejected(db_session):
    org = make_user(db_session, "org_fk_to")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=999999,
                                     created_by_id=org.id, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "financial_transactions_to_user_id_fkey")


def test_unknown_created_by_rejected(db_session):
    org = make_user(db_session, "org_fk_cb")
    trip = make_trip(db_session, org)
    tx = models.FinancialTransaction(trip_id=trip.id, type="bank_payout", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=org.id,
                                     created_by_id=999999, idempotency_key=uuid4())
    db_session.add(tx)
    assert_integrity(db_session, "financial_transactions_created_by_id_fkey")

def test_duplicate_idempotency_key_same_trip_rejected(db_session):
    org = make_user(db_session, "org_dup")
    alice = make_user(db_session, "alice_dup")
    trip = make_trip(db_session, org)
    key = uuid4()
    make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org, idem=key)
    tx = models.FinancialTransaction(trip_id=trip.id, type="repayment", amount=Decimal("5.00"),
                                     from_user_id=org.id, to_user_id=alice.id,
                                     created_by_id=org.id, idempotency_key=key)
    db_session.add(tx)
    assert_integrity(db_session, "ix_financial_transactions_trip_idempotency")


def test_same_idempotency_key_different_trip_ok(db_session):
    org = make_user(db_session, "org_k1")
    alice = make_user(db_session, "alice_k1")
    trip1 = make_trip(db_session, org)
    trip2 = make_trip(db_session, org)
    key = uuid4()
    make_transaction(db_session, trip1, "repayment", from_user=alice, to_user=org, idem=key)
    make_transaction(db_session, trip2, "repayment", from_user=alice, to_user=org, idem=key)
    assert db_session.query(models.FinancialTransaction).count() == 2


def test_two_null_idempotency_keys_ok(db_session):
    org = make_user(db_session, "org_null")
    alice = make_user(db_session, "alice_null")
    trip = make_trip(db_session, org)
    o1 = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    o2 = make_transaction(db_session, trip, "repayment", from_user=org, to_user=alice)
    make_transaction(db_session, trip, "reversal", reversal_of=o1, created_by=org, idem=None)
    make_transaction(db_session, trip, "reversal", reversal_of=o2, created_by=org, idem=None)
    assert db_session.query(models.FinancialTransaction).count() == 4


def test_second_reversal_of_same_original_rejected(db_session):
    org = make_user(db_session, "org_dr")
    alice = make_user(db_session, "alice_dr")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    make_transaction(db_session, trip, "reversal", reversal_of=orig, created_by=org, idem=None)
    tx = models.FinancialTransaction(trip_id=trip.id, type="reversal", amount=Decimal("10.00"),
                                     from_user_id=None, to_user_id=None,
                                     created_by_id=org.id, reversal_of_id=orig.id)
    db_session.add(tx)
    assert_integrity(db_session, "ix_financial_transactions_reversal_of")


def test_reversal_of_different_original_ok(db_session):
    org = make_user(db_session, "org_do")
    alice = make_user(db_session, "alice_do")
    trip = make_trip(db_session, org)
    o1 = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    o2 = make_transaction(db_session, trip, "repayment", from_user=org, to_user=alice)
    make_transaction(db_session, trip, "reversal", reversal_of=o1, created_by=org, idem=None)
    make_transaction(db_session, trip, "reversal", reversal_of=o2, created_by=org, idem=None)
    assert db_session.query(models.FinancialTransaction).count() == 4


def test_relationships_resolve(db_session):
    org = make_user(db_session, "org_rel")
    alice = make_user(db_session, "alice_rel")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", amount="20.00",
                            from_user=alice, to_user=org, created_by=org)
    rev = make_transaction(db_session, trip, "reversal", amount="20.00",
                           reversal_of=orig, created_by=org, idem=None)

    db_session.expire_all()
    orig_loaded = db_session.get(models.FinancialTransaction, orig.id)
    assert orig_loaded.from_user.username == "alice_rel"
    assert orig_loaded.to_user.username == "org_rel"
    assert orig_loaded.created_by.username == "org_rel"
    assert orig_loaded.trip.id == trip.id
    assert orig_loaded.reversal_of_id is None
    assert orig_loaded.original_transaction is None

    rev_loaded = db_session.get(models.FinancialTransaction, rev.id)
    assert rev_loaded.original_transaction.id == orig.id
    assert rev_loaded.from_user is None
    assert rev_loaded.to_user is None


def test_second_session_sees_relationships(db_session):
    org = make_user(db_session, "org_s2")
    alice = make_user(db_session, "alice_s2")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    make_transaction(db_session, trip, "reversal", reversal_of=orig, created_by=org, idem=None)

    db_session.close()
    fresh = __import__("database").SessionLocal()
    try:
        r = fresh.get(models.FinancialTransaction, orig.id)
        assert r.original_transaction is None
    finally:
        fresh.close()


def test_restrict_delete_user_with_from_transaction(db_session):
    org = make_user(db_session, "org_g")
    alice = make_user(db_session, "alice_g")
    trip = make_trip(db_session, org)
    make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "financial_transactions_from_user_id_fkey",
    )


def test_restrict_delete_user_with_to_transaction(db_session):
    org = make_user(db_session, "org_g2")
    alice = make_user(db_session, "alice_g2")
    trip = make_trip(db_session, org)
    make_transaction(db_session, trip, "repayment", from_user=org, to_user=alice)
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "financial_transactions_to_user_id_fkey",
    )


def test_restrict_delete_user_with_created_transaction(db_session):
    org = make_user(db_session, "org_g3")
    alice = make_user(db_session, "alice_g3")
    trip = make_trip(db_session, org)
    make_transaction(db_session, trip, "bank_payout", to_user=org, created_by=alice)
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "financial_transactions_created_by_id_fkey",
    )


def test_restrict_delete_user_with_contribution(db_session):
    org = make_user(db_session, "org_g4")
    alice = make_user(db_session, "alice_g4")
    trip = make_trip(db_session, org)
    db_session.add(models.Contribution(trip_id=trip.id, user_id=alice.id,
                                       amount=Decimal("100.00"), created_by_id=org.id))
    db_session.commit()
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "contributions_user_id_fkey",
    )


def test_restrict_delete_user_with_contribution_created_by(db_session):
    org = make_user(db_session, "org_g5")
    alice = make_user(db_session, "alice_g5")
    trip = make_trip(db_session, org)
    db_session.add(models.Contribution(trip_id=trip.id, user_id=org.id,
                                       amount=Decimal("100.00"), created_by_id=alice.id))
    db_session.commit()
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "contributions_created_by_id_fkey",
    )


def test_restrict_delete_user_with_expense_paid_by(db_session):
    org = make_user(db_session, "org_g6")
    alice = make_user(db_session, "alice_g6")
    trip = make_trip(db_session, org)
    db_session.add(models.Expense(trip_id=trip.id, name="Таксі", amount=Decimal("50.00"),
                                  paid_from_pool=False, paid_by_user_id=alice.id,
                                  created_by_id=org.id))
    db_session.commit()
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "expenses_paid_by_user_id_fkey",
    )


def test_restrict_delete_user_with_expense_created_by(db_session):
    org = make_user(db_session, "org_g7")
    alice = make_user(db_session, "alice_g7")
    trip = make_trip(db_session, org)
    db_session.add(models.Expense(trip_id=trip.id, name="Продукти", amount=Decimal("50.00"),
                                  paid_from_pool=True, paid_by_user_id=None,
                                  created_by_id=alice.id))
    db_session.commit()
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "expenses_created_by_id_fkey",
    )


def test_restrict_delete_user_with_expense_share(db_session):
    org = make_user(db_session, "org_g8")
    alice = make_user(db_session, "alice_g8")
    trip = make_trip(db_session, org)
    exp = models.Expense(trip_id=trip.id, name="Обід", amount=Decimal("50.00"),
                         paid_from_pool=True, paid_by_user_id=None, created_by_id=org.id)
    db_session.add(exp)
    db_session.commit()
    db_session.add(models.ExpenseShare(expense_id=exp.id, user_id=alice.id,
                                      amount=Decimal("25.00")))
    db_session.commit()
    assert_execute_fails(
        db_session,
        delete(models.User).where(models.User.id == alice.id),
        "expense_shares_user_id_fkey",
    )


def test_restrict_delete_original_with_reversal(db_session):
    org = make_user(db_session, "org_g9")
    alice = make_user(db_session, "alice_g9")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    make_transaction(db_session, trip, "reversal", reversal_of=orig, created_by=org, idem=None)

    db = db_session
    db.expunge_all()
    assert_execute_fails(
        db,
        delete(models.FinancialTransaction).where(models.FinancialTransaction.id == orig.id),
        "financial_transactions_reversal_of_id_fkey",
    )


def test_delete_reversal_then_original_ok(db_session):
    org = make_user(db_session, "org_go")
    alice = make_user(db_session, "alice_go")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    rev = make_transaction(db_session, trip, "reversal", reversal_of=orig, created_by=org, idem=None)

    db = db_session
    db.execute(delete(models.FinancialTransaction).where(models.FinancialTransaction.id == rev.id))
    db.commit()
    db.execute(delete(models.FinancialTransaction).where(models.FinancialTransaction.id == orig.id))
    db.commit()
    assert db.query(models.FinancialTransaction).count() == 0


def test_delete_all_transactions_in_one_statement_ok(db_session):
    """M3: один DELETE усієї таблиці працює навіть із self-referencing FK (reversals)."""
    org = make_user(db_session, "org_m3")
    alice = make_user(db_session, "alice_m3")
    trip = make_trip(db_session, org)
    o1 = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    make_transaction(db_session, trip, "reversal", reversal_of=o1, created_by=org, idem=None)
    o2 = make_transaction(db_session, trip, "repayment", from_user=org, to_user=alice)
    make_transaction(db_session, trip, "reversal", reversal_of=o2, created_by=org, idem=None)

    db_session.execute(delete(models.FinancialTransaction))
    db_session.commit()
    assert db_session.query(models.FinancialTransaction).count() == 0


def test_trip_delete_sql_cascades_transactions(db_session):
    org = make_user(db_session, "org_cs")
    alice = make_user(db_session, "alice_cs")
    trip = make_trip(db_session, org)
    db_session.add(models.Contribution(trip_id=trip.id, user_id=alice.id,
                                       amount=Decimal("100.00"), created_by_id=org.id))
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    make_transaction(db_session, trip, "reversal", reversal_of=orig, created_by=org, idem=None)
    db_session.commit()

    db = db_session
    db.execute(delete(models.Trip).where(models.Trip.id == trip.id))
    db.commit()
    assert db.query(models.FinancialTransaction).count() == 0
    assert db.query(models.Contribution).count() == 0


def test_trip_delete_orm_cascades_transactions(db_session):
    org = make_user(db_session, "org_co")
    alice = make_user(db_session, "alice_co")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    make_transaction(db_session, trip, "reversal", reversal_of=orig, created_by=org, idem=None)
    db_session.commit()

    obj = db_session.get(models.Trip, trip.id)  # FT не завантажені
    db_session.delete(obj)
    db_session.commit()
    assert db_session.query(models.FinancialTransaction).count() == 0


def test_trip_delete_orm_with_loaded_transactions(db_session):
    org = make_user(db_session, "org_cl")
    alice = make_user(db_session, "alice_cl")
    trip = make_trip(db_session, org)
    orig = make_transaction(db_session, trip, "repayment", from_user=alice, to_user=org)
    make_transaction(db_session, trip, "reversal", reversal_of=orig, created_by=org, idem=None)
    db_session.commit()

    db = db_session
    _ = db.query(models.FinancialTransaction).filter(models.FinancialTransaction.trip_id == trip.id).all()
    obj = db.get(models.Trip, trip.id)
    db.delete(obj)
    db.commit()
    assert db.query(models.FinancialTransaction).count() == 0