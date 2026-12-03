"""Billing rule pipeline and pure rule functions for PS-041."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable, Optional

from parking.interfaces import (
    DEFAULT_TARIFFS,
    BayType,
    BillingContext,
    BillLine,
    ExitRequest,
    PaymentMode,
    Receipt,
    TariffRule,
    VehicleType,
    Visit,
)
from parking.passes import PassManager

GST_PARKING_RATE = Decimal("0.18")
GST_EV_ENERGY_RATE = Decimal("0.05")
EV_ENERGY_RATE_PER_KWH = Decimal("18.00")
EV_IDLE_FREE_MINUTES = 120
EV_IDLE_RATE_PER_MIN = Decimal("2.00")
EV_IDLE_CAP = Decimal("400.00")
GRACE_LIMIT_MINUTES = 15
OVERSTAY_LIMIT_MINUTES = 72 * 60
OVERSTAY_DAILY_FEE = Decimal("100.00")
RESERVED_HOURLY_FEE = Decimal("20.00")
PASS_MISUSE_FEE = Decimal("100.00")

RuleFn = Callable[[BillingContext], None]


def round_money(amount: Decimal) -> Decimal:
    """Round monetary amounts to 2 decimal places using half-up rounding."""
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def minutes_between(start: datetime, end: datetime) -> int:
    """Compute whole ceiling minutes between start and end timestamps."""
    if end < start:
        raise ValueError("exit_time cannot be earlier than entry_time")
    total_seconds = int((end - start).total_seconds())
    return (total_seconds + 59) // 60 if total_seconds > 0 else 0


def split_into_24h_blocks(
    entry_time: datetime, exit_time: datetime
) -> list[tuple[datetime, datetime]]:
    """Split a stay into consecutive 24-hour blocks anchored at entry_time (BR-13)."""
    if exit_time <= entry_time:
        return [(entry_time, exit_time)]
    blocks: list[tuple[datetime, datetime]] = []
    cursor = entry_time
    while cursor < exit_time:
        block_end = min(exit_time, cursor + timedelta(hours=24))
        blocks.append((cursor, block_end))
        cursor = block_end
    return blocks


def uncovered_minutes_in_interval(start: datetime, end: datetime) -> int:
    """Return minutes inside [start, end) outside the 06:00-23:00 pass window (BR-18)."""
    if end <= start:
        return 0
    uncovered_seconds = 0
    day = start.date()
    while day <= end.date():
        windows = (
            (datetime.combine(day, time(0, 0)), datetime.combine(day, time(6, 0))),
            (datetime.combine(day, time(23, 0)), datetime.combine(day + timedelta(days=1), time(0, 0))),
        )
        for win_start, win_end in windows:
            overlap_start = max(start, win_start)
            overlap_end = min(end, win_end)
            if overlap_end > overlap_start:
                uncovered_seconds += int((overlap_end - overlap_start).total_seconds())
        day += timedelta(days=1)
    return (uncovered_seconds + 59) // 60 if uncovered_seconds > 0 else 0


def compute_block_slab_fee(minutes: int, tariff: TariffRule) -> Decimal:
    """Compute slab fee for one 24h block and apply the daily cap (BR-10..BR-13)."""
    if minutes <= 0:
        return Decimal("0.00")
    started_hours = (minutes + 59) // 60
    if started_hours <= 2:
        raw = tariff.first_2h
    else:
        raw = tariff.first_2h + Decimal(started_hours - 2) * tariff.extra_per_hour
    return min(raw, tariff.cap_24h)


def is_night_rate_eligible(entry_time: datetime, exit_time: datetime) -> bool:
    """Check if stay qualifies for the overnight flat rate (BR-14)."""
    if minutes_between(entry_time, exit_time) >= 24 * 60:
        return False
    entry_t = entry_time.time()
    if entry_t >= time(20, 0):
        cutoff = datetime.combine(entry_time.date() + timedelta(days=1), time(9, 0))
        return exit_time < cutoff
    if entry_t <= time(6, 0):
        cutoff = datetime.combine(entry_time.date(), time(9, 0))
        return exit_time < cutoff
    return False


def apply_grace_rule(ctx: BillingContext) -> None:
    """Waive base parking for regular exits within 15 minutes inclusive (BR-08, BR-09)."""
    if ctx.exit_request.lost_ticket or ctx.has_valid_pass:
        return  # BR-09: lost-ticket and pass exits ignore grace
    if ctx.total_minutes <= GRACE_LIMIT_MINUTES:
        ctx.grace_applied = True
        ctx.base_parking_fee = Decimal("0.00")


def apply_pass_window_rule(ctx: BillingContext) -> None:
    """Strip pass-covered 06:00-23:00 minutes per 24h block before slab pricing (BR-18)."""
    if ctx.grace_applied:
        ctx.billable_blocks = []
        return
    blocks = split_into_24h_blocks(ctx.visit.entry_time, ctx.exit_request.exit_time)
    if ctx.has_valid_pass:
        ctx.billable_blocks = [uncovered_minutes_in_interval(s, e) for s, e in blocks]
    else:
        ctx.billable_blocks = [minutes_between(s, e) for s, e in blocks]


def apply_slabs_and_cap_rule(ctx: BillingContext) -> None:
    """Compute and sum capped 24h-block slab fees (BR-10, BR-11, BR-12, BR-13)."""
    if ctx.grace_applied:
        return
    ctx.slab_fee = sum(
        (compute_block_slab_fee(mins, ctx.tariff) for mins in ctx.billable_blocks),
        Decimal("0.00"),
    )
    ctx.base_parking_fee = ctx.slab_fee


def apply_night_rate_rule(ctx: BillingContext) -> None:
    """Use flat night rate instead of slabs if stay qualifies and it is lower (BR-14)."""
    if ctx.grace_applied or ctx.base_parking_fee <= Decimal("0.00"):
        return
    if is_night_rate_eligible(ctx.visit.entry_time, ctx.exit_request.exit_time):
        ctx.base_parking_fee = min(ctx.slab_fee, ctx.tariff.night_flat)


def apply_lost_ticket_rule(ctx: BillingContext) -> None:
    """Enforce minimum charge for lost-ticket exits (BR-15)."""
    if ctx.exit_request.lost_ticket:
        ctx.base_parking_fee = max(ctx.base_parking_fee, ctx.tariff.lost_ticket_min)


def apply_surcharges_and_overstay_rule(ctx: BillingContext) -> None:
    """Add EV-bay, reservation, pass misuse, and overstay surcharges (BR-03, BR-07, BR-19, BR-23, BR-24)."""
    bay = ctx.visit.bay_assignment
    if bay is not None and bay.ev_bay_surcharge > Decimal("0.00"):
        ctx.surcharges.append(
            BillLine(
                code="EV_BAY_SURCHARGE",
                description="Non-EV car in EV bay surcharge (BR-03)",
                amount=round_money(bay.ev_bay_surcharge),
                gst_rate=GST_PARKING_RATE,
                br_id="BR-03",
            )
        )
    if ctx.visit.reserved:
        hours = max(1, (ctx.total_minutes + 59) // 60)
        res_fee = Decimal(hours) * RESERVED_HOURLY_FEE
        ctx.surcharges.append(
            BillLine(
                code="RESERVED_BAY",
                description=f"Reserved bay fee ({hours}h x Rs 20) (BR-07)",
                amount=round_money(res_fee),
                gst_rate=GST_PARKING_RATE,
                br_id="BR-07",
            )
        )
    if ctx.misuse_triggered:
        ctx.surcharges.append(
            BillLine(
                code="PASS_MISUSE",
                description="Monthly pass misuse surcharge (BR-19)",
                amount=PASS_MISUSE_FEE,
                gst_rate=GST_PARKING_RATE,
                br_id="BR-19",
            )
        )
    if ctx.total_minutes > OVERSTAY_LIMIT_MINUTES:
        ctx.overstay_flagged = True  # BR-23: flag stays > 72h
        ctx.notes.append("OVERSTAY")
        if not ctx.has_valid_pass:
            extra_days = ((ctx.total_minutes - OVERSTAY_LIMIT_MINUTES) + 1439) // 1440
            fee = Decimal(extra_days) * OVERSTAY_DAILY_FEE
            ctx.surcharges.append(
                BillLine(
                    code="OVERSTAY",
                    description=f"Overstay surcharge ({extra_days} day(s) from day 4) (BR-24)",
                    amount=round_money(fee),
                    gst_rate=GST_PARKING_RATE,
                    br_id="BR-24",
                )
            )


def apply_ev_charges_rule(ctx: BillingContext) -> None:
    """Compute EV energy fee and post-100% idle penalty (BR-21, BR-22)."""
    if ctx.visit.kwh_used > Decimal("0"):
        ctx.ev_energy_fee = round_money(ctx.visit.kwh_used * EV_ENERGY_RATE_PER_KWH)
    if ctx.visit.charge_complete_time is not None:
        idle_minutes = max(
            0,
            minutes_between(ctx.visit.charge_complete_time, ctx.exit_request.exit_time),
        )
        chargeable = max(0, idle_minutes - EV_IDLE_FREE_MINUTES)
        if chargeable > 0:
            ctx.ev_idle_fee = min(EV_IDLE_CAP, Decimal(chargeable) * EV_IDLE_RATE_PER_MIN)


# Ordered rule pipeline: each function operates on BillingContext in strict order.
# Pass validation happens just before the pipeline so BR-09 and BR-18 know pass status.
RULE_PIPELINE: list[RuleFn] = [
    apply_grace_rule,
    apply_pass_window_rule,
    apply_slabs_and_cap_rule,
    apply_night_rate_rule,
    apply_lost_ticket_rule,
    apply_surcharges_and_overstay_rule,
    apply_ev_charges_rule,
]


def _base_parking_line(ctx: BillingContext) -> BillLine:
    """Create the primary parking line item matching which rule determined base fee."""
    amount = round_money(ctx.base_parking_fee)
    if ctx.grace_applied:
        return BillLine("GRACE_FREE", "Grace period <= 15 min (BR-08)", amount, GST_PARKING_RATE, "BR-08")
    if ctx.exit_request.lost_ticket:
        return BillLine("LOST_TICKET", "Lost ticket parking fee (BR-15)", amount, GST_PARKING_RATE, "BR-15")
    if ctx.has_valid_pass and amount == Decimal("0.00"):
        return BillLine("PASS_COVERED", "Covered by monthly pass 06:00-23:00 (BR-18)", amount, GST_PARKING_RATE, "BR-18")
    if amount < ctx.slab_fee:
        return BillLine("NIGHT_RATE", "Overnight flat rate (BR-14)", amount, GST_PARKING_RATE, "BR-14")
    if ctx.has_valid_pass:
        return BillLine("PASS_OUTSIDE", "Outside pass window 06:00-23:00 (BR-18)", amount, GST_PARKING_RATE, "BR-18")
    return BillLine("SLAB_PARKING", "Parking slab charges (BR-10..BR-13)", amount, GST_PARKING_RATE, "BR-10")


def settle_payment(receipt: Receipt, exit_request: ExitRequest) -> Optional[Decimal]:
    """Validate payment mode and full balance; return new wallet balance if WALLET (BR-27, BR-28)."""
    if not isinstance(exit_request.payment_mode, PaymentMode):
        raise ValueError(f"Unsupported payment mode: {exit_request.payment_mode}")
    if exit_request.amount_paid is not None and exit_request.amount_paid < receipt.grand_total:
        raise ValueError(
            f"PARTIAL_PAYMENT_NOT_ALLOWED: need Rs {receipt.grand_total}, "
            f"tendered Rs {exit_request.amount_paid}"
        )
    if exit_request.payment_mode == PaymentMode.WALLET:
        if exit_request.wallet_balance is None or exit_request.wallet_balance < receipt.grand_total:
            raise ValueError(
                f"INSUFFICIENT_WALLET_BALANCE: need Rs {receipt.grand_total}, "
                f"available Rs {exit_request.wallet_balance or Decimal('0.00')}"
            )
        return round_money(exit_request.wallet_balance - receipt.grand_total)
    return None


class BillingEngine:
    """Runs the ordered rule pipeline and settles payment into a Receipt."""

    def __init__(
        self,
        tariffs: Optional[dict[VehicleType, TariffRule]] = None,
        rule_pipeline: Optional[list[RuleFn]] = None,
    ) -> None:
        self.tariffs = dict(tariffs or DEFAULT_TARIFFS)
        self.rule_pipeline = list(rule_pipeline or RULE_PIPELINE)
        self._receipt_counter = 0

    def _next_receipt_id(self) -> str:
        self._receipt_counter += 1
        return f"REC-{self._receipt_counter:04d}"

    def calculate_bill(
        self,
        visit: Visit,
        exit_request: ExitRequest,
        pass_manager: Optional[PassManager] = None,
    ) -> Receipt:
        """Execute all rules in order and return a finalized, paid Receipt."""
        total_minutes = minutes_between(visit.entry_time, exit_request.exit_time)
        tariff = self.tariffs[visit.vehicle_type]
        ctx = BillingContext(
            visit=visit,
            exit_request=exit_request,
            tariff=tariff,
            total_minutes=total_minutes,
        )

        if exit_request.pass_id and pass_manager is not None:
            is_valid, misuse, note = pass_manager.validate_for_exit(
                exit_request.pass_id, visit.plate, exit_request.exit_time.date()
            )
            ctx.has_valid_pass = is_valid
            ctx.misuse_triggered = misuse
            ctx.pass_label = exit_request.pass_id if is_valid else "NONE"
            if not is_valid:
                ctx.notes.append(note)

        for rule_fn in self.rule_pipeline:
            rule_fn(ctx)

        lines: list[BillLine] = [_base_parking_line(ctx)]
        lines.extend(ctx.surcharges)
        if ctx.ev_idle_fee > Decimal("0.00"):
            lines.append(
                BillLine(
                    code="EV_IDLE",
                    description="EV idle fee after 120m at 100% (BR-22)",
                    amount=round_money(ctx.ev_idle_fee),
                    gst_rate=GST_PARKING_RATE,
                    br_id="BR-22",
                )
            )
        if ctx.ev_energy_fee > Decimal("0.00"):
            lines.append(
                BillLine(
                    code="EV_ENERGY",
                    description=f"EV charging ({visit.kwh_used} kWh x Rs 18) (BR-21)",
                    amount=round_money(ctx.ev_energy_fee),
                    gst_rate=GST_EV_ENERGY_RATE,
                    br_id="BR-21",
                )
            )

        parking_idle_sub = sum(
            (ln.amount for ln in lines if ln.gst_rate == GST_PARKING_RATE), Decimal("0.00")
        )
        ev_energy_sub = sum(
            (ln.amount for ln in lines if ln.gst_rate == GST_EV_ENERGY_RATE), Decimal("0.00")
        )
        gst_18 = round_money(parking_idle_sub * GST_PARKING_RATE)  # BR-25
        gst_5 = round_money(ev_energy_sub * GST_EV_ENERGY_RATE)  # BR-26
        grand_total = round_money(parking_idle_sub + gst_18 + ev_energy_sub + gst_5)

        bay = visit.bay_assignment
        receipt = Receipt(
            receipt_id=self._next_receipt_id(),
            visit_id=visit.visit_id,
            plate=visit.plate,
            vehicle_type=visit.vehicle_type,
            is_ev=visit.is_ev,
            bay_id=bay.bay_id if bay else "NONE",
            bay_type=bay.bay_type if bay else BayType.CAR,
            entry_time=visit.entry_time,
            exit_time=exit_request.exit_time,
            duration_minutes=total_minutes,
            lines=lines,
            parking_idle_subtotal=round_money(parking_idle_sub),
            gst_18=gst_18,
            ev_energy_subtotal=round_money(ev_energy_sub),
            gst_5=gst_5,
            grand_total=grand_total,
            pass_applied=ctx.pass_label,
            overstay_flagged=ctx.overstay_flagged,
            notes=ctx.notes,
            payment_mode=exit_request.payment_mode,
        )
        settle_payment(receipt, exit_request)
        return receipt
