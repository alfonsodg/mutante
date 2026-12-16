import pytest

from pricing import apply_discount, shipping_cost


def test_apply_discount_loyal_customer():
    assert apply_discount(100, 45) == pytest.approx(90)


def test_apply_discount_new_customer():
    assert apply_discount(100, 10) == pytest.approx(100)


def test_shipping_cost_paid_and_free():
    assert shipping_cost(10) == 5.0
    assert shipping_cost(100) == 0.0
