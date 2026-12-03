"""Happy-path unit tests for the main PS-041 parking billing rules."""

from datetime import date, datetime
from decimal import Decimal

from parking.billing import BillingEngine
from parking.garage import GarageManager
from parking.interfaces import (
    BayType,
    ExitRequest,
    PaymentMode,
    SessionState,
    VehicleType,
)
from parking.passes import PassManager
from parking.reporting import format_daily_report, format_receipt


def _make_garage() -> GarageManager:
    gm = GarageManager()
    gm.add_level(
        1,
        {
            BayType.TWO_WHEELER: 2,
            BayType.CAR: 2,
            BayType.SUV: 1,
            BayType.EV_CAR: 1,
        },
    )
    return gm


def test_admit_and_bill_regular_car_two_hours():
    """BR-10, BR-25: Regular CAR 2h stay costs Rs 40 + 18% GST = Rs 47.20."""
    gm = _make_garage()
    engine = BillingEngine()
    t0 = datetime(2026, 10, 1, 9, 0)
    visit = gm.admit("KA01AB1234", VehicleType.CAR, is_ev=False, entry_time=t0)
    assert visit.state == SessionState.PARKED
    assert visit.bay_assignment.bay_type == BayType.CAR

    req = ExitRequest(
        plate="KA01AB1234",
        exit_time=datetime(2026, 10, 1, 11, 0),
        payment_mode=PaymentMode.UPI,
    )
    receipt = engine.calculate_bill(visit, req)
    assert receipt.parking_idle_subtotal == Decimal("40.00")
    assert receipt.gst_18 == Decimal("7.20")
    assert receipt.grand_total == Decimal("47.20")
    assert "GST @ 18% (Parking)" in format_receipt(receipt)


def test_grace_period_happy_path():
    """BR-08: Regular exit within 15 minutes is free."""
    gm = _make_garage()
    engine = BillingEngine()
    visit = gm.admit("KA01GR0001", VehicleType.CAR, False, datetime(2026, 10, 1, 10, 0))
    receipt = engine.calculate_bill(
        visit,
        ExitRequest("KA01GR0001", datetime(2026, 10, 1, 10, 12), PaymentMode.CASH),
    )
    assert receipt.grand_total == Decimal("0.00")


def test_ev_charging_and_separate_gst_lines():
    """BR-01, BR-21, BR-25, BR-26: EV energy billed at Rs 18/kWh with 5% GST."""
    gm = _make_garage()
    engine = BillingEngine()
    visit = gm.admit("KA01EV0001", VehicleType.CAR, True, datetime(2026, 10, 1, 10, 0))
    assert visit.bay_assignment.bay_type == BayType.EV_CAR
    assert visit.bay_assignment.can_charge is True

    gm.record_charge("KA01EV0001", Decimal("10.0"), datetime(2026, 10, 1, 11, 0))
    receipt = engine.calculate_bill(
        visit,
        ExitRequest("KA01EV0001", datetime(2026, 10, 1, 12, 0), PaymentMode.CARD),
    )
    assert receipt.parking_idle_subtotal == Decimal("40.00")
    assert receipt.gst_18 == Decimal("7.20")
    assert receipt.ev_energy_subtotal == Decimal("180.00")
    assert receipt.gst_5 == Decimal("9.00")
    assert receipt.grand_total == Decimal("236.20")


def test_monthly_pass_daytime_and_daily_report():
    """BR-17, BR-18, BR-27: Monthly pass covers 06:00-23:00 and appears in daily report."""
    gm = _make_garage()
    pm = PassManager()
    engine = BillingEngine()
    p = pm.issue("P-01", "KA01PS0001", VehicleType.CAR, date(2026, 10, 1))
    assert p.price_paid == Decimal("2500.00")

    visit = gm.admit("KA01PS0001", VehicleType.CAR, False, datetime(2026, 10, 1, 9, 0))
    receipt = engine.calculate_bill(
        visit,
        ExitRequest("KA01PS0001", datetime(2026, 10, 1, 17, 0), PaymentMode.CASH, pass_id="P-01"),
        pm,
    )
    assert receipt.grand_total == Decimal("0.00")
    assert receipt.pass_applied == "P-01"

    report = format_daily_report(date(2026, 10, 1), [receipt])
    assert "Paid Visits      : 1" in report
    assert "Total Collected         : Rs 0.00" in report
