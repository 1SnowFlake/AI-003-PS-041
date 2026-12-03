"""Tests for garage bay allocation, capacity, and reservations (BR-01..BR-07)."""

from datetime import datetime
from decimal import Decimal

import pytest

from parking.billing import BillingEngine
from parking.garage import GarageManager
from parking.interfaces import (
    BayType,
    ExitRequest,
    PaymentMode,
    SessionState,
    VehicleType,
)


def _small_garage() -> GarageManager:
    gm = GarageManager()
    gm.add_level(
        1,
        {
            BayType.TWO_WHEELER: 1,
            BayType.CAR: 1,
            BayType.SUV: 1,
            BayType.EV_CAR: 1,
        },
    )
    return gm


def test_br01_ev_prefers_ev_bay_and_falls_back_without_charging():
    """BR-01: EV CAR prefers EV_CAR, falls back to CAR (no charging); EV SUV falls back to SUV."""
    gm = _small_garage()
    t0 = datetime(2026, 10, 1, 9, 0)

    ev1 = gm.admit("EV01", VehicleType.CAR, True, t0)
    assert ev1.bay_assignment.bay_type == BayType.EV_CAR
    assert ev1.bay_assignment.can_charge is True

    ev2 = gm.admit("EV02", VehicleType.CAR, True, t0)
    assert ev2.bay_assignment.bay_type == BayType.CAR
    assert ev2.bay_assignment.can_charge is False

    ev3 = gm.admit("EV03", VehicleType.SUV, True, t0)
    assert ev3.bay_assignment.bay_type == BayType.SUV
    assert ev3.bay_assignment.can_charge is False

    with pytest.raises(ValueError, match="EV_CHARGING_NOT_AVAILABLE"):
        gm.record_charge("EV02", Decimal("5.0"), t0)


def test_br02_non_ev_car_overflows_suv_then_ev_bay():
    """BR-02: Non-EV CAR tries CAR -> SUV -> EV_CAR only when both CAR and SUV are full."""
    gm = _small_garage()
    t0 = datetime(2026, 10, 1, 9, 0)

    c1 = gm.admit("C1", VehicleType.CAR, False, t0)
    assert c1.bay_assignment.bay_type == BayType.CAR

    c2 = gm.admit("C2", VehicleType.CAR, False, t0)
    assert c2.bay_assignment.bay_type == BayType.SUV
    assert c2.bay_assignment.ev_bay_surcharge == Decimal("0.00")

    c3 = gm.admit("C3", VehicleType.CAR, False, t0)
    assert c3.bay_assignment.bay_type == BayType.EV_CAR
    assert c3.bay_assignment.ev_bay_surcharge == Decimal("50.00")


def test_br03_non_ev_in_ev_bay_keeps_surcharge_when_car_bay_frees():
    """BR-03: Non-EV car in EV bay keeps Rs 50 surcharge even if CAR bay frees before exit."""
    gm = _small_garage()
    engine = BillingEngine()
    t0 = datetime(2026, 10, 1, 10, 0)

    gm.admit("C1", VehicleType.CAR, False, t0)
    gm.admit("S1", VehicleType.SUV, False, t0)
    c_ev = gm.admit("C_EV", VehicleType.CAR, False, t0)
    assert c_ev.bay_assignment.bay_type == BayType.EV_CAR

    # CAR bay frees up at 10:15, well before C_EV exits at 12:00
    gm.release_visit("C1")
    assert gm.free_count(BayType.CAR) == 1

    receipt = engine.calculate_bill(
        c_ev,
        ExitRequest("C_EV", datetime(2026, 10, 1, 12, 0), PaymentMode.CASH),
    )
    # 40 slab + 50 surcharge = 90; 18% GST = 16.20; total = 106.20
    assert receipt.parking_idle_subtotal == Decimal("90.00")
    assert receipt.gst_18 == Decimal("16.20")
    assert receipt.grand_total == Decimal("106.20")


def test_br04_suv_never_uses_car_bay():
    """BR-04: SUVs cannot use CAR bays even when CAR bays are open."""
    gm = GarageManager()
    gm.add_level(1, {BayType.CAR: 5, BayType.SUV: 1})
    t0 = datetime(2026, 10, 1, 10, 0)

    assert gm.admit("S1", VehicleType.SUV, False, t0).state == SessionState.PARKED
    rejected = gm.admit("S2", VehicleType.SUV, False, t0)
    assert rejected.state == SessionState.REJECTED


def test_br05_two_wheeler_uses_only_two_wheeler_bay():
    """BR-05: TWO_WHEELERs use only TWO_WHEELER bays even if CAR bays are free."""
    gm = _small_garage()
    t0 = datetime(2026, 10, 1, 10, 0)

    assert gm.admit("TW1", VehicleType.TWO_WHEELER, False, t0).state == SessionState.PARKED
    rejected = gm.admit("TW2", VehicleType.TWO_WHEELER, False, t0)
    assert rejected.state == SessionState.REJECTED


def test_br06_br07_capacity_rejection_and_reserved_override_fee():
    """BR-06, BR-07: Full garage rejects unreserved vehicle, admits reserved at Rs 20/hour."""
    gm = GarageManager()
    gm.add_level(1, {BayType.CAR: 1})
    engine = BillingEngine()
    t0 = datetime(2026, 10, 1, 10, 0)

    gm.admit("C1", VehicleType.CAR, False, t0)
    assert gm.admit("NO_RES", VehicleType.CAR, False, t0).state == SessionState.REJECTED

    gm.add_reservation("RES01", datetime(2026, 10, 1, 10, 0))
    res_visit = gm.admit("RES01", VehicleType.CAR, False, datetime(2026, 10, 1, 10, 15))
    assert res_visit.state == SessionState.PARKED
    assert res_visit.reserved is True

    # 2h 15m = 3 started hours -> slab 70 + reserved 3*20=60 -> 130; GST 18% = 23.40; total = 153.40
    receipt = engine.calculate_bill(
        res_visit,
        ExitRequest("RES01", datetime(2026, 10, 1, 12, 30), PaymentMode.CARD),
    )
    assert receipt.parking_idle_subtotal == Decimal("130.00")
    assert receipt.gst_18 == Decimal("23.40")
    assert receipt.grand_total == Decimal("153.40")
