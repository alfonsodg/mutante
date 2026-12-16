"""Ledger helpers for the Mutante showcase repository."""

OVERDRAFT_LIMIT = 100.0
LOYALTY_DAYS = 30


def apply_late_fee(balance: float, days_late: int) -> float:
    """Apply a 5% late fee after 14 days, respecting the overdraft limit."""
    if balance < 0:
        raise ValueError("balance must be non-negative")
    if days_late <= 0:
        return balance
    fee = balance * 0.05 if days_late > 14 else 0.0
    if balance - fee < -OVERDRAFT_LIMIT:
        raise ValueError("fee exceeds overdraft limit")
    return round(balance + fee, 2)


def split_payment(amount: float, installments: int) -> list[float]:
    """Split an amount into installments with the remainder in the last one."""
    if amount <= 0:
        raise ValueError("amount must be positive")
    if installments < 1:
        raise ValueError("installments must be at least 1")
    base = round(amount / installments, 2)
    parts = [base] * (installments - 1)
    parts.append(round(amount - sum(parts), 2))
    return parts


def is_eligible_for_refund(order_days: int, is_opened: bool) -> bool:
    """Refunds are allowed within 30 days only for unopened items."""
    if is_opened:
        return False
    return order_days <= LOYALTY_DAYS
