"""The delivery's ML result is saved once, when it is completed (no database needed)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from Backend.services import courier_trust, routing
from Backend.services.courier_trust import record_delivery_score, saved_or_computed_score


@pytest.fixture(autouse=True)
def _no_routing_network(monkeypatch):
    monkeypatch.setattr(routing, "PROVIDER", "air")
    routing.reset_for_tests()


PICKUP = datetime(2026, 10, 13, 10, 0, tzinfo=timezone.utc)  # a Tuesday

# Tel Aviv (Azrieli) -> Ramat Gan (Bursa), about 3 km
REQ = SimpleNamespace(
    from_lat=32.0745, from_lon=34.7917, to_lat=32.0838, to_lon=34.8013,
    window_start=PICKUP - timedelta(minutes=30),
)


def _delivery(minutes=None, picked_up=True):
    return SimpleNamespace(
        assigned_at=PICKUP - timedelta(minutes=5),
        picked_up_at=PICKUP if picked_up else None,
        completed_at=PICKUP + timedelta(minutes=minutes) if minutes is not None else None,
        predicted_min=None, model_score=None, model_scored_at=None,
    )


def test_completed_delivery_saves_prediction_and_score():
    asn = _delivery(minutes=20)
    record_delivery_score(asn, REQ)
    assert 5 < asn.predicted_min < 60
    assert 1 <= asn.model_score <= 5
    assert asn.model_scored_at is not None


def test_later_delivery_saves_a_lower_score():
    on_time, late = _delivery(minutes=15), _delivery(minutes=60)
    record_delivery_score(on_time, REQ)
    record_delivery_score(late, REQ)
    assert late.predicted_min == on_time.predicted_min  # same trip, same prediction
    assert late.model_score < on_time.model_score


def test_delivery_that_cannot_be_timed_saves_no_score():
    asn = _delivery(minutes=None)  # never marked completed
    record_delivery_score(asn, REQ)
    assert asn.predicted_min is None
    assert asn.model_score is None
    assert asn.model_scored_at is not None  # computed, so it is not predicted again


def test_suspiciously_fast_delivery_saves_no_score():
    asn = _delivery(minutes=1)
    record_delivery_score(asn, REQ)
    assert asn.predicted_min is not None
    assert asn.model_score is None


def test_trust_reads_the_saved_score_without_predicting_again(monkeypatch):
    def must_not_run(*_):
        raise AssertionError("a saved delivery was predicted again")

    monkeypatch.setattr(courier_trust, "delivery_model_score", must_not_run)
    saved = _delivery(minutes=20)
    saved.model_score, saved.model_scored_at = 4.2, datetime.now(timezone.utc)
    assert saved_or_computed_score(saved, REQ) == pytest.approx(4.2)

    no_score = _delivery(minutes=1)
    no_score.model_scored_at = datetime.now(timezone.utc)
    assert saved_or_computed_score(no_score, REQ) is None


def test_older_delivery_without_a_saved_score_is_computed(monkeypatch):
    monkeypatch.setattr(courier_trust, "delivery_model_score", lambda asn, req: 3.9)
    assert saved_or_computed_score(_delivery(minutes=20), REQ) == pytest.approx(3.9)
