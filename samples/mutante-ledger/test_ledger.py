from ledger import apply_late_fee, is_eligible_for_refund, split_payment


def test_apply_late_fee_after_two_weeks():
    assert apply_late_fee(100.0, 20) == 105.0


def test_split_payment_evenly():
    assert split_payment(100.0, 4) == [25.0, 25.0, 25.0, 25.0]


def test_refund_for_recent_unopened_order():
    assert is_eligible_for_refund(10, False) is True
