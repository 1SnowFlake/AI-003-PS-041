"""Table-driven tests for billing, passes, EV charging, GST, and payments (BR-08..BR-28)."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from parking.billing import BillingEngine
from parking.interfaces import (
    BayAssignment,
    BayType,
    ExitRequest,
    PassStatus,
    PaymentMode,
    SessionState,
    VehicleType,
    Visit,
)
from parking.passes import PassManager, calculate_prorated_price


def _visit(
    plate: str,
    vehicle_type: VehicleType,
    entry: datetime,
    is_ev: bool = False,
    bay_type: BayType | None = None,
    kwh_used: Decimal = Decimal("0"),
    charge_complete: datetime | None = None,
) -> Visit:
    bt = bay_type or (BayType.EV_CAR if is_ev else BayType(vehicle_type.value))
    return Visit(
        visit_id="VIS-TEST",
        plate=plate,
        vehicle_type=vehicle_type,
        is_ev=is_ev,
        entry_time=entry,
        state=SessionState.PARKED,
        bay_assignment=BayAssignment(
            bay_id="L1-TEST-001",
            level=1,
            bay_type=bt,
            can_charge=(bt == BayType.EV_CAR and is_ev),
        ),
        kwh_used=kwh_used,
        charge_complete_time=charge_complete,
    )


@pytest.mark.parametrize(
    "minutes,expected_total",
    [
        (0, Decimal("0.00")),
        (15, Decimal("0.00")),   # BR-08 exact 15-min boundary
        (16, Decimal("47.20")),  # 16m -> 1h CAR slab Rs 40 + 18% GST
    ],
)
def test_br08_grace_period_boundaries(minutes: int, expected_total: Decimal):
    """BR-08: Regular exit <= 15 min is free; 16 min is billed."""
    from datetime import timedelta

    engine = BillingEngine()
    entry = datetime(2026, 10, 1, 10, 0)
    v = _visit("KA01GR01", VehicleType.CAR, entry)
    r = engine.calculate_bill(v, ExitRequest("KA01GR01", entry + timedelta(minutes=minutes), PaymentMode.CASH))
    assert r.grand_total == expected_total


def test_br09_grace_ignored_for_lost_ticket_and_pass():
    """BR-09: Lost ticket and monthly pass exits ignore the 15-minute grace window."""
    engine = BillingEngine()
    pm = PassManager()
    pm.issue("P-GR", "KA01PS99", VehicleType.CAR, date(2026, 10, 1))

    v_lost = _visit("KA01LT99", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r_lost = engine.calculate_bill(
        v_lost,
        ExitRequest("KA01LT99", datetime(2026, 10, 1, 10, 10), PaymentMode.CASH, lost_ticket=True),
    )
    assert r_lost.grand_total == Decimal("590.00")

    # 10 min outside 06:00-23:00 window (23:05 to 23:15) still bills 1h = Rs 40 + GST
    v_pass = _visit("KA01PS99", VehicleType.CAR, datetime(2026, 10, 1, 23, 5))
    r_pass = engine.calculate_bill(
        v_pass,
        ExitRequest("KA01PS99", datetime(2026, 10, 1, 23, 15), PaymentMode.UPI, pass_id="P-GR"),
        pm,
    )
    assert r_pass.grand_total == Decimal("47.20")


@pytest.mark.parametrize(
    "vtype,hours,mins,expected_base",
    [
        (VehicleType.CAR, 2, 0, Decimal("40.00")),     # BR-10 exact 2h
        (VehicleType.CAR, 2, 1, Decimal("70.00")),     # BR-10 2h01m -> 3rd hour
        (VehicleType.CAR, 12, 0, Decimal("300.00")),   # BR-13 24h cap
        (VehicleType.CAR, 26, 0, Decimal("340.00")),   # BR-13 26h across 2 blocks
        (VehicleType.SUV, 2, 0, Decimal("60.00")),     # BR-11 1.5x CAR
        (VehicleType.SUV, 3, 0, Decimal("105.00")),    # BR-11 60 + 45
        (VehicleType.SUV, 12, 0, Decimal("450.00")),   # BR-11 SUV cap 450
        (VehicleType.TWO_WHEELER, 2, 0, Decimal("15.00")),   # BR-12 exact 2h
        (VehicleType.TWO_WHEELER, 4, 30, Decimal("45.00")),  # BR-12 15 + 3*10
        (VehicleType.TWO_WHEELER, 10, 0, Decimal("80.00")),  # BR-13 2W cap 80
    ],
)
def test_br10_br11_br12_br13_slabs_and_24h_blocks(
    vtype: VehicleType, hours: int, mins: int, expected_base: Decimal
):
    """BR-10, BR-11, BR-12, BR-13: Slab rates, 2h01m step, 24h caps, and 26h multi-block stays."""
    from datetime import timedelta

    engine = BillingEngine()
    entry = datetime(2026, 10, 1, 10, 0)
    exit_dt = entry + timedelta(hours=hours, minutes=mins)
    v = _visit("KA01SL01", vtype, entry)
    r = engine.calculate_bill(v, ExitRequest("KA01SL01", exit_dt, PaymentMode.CARD))
    assert r.parking_idle_subtotal == expected_base


@pytest.mark.parametrize(
    "vtype,entry,exit_dt,expected_base",
    [
        # 19:59 misses night rate -> 13h CAR capped at Rs 300
        (VehicleType.CAR, datetime(2026, 10, 1, 19, 59), datetime(2026, 10, 2, 8, 59), Decimal("300.00")),
        # 20:00 qualifies -> flat Rs 150
        (VehicleType.CAR, datetime(2026, 10, 1, 20, 0), datetime(2026, 10, 2, 8, 59), Decimal("150.00")),
        # 09:00 exact exit is NOT before 09:00 -> slab cap Rs 300
        (VehicleType.CAR, datetime(2026, 10, 1, 20, 0), datetime(2026, 10, 2, 9, 0), Decimal("300.00")),
        # Early-morning 01:00 -> 07:30 qualifies -> Rs 150
        (VehicleType.CAR, datetime(2026, 10, 2, 1, 0), datetime(2026, 10, 2, 7, 30), Decimal("150.00")),
        # Short night stay (1h = Rs 40 < Rs 150) pays lower slab Rs 40
        (VehicleType.CAR, datetime(2026, 10, 1, 22, 0), datetime(2026, 10, 1, 23, 0), Decimal("40.00")),
        # SUV night flat Rs 225; TWO_WHEELER night flat Rs 50
        (VehicleType.SUV, datetime(2026, 10, 1, 20, 0), datetime(2026, 10, 2, 8, 0), Decimal("225.00")),
        (VehicleType.TWO_WHEELER, datetime(2026, 10, 1, 20, 0), datetime(2026, 10, 2, 8, 0), Decimal("50.00")),
    ],
)
def test_br14_night_rate_boundaries(
    vtype: VehicleType, entry: datetime, exit_dt: datetime, expected_base: Decimal
):
    """BR-14: Night rate applies only for [20:00..06:00] entry and < 09:00 exit when cheaper."""
    engine = BillingEngine()
    v = _visit("KA01NT01", vtype, entry)
    r = engine.calculate_bill(v, ExitRequest("KA01NT01", exit_dt, PaymentMode.UPI))
    assert r.parking_idle_subtotal == expected_base


def test_br15_br16_lost_ticket_min_higher_and_unknown_plate():
    """BR-15, BR-16: Lost ticket charges max(actual, min); unknown plate returns explicit error."""
    from parking.cli import GarageCommandRunner

    engine = BillingEngine()
    # 2h CAR -> max(40, 500) = 500
    v_short = _visit("KA01LT01", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r_short = engine.calculate_bill(
        v_short, ExitRequest("KA01LT01", datetime(2026, 10, 1, 12, 0), PaymentMode.CASH, lost_ticket=True)
    )
    assert r_short.parking_idle_subtotal == Decimal("500.00")

    # 48h CAR -> 600 > 500 -> charges actual 600
    v_long = _visit("KA01LT02", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r_long = engine.calculate_bill(
        v_long, ExitRequest("KA01LT02", datetime(2026, 10, 3, 10, 0), PaymentMode.CASH, lost_ticket=True)
    )
    assert r_long.parking_idle_subtotal == Decimal("600.00")

    # Unknown plate via CLI runner (BR-16)
    runner = GarageCommandRunner()
    out = runner.execute_line("EXIT KA99UNKNOWN 2026-10-01T12:00 CASH LOST=YES")
    assert out == "ERROR: UNKNOWN_PLATE_LOST_TICKET for KA99UNKNOWN"


def test_br17_br18_pass_prorate_30th_and_outside_window_and_night_combined():
    """BR-17, BR-18: Mid-month pro-rating on 30th of 31-day month, 05:30-23:30, and night+cap+pass."""
    # Day 30 of July (31 days): 2 remaining days -> ceil(2500 * 2 / 30) = 167
    assert calculate_prorated_price(Decimal("2500.00"), date(2026, 7, 30)) == Decimal("167.00")
    assert calculate_prorated_price(Decimal("800.00"), date(2026, 7, 30)) == Decimal("54.00")
    assert calculate_prorated_price(Decimal("2500.00"), date(2026, 7, 1)) == Decimal("2500.00")

    pm = PassManager()
    pm.issue("P-10", "KA01PS10", VehicleType.CAR, date(2026, 10, 1))
    engine = BillingEngine()

    # Pass holder 05:30 to 23:30 -> 30m + 30m = 60m uncovered -> Rs 40 + GST = Rs 47.20
    v1 = _visit("KA01PS10", VehicleType.CAR, datetime(2026, 10, 1, 5, 30))
    r1 = engine.calculate_bill(
        v1, ExitRequest("KA01PS10", datetime(2026, 10, 1, 23, 30), PaymentMode.UPI, pass_id="P-10"), pm
    )
    assert r1.parking_idle_subtotal == Decimal("40.00")
    assert r1.grand_total == Decimal("47.20")

    # Night rate + slab cap + pass coverage combined: 20:00 -> 08:30 next day = Rs 150 + GST = Rs 177.00
    v2 = _visit("KA01PS10", VehicleType.CAR, datetime(2026, 10, 2, 20, 0))
    r2 = engine.calculate_bill(
        v2, ExitRequest("KA01PS10", datetime(2026, 10, 3, 8, 30), PaymentMode.UPI, pass_id="P-10"), pm
    )
    assert r2.parking_idle_subtotal == Decimal("150.00")
    assert r2.grand_total == Decimal("177.00")


def test_br19_br20_pass_misuse_and_suspension_and_renewal():
    """BR-19, BR-20: 1st misuse adds Rs 100; 2nd misuse suspends pass; renewal restores next month."""
    pm = PassManager()
    p = pm.issue("P-20", "KA01REAL", VehicleType.CAR, date(2026, 10, 1))
    engine = BillingEngine()

    # Misuse #1
    v1 = _visit("KA01FAKE1", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r1 = engine.calculate_bill(
        v1, ExitRequest("KA01FAKE1", datetime(2026, 10, 1, 12, 0), PaymentMode.CASH, pass_id="P-20"), pm
    )
    assert r1.parking_idle_subtotal == Decimal("140.00")
    assert p.misuse_count == 1
    assert p.status == PassStatus.ACTIVE

    # Misuse #2 -> SUSPENDED
    v2 = _visit("KA01FAKE2", VehicleType.CAR, datetime(2026, 10, 2, 10, 0))
    r2 = engine.calculate_bill(
        v2, ExitRequest("KA01FAKE2", datetime(2026, 10, 2, 12, 0), PaymentMode.CASH, pass_id="P-20"), pm
    )
    assert r2.parking_idle_subtotal == Decimal("140.00")
    assert p.misuse_count == 2
    assert p.status == PassStatus.SUSPENDED

    # Real owner blocked while suspended
    v3 = _visit("KA01REAL", VehicleType.CAR, datetime(2026, 10, 3, 10, 0))
    r3 = engine.calculate_bill(
        v3, ExitRequest("KA01REAL", datetime(2026, 10, 3, 12, 0), PaymentMode.UPI, pass_id="P-20"), pm
    )
    assert r3.pass_applied == "NONE"
    assert "PASS_SUSPENDED:P-20" in r3.notes
    assert r3.parking_idle_subtotal == Decimal("40.00")

    # Renewal for next month clears suspension
    pm.renew("P-20", date(2026, 11, 1))
    assert p.status == PassStatus.ACTIVE
    assert p.misuse_count == 0


@pytest.mark.parametrize(
    "idle_mins,expected_idle",
    [
        (120, Decimal("0.00")),    # BR-22 exact 120m boundary
        (121, Decimal("2.00")),    # 121m -> 1 chargeable minute
        (320, Decimal("400.00")),  # 200m * 2 = 400 cap
        (450, Decimal("400.00")),  # capped at 400
    ],
)
def test_br21_br22_ev_energy_and_idle_boundaries(idle_mins: int, expected_idle: Decimal):
    """BR-21, BR-22: EV energy Rs 18/kWh (5% GST) and idle fee Rs 2/min after 120m, capped at Rs 400."""
    from datetime import timedelta

    engine = BillingEngine()
    entry = datetime(2026, 10, 1, 9, 0)
    full_at = datetime(2026, 10, 1, 10, 0)
    exit_dt = full_at + timedelta(minutes=idle_mins)
    v = _visit("KA01EV99", VehicleType.CAR, entry, is_ev=True, kwh_used=Decimal("10"), charge_complete=full_at)
    r = engine.calculate_bill(v, ExitRequest("KA01EV99", exit_dt, PaymentMode.CARD))

    assert r.ev_energy_subtotal == Decimal("180.00")
    assert r.gst_5 == Decimal("9.00")
    idle_lines = [ln for ln in r.lines if ln.code == "EV_IDLE"]
    actual_idle = idle_lines[0].amount if idle_lines else Decimal("0.00")
    assert actual_idle == expected_idle


def test_br23_br24_overstay_flag_and_pass_exemption():
    """BR-23, BR-24: >72h flags OVERSTAY; non-pass billed Rs 100/day from day 4, pass Rs 0."""
    engine = BillingEngine()
    pm = PassManager()
    pm.issue("P-OS", "KA01OSPASS", VehicleType.CAR, date(2026, 10, 1))

    # Exactly 72h -> NOT flagged
    v72 = _visit("KA01OS72", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r72 = engine.calculate_bill(v72, ExitRequest("KA01OS72", datetime(2026, 10, 4, 10, 0), PaymentMode.CASH))
    assert r72.overstay_flagged is False

    # 72h 01m non-pass -> flagged + Rs 100 surcharge (3x300 + 40 + 100 = 1040)
    v73 = _visit("KA01OS73", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r73 = engine.calculate_bill(v73, ExitRequest("KA01OS73", datetime(2026, 10, 4, 10, 1), PaymentMode.CASH))
    assert r73.overstay_flagged is True
    assert r73.parking_idle_subtotal == Decimal("1040.00")

    # 75h pass holder -> flagged OVERSTAY, Rs 0 overstay fee
    v_pass = _visit("KA01OSPASS", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r_pass = engine.calculate_bill(
        v_pass, ExitRequest("KA01OSPASS", datetime(2026, 10, 4, 13, 0), PaymentMode.UPI, pass_id="P-OS"), pm
    )
    assert r_pass.overstay_flagged is True
    assert all(ln.code != "OVERSTAY" for ln in r_pass.lines)


def test_br25_br26_gst_separation_and_rounding():
    """BR-25, BR-26: 18% GST on parking+idle and 5% GST on EV energy printed separately with half-up."""
    engine = BillingEngine()
    # 1.5 kWh * 18 = 27.00 -> 5% GST = 1.35; parking 40 + idle 2 = 42 -> 18% GST = 7.56
    # Use 1.55 kWh -> 27.90 * 0.05 = 1.395 -> ROUND_HALF_UP -> 1.40
    v = _visit(
        "KA01GST1",
        VehicleType.CAR,
        datetime(2026, 10, 1, 9, 0),
        is_ev=True,
        kwh_used=Decimal("1.55"),
        charge_complete=datetime(2026, 10, 1, 9, 30),
    )
    r = engine.calculate_bill(v, ExitRequest("KA01GST1", datetime(2026, 10, 1, 10, 30), PaymentMode.UPI))
    assert r.ev_energy_subtotal == Decimal("27.90")
    assert r.gst_5 == Decimal("1.40")
    assert r.parking_idle_subtotal == Decimal("40.00")
    assert r.gst_18 == Decimal("7.20")
    assert r.grand_total == Decimal("76.50")


def test_br27_br28_payment_modes_partial_and_wallet_balance():
    """BR-27, BR-28: Partial payment and insufficient wallet balance are rejected cleanly."""
    engine = BillingEngine()
    v = _visit("KA01PAY1", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))

    # Partial payment rejected (BR-27)
    with pytest.raises(ValueError, match="PARTIAL_PAYMENT_NOT_ALLOWED"):
        engine.calculate_bill(
            v,
            ExitRequest(
                "KA01PAY1",
                datetime(2026, 10, 1, 12, 0),
                PaymentMode.CASH,
                amount_paid=Decimal("40.00"),
            ),
        )

    # Insufficient wallet balance rejected (BR-28)
    with pytest.raises(ValueError, match="INSUFFICIENT_WALLET_BALANCE"):
        engine.calculate_bill(
            v,
            ExitRequest(
                "KA01PAY1",
                datetime(2026, 10, 1, 12, 0),
                PaymentMode.WALLET,
                wallet_balance=Decimal("47.19"),
            ),
        )

    # Exact wallet balance succeeds
    r = engine.calculate_bill(
        v,
        ExitRequest(
            "KA01PAY1",
            datetime(2026, 10, 1, 12, 0),
            PaymentMode.WALLET,
            wallet_balance=Decimal("47.20"),
        ),
    )
    assert r.grand_total == Decimal("47.20")


def test_defensive_errors_expired_pass_and_bad_timestamps():
    """Verify clear error outcomes for expired pass, missing pass, and invalid exit_time."""
    pm = PassManager()
    pm.issue("P-EXP", "KA01EX01", VehicleType.CAR, date(2026, 9, 1))
    engine = BillingEngine()

    v = _visit("KA01EX01", VehicleType.CAR, datetime(2026, 10, 1, 10, 0))
    r = engine.calculate_bill(
        v, ExitRequest("KA01EX01", datetime(2026, 10, 1, 12, 0), PaymentMode.CASH, pass_id="P-EXP"), pm
    )
    assert "PASS_EXPIRED:P-EXP" in r.notes
    assert pm.passes["P-EXP"].status == PassStatus.EXPIRED

    with pytest.raises(ValueError, match="exit_time cannot be earlier than entry_time"):
        engine.calculate_bill(
            v, ExitRequest("KA01EX01", datetime(2026, 10, 1, 9, 0), PaymentMode.CASH)
        )
