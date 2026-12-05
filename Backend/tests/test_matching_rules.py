"""
Rules that decide whether a courier offer can serve a request, and the weights that rank
couriers (no database needed).
"""
from decimal import Decimal
from types import SimpleNamespace

import pytest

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


# ---- weights for choosing the courier (chosen with scripts/simulate_matching_weights.py) ----

def test_match_score_prefers_trusted_courier_over_slightly_faster_one():
    from Backend.services.courier_trust import match_score

    trusted = match_score(4.8, predicted_min=25, fastest_min=20)   # 0.8 * 0.96 + 0.2 * 0.8
    faster = match_score(4.2, predicted_min=20, fastest_min=20)    # 0.8 * 0.84 + 0.2 * 1
    assert trusted == pytest.approx(0.928)
    assert faster == pytest.approx(0.872)
    assert trusted > faster


def test_match_score_speed_decides_between_equally_trusted_couriers():
    from Backend.services.courier_trust import match_score

    assert match_score(4.6, 20, 20) > match_score(4.6, 30, 20)


def test_auction_star_is_worth_a_longer_drive():
    """Same price: a 4.8 courier 8 km away costs less than a 4.0 courier 3 km away."""
    from Backend.auction.clearing_engine import travel_eta_min
    from Backend.routes_auction import AUCTION_TRUST_WEIGHT

    def cost(km, trust, price=20.0):  # same terms as run_clearing_tick: w_dist=1, w_eta=0.2, w_price=1
        return km + 0.2 * travel_eta_min(km, 40.0) + price + AUCTION_TRUST_WEIGHT * (5 - trust)

    assert AUCTION_TRUST_WEIGHT == 10.0
    assert cost(8, 4.8) < cost(3, 4.0)
    assert cost(12, 4.8) > cost(3, 4.0)   # but not any distance
