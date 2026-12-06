"""
Matching end to end on a real PostgreSQL test database.
Runs only when TEST_DATABASE_URL is set (an empty throwaway DB; tables are created and dropped).
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")

if TEST_DATABASE_URL:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from Backend.Database.schema_upgrades import apply_schema_upgrades
    from Backend.models import Assignment, Base, CourierOffer, Rating, Request, User
    from Backend.services.courier_trust import get_courier_trust
    from Backend.services.matching import match_for_request
    from Backend.trust_score import PRIORS

NOW = datetime.now(timezone.utc)
PICKUP = (32.0745, 34.7917)
DROPOFF = (32.0838, 34.8013)


@pytest.fixture()
def Session():
    engine = create_engine(TEST_DATABASE_URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    apply_schema_upgrades(engine)  # same columns the server adds at startup
    yield sessionmaker(bind=engine)
    Base.metadata.drop_all(engine)
    engine.dispose()


def _user(db, role, **kw):
    u = User(wallet_address=f"0x{uuid.uuid4().hex}", role=role, **kw)
    db.add(u)
    db.flush()
    return u


def _request(db, owner, status="open", **kw):
    r = Request(
        owner_user_id=owner.id, type="package", status=status,
        from_lat=PICKUP[0], from_lon=PICKUP[1], to_lat=DROPOFF[0], to_lon=DROPOFF[1], **kw,
    )
    db.add(r)
    db.flush()
    return r


def _history(db, sender, driver, score, minutes, count, pickup_after=None, assigned=None):
    """`count` completed deliveries of `driver`, each taking `minutes` and rated `score`.
    With `pickup_after`, the courier marks "picked up" that many minutes after assignment."""
    assigned = assigned or NOW - timedelta(days=1)
    for _ in range(count):
        req = _request(db, sender, status="completed")
        asn = Assignment(
            request_id=req.id, driver_user_id=driver.id, agreed_price_cents=1000,
            status="completed", assigned_at=assigned,
            picked_up_at=assigned + timedelta(minutes=pickup_after) if pickup_after is not None else None,
            completed_at=assigned + timedelta(minutes=minutes),
        )
        db.add(asn)
        db.flush()
        db.add(Rating(rater_user_id=sender.id, ratee_user_id=driver.id, assignment_id=asn.id, score=score))


def _offer(db, driver, lat, lon):
    o = CourierOffer(
        driver_user_id=driver.id, from_address="x", from_lat=lat, from_lon=lon,
        window_start=NOW - timedelta(hours=1), window_end=NOW + timedelta(hours=5),
        min_price=10, types=["package"], status="active",
    )
    db.add(o)
    return o


def test_new_driver_gets_typical_score(Session):
    with Session() as db:
        d = _user(db, "driver")
        db.commit()
        t = get_courier_trust(db, d.id)
    assert t["num_ratings"] == 0
    assert t["trust_score"] == pytest.approx(PRIORS["typical_model_score"], abs=0.01)


def test_history_is_read_from_db(Session):
    with Session() as db:
        sender = _user(db, "sender")
        d = _user(db, "driver")
        _history(db, sender, d, score=4, minutes=200, count=3)  # very late deliveries
        db.commit()
        t = get_courier_trust(db, d.id)
    assert t["num_ratings"] == 3
    assert t["customer_part"] == 4
    assert t["num_timed_deliveries"] == 3
    assert t["model_part"] < PRIORS["typical_model_score"]


def test_matching_prefers_trusted_driver(Session):
    with Session() as db:
        sender = _user(db, "sender")
        good = _user(db, "driver", rating=5)
        bad = _user(db, "driver", rating=2)
        _history(db, sender, good, score=5, minutes=10, count=20)
        _history(db, sender, bad, score=2, minutes=120, count=20)
        # Both start at the same place, so only trust separates them
        _offer(db, bad, *PICKUP)
        _offer(db, good, *PICKUP)
        req = _request(db, sender, window_start=NOW, window_end=NOW + timedelta(hours=2))
        db.commit()
        req_id, good_id = req.id, good.id

    with Session() as db:
        asn = match_for_request(db, request_id=req_id)
        assert asn is not None
        assert asn.driver_user_id == good_id


def test_matching_prefers_nearby_driver_when_trust_is_equal(Session):
    with Session() as db:
        sender = _user(db, "sender")
        near = _user(db, "driver")
        far = _user(db, "driver")
        _offer(db, far, 32.32, 34.85)  # Netanya, ~30 km away
        _offer(db, near, *PICKUP)
        req = _request(db, sender, window_start=NOW, window_end=NOW + timedelta(hours=2))
        db.commit()
        req_id, near_id = req.id, near.id

    with Session() as db:
        asn = match_for_request(db, request_id=req_id)
        assert asn.driver_user_id == near_id


def test_assignment_details_show_trust_eta_and_rating(Session):
    from Backend.routes_assignments import _pack_assignment_detail

    with Session() as db:
        sender = _user(db, "sender")
        d = _user(db, "driver")
        _history(db, sender, d, score=4, minutes=10, count=1)
        asn = db.query(Assignment).filter(Assignment.driver_user_id == d.id).one()

        out = _pack_assignment_detail(db, asn)
        assert out.driver.trust_score is not None
        assert out.driver.num_ratings == 1
        assert out.driver.is_new_courier
        assert 5 < out.predicted_minutes < 60
        assert out.driver_rating_score == 4
        assert out.driver.customer_weight + out.driver.model_weight == pytest.approx(1, abs=0.011)
        assert out.driver.num_timed_deliveries == 1


def test_suspiciously_fast_delivery_is_not_counted(Session):
    with Session() as db:
        sender = _user(db, "sender")
        d = _user(db, "driver")
        _history(db, sender, d, score=5, minutes=1, count=3)  # "delivered" after 1 minute
        db.commit()
        t = get_courier_trust(db, d.id)
    assert t["num_ratings"] == 3            # the ratings still count
    assert t["num_timed_deliveries"] == 0   # the times do not
    assert t["model_part"] == pytest.approx(PRIORS["typical_model_score"], abs=0.01)


def test_time_is_measured_from_pickup(Session):
    """The way to the pickup point is not counted as lateness: same pickup-to-drop-off
    time, with or without a long drive to the pickup, gives the same model score."""
    with Session() as db:
        sender = _user(db, "sender")
        near = _user(db, "driver")
        far = _user(db, "driver")
        # 05:00 UTC = 07:00 in Israel (08:00 in summer): both pickups (+2 and +40 minutes) are in the same
        # traffic band (the morning peak), so the prediction is the same and only the way the time is measured is tested
        base = (NOW - timedelta(days=1)).replace(hour=5, minute=0, second=0, microsecond=0)
        _history(db, sender, near, score=5, minutes=22, count=3, pickup_after=2, assigned=base)
        _history(db, sender, far, score=5, minutes=60, count=3, pickup_after=40, assigned=base)
        db.commit()
        t_near = get_courier_trust(db, near.id)
        t_far = get_courier_trust(db, far.id)
    assert t_near["num_timed_deliveries"] == t_far["num_timed_deliveries"] == 3
    assert t_far["model_part"] == pytest.approx(t_near["model_part"], abs=0.01)


def test_schema_upgrade_adds_profile_columns_and_is_repeatable(Session):
    from sqlalchemy import inspect, text
    from Backend.Database.schema_upgrades import apply_schema_upgrades

    engine = Session.kw["bind"]
    with engine.begin() as c:  # simulate an old database without the new columns
        for col in ("age", "vehicle_type", "vehicle_condition"):
            c.execute(text(f"ALTER TABLE users DROP COLUMN {col}"))
    apply_schema_upgrades(engine)
    apply_schema_upgrades(engine)  # second run changes nothing
    cols = {c["name"] for c in inspect(engine).get_columns("users")}
    assert {"age", "vehicle_type", "vehicle_condition"} <= cols


def test_matching_uses_courier_profile_when_trust_is_equal(Session):
    with Session() as db:
        sender = _user(db, "sender")
        fast = _user(db, "driver", age=22, vehicle_type="electric_scooter", vehicle_condition=2)
        slow = _user(db, "driver", age=38, vehicle_type="motorcycle", vehicle_condition=0)
        _offer(db, slow, *PICKUP)
        _offer(db, fast, *PICKUP)
        req = _request(db, sender, window_start=NOW, window_end=NOW + timedelta(hours=2))
        db.commit()
        req_id, fast_id = req.id, fast.id

    with Session() as db:
        asn = match_for_request(db, request_id=req_id)
        assert asn.driver_user_id == fast_id


def _auction_offer(db, driver, price):
    db.add(CourierOffer(
        driver_user_id=driver.id, from_address="x", from_lat=PICKUP[0], from_lon=PICKUP[1],
        window_start=NOW - timedelta(hours=1), window_end=NOW + timedelta(hours=5),
        min_price=price, types=["package"], status="active",
    ))


def test_auction_assigns_and_prefers_trusted_driver(Session):
    from Backend.routes_auction import run_clearing_tick

    with Session() as db:
        sender = _user(db, "sender")
        good = _user(db, "driver")
        bad = _user(db, "driver")
        _history(db, sender, good, score=5, minutes=10, count=20)
        _history(db, sender, bad, score=2, minutes=120, count=20)
        _auction_offer(db, bad, 20)
        _auction_offer(db, good, 20)
        req = _request(db, sender, window_start=NOW, window_end=NOW + timedelta(hours=2), max_price=50)
        db.commit()
        req_id, good_id = req.id, good.id

    with Session() as db:
        res = run_clearing_tick(db)
        assert res["cleared"], res
        asn = db.query(Assignment).filter(Assignment.request_id == req_id).one()
        assert asn.driver_user_id == good_id
        assert asn.agreed_price_cents == 2000


def test_auction_trust_outweighs_small_price_difference(Session):
    from Backend.routes_auction import run_clearing_tick

    with Session() as db:
        sender = _user(db, "sender")
        good = _user(db, "driver")
        bad = _user(db, "driver")
        _history(db, sender, good, score=5, minutes=10, count=20)
        _history(db, sender, bad, score=2, minutes=120, count=20)
        _auction_offer(db, bad, 20)    # 5 NIS cheaper, but much less trusted
        _auction_offer(db, good, 25)
        req = _request(db, sender, window_start=NOW, window_end=NOW + timedelta(hours=2), max_price=50)
        db.commit()
        req_id, good_id = req.id, good.id

    with Session() as db:
        assert run_clearing_tick(db)["cleared"]
        asn = db.query(Assignment).filter(Assignment.request_id == req_id).one()
        assert asn.driver_user_id == good_id


def test_completing_an_assignment_completes_the_request(Session):
    from Backend.routes_assignments import AssignmentStatusUpdateIn, update_assignment_status

    with Session() as db:
        sender = _user(db, "sender")
        d = _user(db, "driver")
        req = _request(db, sender, status="assigned")
        asn = Assignment(request_id=req.id, driver_user_id=d.id, agreed_price_cents=1000,
                         status="created", assigned_at=NOW)
        db.add(asn)
        db.commit()
        asn_id, req_id, courier = str(asn.id), req.id, {"id": d.id}

    expected = {"picked_up": "in_transit", "in_transit": "in_transit", "completed": "completed"}
    for step, req_status in expected.items():
        with Session() as db:
            update_assignment_status(asn_id, AssignmentStatusUpdateIn(status=step), db, me=courier)
        with Session() as db:
            assert str(db.query(Request).filter(Request.id == req_id).one().status) == req_status

    # Completing saved the delivery's ML result on the assignment
    with Session() as db:
        done = db.query(Assignment).filter(Assignment.id == asn_id).one()
        assert done.model_scored_at is not None
        assert done.predicted_min is not None


def test_trust_reads_the_saved_delivery_score(Session):
    """A delivery's score is saved once and read back; old deliveries are not predicted again."""
    from Backend.services.courier_trust import record_delivery_score

    with Session() as db:
        sender = _user(db, "sender")
        a = _user(db, "driver")
        b = _user(db, "driver")
        _history(db, sender, a, score=5, minutes=20, count=1, pickup_after=2)
        _history(db, sender, b, score=5, minutes=20, count=1, pickup_after=2)
        for d in (a, b):
            asn = db.query(Assignment).filter(Assignment.driver_user_id == d.id).one()
            record_delivery_score(asn, db.get(Request, asn.request_id))
        # Same delivery, but a's saved score is changed: the trust score must use the saved value
        saved = db.query(Assignment).filter(Assignment.driver_user_id == a.id).one()
        saved.model_score = 1.0
        db.commit()
        t_a = get_courier_trust(db, a.id)
        t_b = get_courier_trust(db, b.id)
    assert t_a["num_timed_deliveries"] == 1
    assert t_a["model_part"] < t_b["model_part"]



