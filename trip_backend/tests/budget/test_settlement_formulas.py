"""Unit-тести _compute_settlement (чисто функціональні, без БД і моків).

Перевіряються бізнес-властивості розрахунку на рівні вхід/вихід:
  - largest remainder: залишки від ROUND_DOWN роздаються по копійці кредиторам;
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


ROUNDING_CASES = [
    # банк 100, sum_pos=140 (ratio 5/7): залишок у 1 копійку йде найбільшій дробовій частці
    (Decimal("100.00"), [(1, "90.00"), (2, "50.00"), (3, "-40.00")],
     {1: Decimal("64.29"), 2: Decimal("35.71")}),
    # банк 10, sum_pos=12 (ratio 5/6)
    (Decimal("10.00"), [(1, "7.00"), (2, "5.00"), (3, "-2.00")],
     {1: Decimal("5.83"), 2: Decimal("4.17")}),
    # банк 100, три кредитори, два залишки: tie за remainder розрубається за id
    (Decimal("100.00"), [(1, "40.00"), (2, "40.00"), (3, "42.00"), (4, "-22.00")],
     {1: Decimal("32.79"), 2: Decimal("32.79"), 3: Decimal("34.42")}),
]

ROUNDING_IDS = ["ratio_5_7", "ratio_5_6", "three_creditors_two_coins"]

INVARIANT_CASES = [
    (Decimal("0.00"), [(1, "-5.00"), (2, "5.00")]),                    # чистий борг, банку немає
    (Decimal("100.00"), [(1, "90.00"), (2, "50.00"), (3, "-40.00")]),  # часткове покриття банком
    (Decimal("200.00"), [(1, "250.00"), (2, "-50.00")]),               # ratio 0.8
    (Decimal("50.00"), [(1, "30.00"), (2, "20.00")]),                 # банк покриває все
    (Decimal("64.29"), [(1, "90.00"), (2, "50.00"), (3, "-40.00"), (4, "-35.71")]),
]

INVARIANT_IDS = ["pure_credit", "partial_bank", "ratio_8", "full_coverage",
                 "fractional_cents"]


@pytest.mark.parametrize("bank,nets,expected", ROUNDING_CASES, ids=ROUNDING_IDS)
def test_settlement_largest_remainder_payouts(bank, nets, expected):
    """Кожна копійка банку потрапляє кредитору з найбільшою дробовою часткою."""
    st = _compute_settlement(_nets(nets), bank, 1)
    got = {p.user.id: p.amount for p in st.bank_payouts}
    assert got == expected


@pytest.mark.parametrize("bank,nets,expected", ROUNDING_CASES, ids=ROUNDING_IDS)
def test_settlement_precision_to_kopecks(bank, nets, expected):
    """Усі суми payout і transfer — рівно 2 знаки після коми."""
    st = _compute_settlement(_nets(nets), bank, 1)
    amounts = [p.amount for p in st.bank_payouts] + [t.amount for t in st.transfers]
    for amount in amounts:
        assert amount == amount.quantize(Decimal("0.01"))


@pytest.mark.parametrize("bank,nets,expected", ROUNDING_CASES, ids=ROUNDING_IDS)
def test_settlement_deterministic(bank, nets, expected):
    """Один і той самий вхід дає ідентичний результат незалежно від порядку учасників."""
    a = _compute_settlement(_nets(nets), bank, 1)
    b = _compute_settlement(_nets(list(reversed(nets))), bank, 1)
    assert b == a


@pytest.mark.parametrize("bank,nets", INVARIANT_CASES, ids=INVARIANT_IDS)
def test_settlement_financial_invariants(bank, nets):
    """Глобальні інваріанти: банк розходиться рівно, залишки сходяться, усі в нулі."""
    balances = _nets(nets)
    st = _compute_settlement(balances, bank, 7)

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
