"""
Rules that decide whether a courier offer can serve a request (no database needed).
"""
from decimal import Decimal
from types import SimpleNamespace

from Backend.services.matching import _request_matches_offer


def _request(max_price):
    return SimpleNamespace(type="package", max_price=max_price, window_start=None, window_end=None)


def _offer(min_price):
    return SimpleNamespace(types=["package"], min_price=min_price, window_start=None, window_end=None)


def test_price_below_budget_matches():
    assert _request_matches_offer(_request(Decimal("50.00")), _offer(Decimal("30.00")))


def test_price_equal_to_budget_matches():
    assert _request_matches_offer(_request(Decimal("50.00")), _offer(Decimal("50.00")))


def test_price_above_budget_does_not_match():
    assert not _request_matches_offer(_request(Decimal("50.00")), _offer(Decimal("80.00")))


def test_request_without_budget_matches_any_price():
    assert _request_matches_offer(_request(None), _offer(Decimal("80.00")))