def test_only_the_parties_of_a_delivery_can_act_on_it(Session):
    from fastapi import HTTPException
    from Backend.routes_assignments import (
        AssignmentStatusUpdateIn, RatingIn, confirm_assignment_delivered,
        get_assignment_by_id, rate_driver, update_assignment_status,
    )

    with Session() as db:
        sender, d, stranger = _user(db, "sender"), _user(db, "driver"), _user(db, "sender")
        req = _request(db, sender, status="assigned")
        asn = Assignment(request_id=req.id, driver_user_id=d.id, agreed_price_cents=1000,
                         status="created", assigned_at=NOW)
        db.add(asn)
        db.commit()
        asn_id = str(asn.id)
        sender_me, courier_me, stranger_me = {"id": sender.id}, {"id": d.id}, {"id": stranger.id}

    def refused(call):
        with Session() as db:
            with pytest.raises(HTTPException) as e:
                call(db)
        assert e.value.status_code == 403

    # A stranger can't read it; both parties can, and so can an old app build without a token.
    refused(lambda db: get_assignment_by_id(asn_id, db, me=stranger_me))
    for me in (sender_me, courier_me, None):
        with Session() as db:
            assert get_assignment_by_id(asn_id, db, me=me).assignment_id == asn_id

    # Receipt can't be confirmed before the courier completes the delivery.
    with Session() as db:
        with pytest.raises(HTTPException) as early:
            confirm_assignment_delivered(asn_id, db, me=sender_me)
    assert early.value.status_code == 400

    # Only the courier moves the status.
    picked = AssignmentStatusUpdateIn(status="picked_up")
    refused(lambda db: update_assignment_status(asn_id, picked, db, me=sender_me))
    refused(lambda db: update_assignment_status(asn_id, picked, db, me=stranger_me))
    for step in ("picked_up", "in_transit", "completed"):
        with Session() as db:
            update_assignment_status(asn_id, AssignmentStatusUpdateIn(status=step), db, me=courier_me)

    # Only the customer confirms receipt and rates.
    refused(lambda db: confirm_assignment_delivered(asn_id, db, me=courier_me))
    refused(lambda db: rate_driver(asn_id, RatingIn(score=5), db, me=stranger_me))
    with Session() as db:
        assert get_assignment_by_id(asn_id, db, me=sender_me).customer_confirmed_at is None
        confirm_assignment_delivered(asn_id, db, me=sender_me)
    with Session() as db:
        # Stored without an escrow too, so the app stops offering the confirmation.
        assert get_assignment_by_id(asn_id, db, me=sender_me).customer_confirmed_at is not None
    with Session() as db:
        assert rate_driver(asn_id, RatingIn(score=5), db, me=sender_me)["status"] == "rated"
