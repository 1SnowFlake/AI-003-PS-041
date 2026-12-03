"""Monthly pass issuance, renewal, pro-rating, misuse, and suspension."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal, ROUND_CEILING
from typing import Optional

from parking.garage import normalize_plate
from parking.interfaces import (
    DEFAULT_TARIFFS,
    MonthlyPass,
    PassStatus,
    TariffRule,
    VehicleType,
)


def calculate_prorated_price(monthly_fee: Decimal, purchase_date: date) -> Decimal:
    """Pro-rate mid-month pass price over 30 days, rounded up to whole rupee (BR-17)."""
    if purchase_date.day == 1:
        return monthly_fee.quantize(Decimal("0.01"))
    days_in_month = calendar.monthrange(purchase_date.year, purchase_date.month)[1]
    remaining_days = days_in_month - purchase_date.day + 1
    raw = (monthly_fee * Decimal(remaining_days)) / Decimal(30)
    rounded_rupee = raw.to_integral_value(rounding=ROUND_CEILING)
    capped = min(rounded_rupee, monthly_fee)
    return capped.quantize(Decimal("0.01"))


def _month_end(d: date) -> date:
    last_day = calendar.monthrange(d.year, d.month)[1]
    return date(d.year, d.month, last_day)


class PassManager:
    """Manages monthly passes, plate bindings, misuse counts, and suspensions."""

    def __init__(self, tariffs: Optional[dict[VehicleType, TariffRule]] = None) -> None:
        self.tariffs: dict[VehicleType, TariffRule] = dict(tariffs or DEFAULT_TARIFFS)
        self.passes: dict[str, MonthlyPass] = {}

    def issue(
        self,
        pass_id: str,
        plate: str,
        vehicle_type: VehicleType,
        purchase_date: date,
    ) -> MonthlyPass:
        """Issue a new plate-bound monthly pass with mid-month pro-rating (BR-17)."""
        if pass_id in self.passes:
            raise ValueError(f"Pass {pass_id} already exists")
        monthly_fee = self.tariffs[vehicle_type].monthly_pass_fee
        price = calculate_prorated_price(monthly_fee, purchase_date)
        new_pass = MonthlyPass(
            pass_id=pass_id,
            plate=normalize_plate(plate),
            vehicle_type=vehicle_type,
            valid_from=purchase_date,
            valid_until=_month_end(purchase_date),
            price_paid=price,
        )
        self.passes[pass_id] = new_pass
        return new_pass

    def renew(self, pass_id: str, renew_date: date) -> MonthlyPass:
        """Renew an existing pass for the calendar month of renew_date (BR-17)."""
        existing = self.passes.get(pass_id)
        if existing is None:
            raise KeyError(f"Unknown pass {pass_id}")
        monthly_fee = self.tariffs[existing.vehicle_type].monthly_pass_fee
        price = calculate_prorated_price(monthly_fee, renew_date)
        existing.valid_from = renew_date
        existing.valid_until = _month_end(renew_date)
        existing.price_paid = price
        existing.misuse_count = 0
        existing.status = PassStatus.ACTIVE
        return existing

    def validate_for_exit(
        self, pass_id: str, plate: str, exit_date: date
    ) -> tuple[bool, bool, str]:
        """Validate pass for an exiting plate, handling misuse and suspension (BR-19, BR-20).

        Returns:
            (has_valid_pass, misuse_triggered, status_note)
        """
        monthly_pass = self.passes.get(pass_id)
        if monthly_pass is None:
            return (False, False, f"PASS_NOT_FOUND:{pass_id}")

        if monthly_pass.status == PassStatus.SUSPENDED:
            return (False, False, f"PASS_SUSPENDED:{pass_id}")

        if exit_date < monthly_pass.valid_from or exit_date > monthly_pass.valid_until:
            if exit_date > monthly_pass.valid_until:
                monthly_pass.status = PassStatus.EXPIRED
            return (False, False, f"PASS_EXPIRED:{pass_id}")

        clean_plate = normalize_plate(plate)
        if monthly_pass.plate != clean_plate:
            # BR-19: Mismatched plate rejects coverage and records misuse
            monthly_pass.misuse_count += 1
            if monthly_pass.misuse_count >= 2:
                # BR-20: Two misuses in a month suspend the pass
                monthly_pass.status = PassStatus.SUSPENDED
            return (False, True, f"PASS_MISUSE:{pass_id}->{monthly_pass.status.value}")

        return (True, False, pass_id)
