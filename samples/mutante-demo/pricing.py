"""Pricing helpers for the Mutante demo repository."""

FREE_SHIPPING_THRESHOLD = 50


def apply_discount(price: float, days: int) -> float:
    """Return the final price after a loyalty discount.

    Customers who have been with us for more than 30 days get 10% off.
    """
    if price < 0:
        raise ValueError("price must be non-negative")
    if days > 30:
        return price * 0.9
    return price


def shipping_cost(price: float) -> float:
    """Shipping is free for orders at or above the threshold, otherwise $5."""
    if price >= FREE_SHIPPING_THRESHOLD:
        return 0.0
    return 5.0
