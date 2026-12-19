"""Unit-тести _compute_settlement (чисто функціональні, без БД і моків).

Перевіряються бізнес-властивості розрахунку на рівні вхід/вихід:
  - послідовні виплати кредиторам за зростанням user_id;
  - точність до копійок (2 знаки) для всіх payout/transfer;
  - детермінованість (незалежність від порядку входу);
  - фінансові інваріанти: банк розходиться рівно, борги покриваються, кожен учасник
    сходиться в нуль.
"""
from decimal import Decimal

import pytest

from routers.budget import _compute_settlement
from schemas import ParticipantBalance, UserResponse


def _pb(user_id: int, net: str) -> ParticipantBalance:
    return ParticipantBalance(
        user=UserResponse(id=user_id, username=f"u{user_id:03d}", avatar_color=None),
        contributed=Decimal("0"),
        paid_by_self=Decimal("0"),
        share_costs=Decimal("0"),
        is_former=False,
        is_deleted=False,
        net=Decimal(net),
    )


def _nets(pairs):
    return [_pb(uid, net) for uid, net in pairs]


PAYOUT_CASES = [
    (Decimal("100.00"), [(2, "90.00"), (1, "50.00"), (3, "-40.00")],
     [(1, Decimal("50.00")), (2, Decimal("50.00"))]),
    (Decimal("0.01"), [(1, "0.02"), (2, "0.03"), (3, "-0.04")],
     [(1, Decimal("0.01"))]),
    (Decimal("80.03"), [(3, "42.00"), (1, "40.01"), (4, "-41.99"), (2, "40.01")],
     [(1, Decimal("40.01")), (2, Decimal("40.01")), (3, Decimal("0.01"))]),
]

PAYOUT_IDS = ["lower_id_first", "one_cent_bank", "one_cent_left_for_third"]

INVARIANT_CASES = [
    (Decimal("0.00"), [(1, "-5.00"), (2, "5.00")]),                    # чистий борг, банку немає
    (Decimal("200.00"), [(1, "250.00"), (2, "-50.00")]),
    (Decimal("50.00"), [(1, "30.00"), (2, "20.00")]),
    (Decimal("60.00"), [(1, "30.00"), (2, "20.00")]),
    (Decimal("64.29"), [(1, "90.00"), (2, "50.00"), (3, "-40.00"), (4, "-35.71")]),
]

INVARIANT_IDS = ["zero_bank", "partial_bank", "full_coverage", "surplus_bank",
                 "exact_cents"]


@pytest.mark.parametrize("bank,nets,expected", PAYOUT_CASES, ids=PAYOUT_IDS)
def test_settlement_sequential_payouts(bank, nets, expected):
    st = _compute_settlement(_nets(nets), bank, 1)
    got = [(p.user.id, p.amount) for p in st.bank_payouts]
    assert got == expected


@pytest.mark.parametrize("bank,nets", [(bank, nets) for bank, nets, _ in PAYOUT_CASES], ids=PAYOUT_IDS)
def test_settlement_precision_to_kopecks(bank, nets):
    st = _compute_settlement(_nets(nets), bank, 1)
    amounts = [p.amount for p in st.bank_payouts] + [t.amount for t in st.transfers]
    for amount in amounts:
        assert amount == amount.quantize(Decimal("0.01"))


@pytest.mark.parametrize("bank,nets", [(bank, nets) for bank, nets, _ in PAYOUT_CASES], ids=PAYOUT_IDS)
def test_settlement_deterministic(bank, nets):
    """Один і той самий вхід дає ідентичний результат незалежно від порядку учасників."""
    a = _compute_settlement(_nets(nets), bank, 1)
    b = _compute_settlement(_nets(list(reversed(nets))), bank, 1)
    assert b == a


@pytest.mark.parametrize("bank,nets", INVARIANT_CASES, ids=INVARIANT_IDS)
def test_settlement_financial_invariants(bank, nets):
    """Глобальні інваріанти: банк розходиться рівно, залишки сходяться, усі в нулі."""
    balances = _nets(nets)
    st = _compute_settlement(balances, bank, 7)
    assert st.finance_version == 7

    total_payouts = sum((p.amount for p in st.bank_payouts), Decimal("0"))
    total_transfers = sum((t.amount for t in st.transfers), Decimal("0"))
    sum_pos = sum((b.net for b in balances if b.net > Decimal("0")), Decimal("0"))

    if bank > 0:
        assert total_payouts == min(bank, sum_pos)
    else:
        assert total_payouts == Decimal("0")

    assert total_transfers == sum_pos - total_payouts

    outflow = {}
    inflow = {}
    for t in st.transfers:
        outflow[t.from_user.id] = outflow.get(t.from_user.id, Decimal("0")) + t.amount
        inflow[t.to_user.id] = inflow.get(t.to_user.id, Decimal("0")) + t.amount
    payouts = {p.user.id: p.amount for p in st.bank_payouts}

    for b in balances:
        residual = (
            b.net
            - payouts.get(b.user.id, Decimal("0"))
            - inflow.get(b.user.id, Decimal("0"))
            + outflow.get(b.user.id, Decimal("0"))
        )
        assert residual == Decimal("0")


def test_settlement_negative_bank_no_distribution():
    """Дефіцит банку: виплат і переказів немає (борг лишається на учасниках)."""
    st = _compute_settlement(_nets([(1, "-2.50"), (2, "-2.50")]), Decimal("-5.00"), 1)
    assert st.bank_payouts == []
    assert st.transfers == []
