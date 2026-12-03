"""Shared enums and dataclasses for the parking garage billing engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Optional


class VehicleType(str, Enum):
    """Supported vehicle categories."""

    TWO_WHEELER = "TWO_WHEELER"
    CAR = "CAR"
    SUV = "SUV"


class BayType(str, Enum):
    """Physical bay categories on garage levels."""

    TWO_WHEELER = "TWO_WHEELER"
    CAR = "CAR"
    SUV = "SUV"
    EV_CAR = "EV_CAR"


class SessionState(str, Enum):
    """Lifecycle states for a parking visit."""

    ENTERED = "ENTERED"
    REJECTED = "REJECTED"
    PARKED = "PARKED"
    CHARGING = "CHARGING"
    IDLE = "IDLE"
    EXITING = "EXITING"
    BILLED = "BILLED"
    PAID = "PAID"


class PassStatus(str, Enum):
    """Lifecycle states for a monthly pass."""

    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    EXPIRED = "EXPIRED"


class PaymentMode(str, Enum):
    """Accepted payment modes (BR-27)."""

    CASH = "CASH"
    CARD = "CARD"
    UPI = "UPI"
    WALLET = "WALLET"


@dataclass(frozen=True)
class TariffRule:
    """Per-vehicle-type pricing configuration."""

    first_2h: Decimal
    extra_per_hour: Decimal
    cap_24h: Decimal
    night_flat: Decimal
    lost_ticket_min: Decimal
    monthly_pass_fee: Decimal


DEFAULT_TARIFFS: dict[VehicleType, TariffRule] = {
    VehicleType.TWO_WHEELER: TariffRule(
        first_2h=Decimal("15.00"),
        extra_per_hour=Decimal("10.00"),
        cap_24h=Decimal("80.00"),
        night_flat=Decimal("50.00"),
        lost_ticket_min=Decimal("200.00"),
        monthly_pass_fee=Decimal("800.00"),
    ),
    VehicleType.CAR: TariffRule(
        first_2h=Decimal("40.00"),
        extra_per_hour=Decimal("30.00"),
        cap_24h=Decimal("300.00"),
        night_flat=Decimal("150.00"),
        lost_ticket_min=Decimal("500.00"),
        monthly_pass_fee=Decimal("2500.00"),
    ),
    VehicleType.SUV: TariffRule(
        first_2h=Decimal("60.00"),
        extra_per_hour=Decimal("45.00"),
        cap_24h=Decimal("450.00"),
        night_flat=Decimal("225.00"),
        lost_ticket_min=Decimal("750.00"),
        monthly_pass_fee=Decimal("3750.00"),
    ),
}


@dataclass(frozen=True)
class BayAssignment:
    """Bay granted at admission time along with locked bay-level flags."""

    bay_id: str
    level: int
    bay_type: BayType
    can_charge: bool
    ev_bay_surcharge: Decimal = Decimal("0.00")


@dataclass
class Visit:
    """Represents one vehicle visit from admission to paid exit."""

    visit_id: str
    plate: str
    vehicle_type: VehicleType
    is_ev: bool
    entry_time: datetime
    state: SessionState
    bay_assignment: Optional[BayAssignment] = None
    reserved: bool = False
    rejection_reason: str = ""
    kwh_used: Decimal = Decimal("0.00")
    charge_complete_time: Optional[datetime] = None


@dataclass
class MonthlyPass:
    """Monthly pass bound to a single vehicle plate."""

    pass_id: str
    plate: str
    vehicle_type: VehicleType
    valid_from: date
    valid_until: date
    price_paid: Decimal
    misuse_count: int = 0
    status: PassStatus = PassStatus.ACTIVE


# Alias matching the brief's short name "Pass"
Pass = MonthlyPass


@dataclass(frozen=True)
class ExitRequest:
    """Input payload for settling a vehicle exit."""

    plate: str
    exit_time: datetime
    payment_mode: PaymentMode
    lost_ticket: bool = False
    pass_id: Optional[str] = None
    wallet_balance: Optional[Decimal] = None
    amount_paid: Optional[Decimal] = None


@dataclass(frozen=True)
class BillLine:
    """Single itemized charge on a receipt."""

    code: str
    description: str
    amount: Decimal
    gst_rate: Decimal
    br_id: str


@dataclass
class Receipt:
    """Final customer exit receipt and tax breakdown."""

    receipt_id: str
    visit_id: str
    plate: str
    vehicle_type: VehicleType
    is_ev: bool
    bay_id: str
    bay_type: BayType
    entry_time: datetime
    exit_time: datetime
    duration_minutes: int
    lines: list[BillLine] = field(default_factory=list)
    parking_idle_subtotal: Decimal = Decimal("0.00")
    gst_18: Decimal = Decimal("0.00")
    ev_energy_subtotal: Decimal = Decimal("0.00")
    gst_5: Decimal = Decimal("0.00")
    grand_total: Decimal = Decimal("0.00")
    pass_applied: str = "NONE"
    overstay_flagged: bool = False
    notes: list[str] = field(default_factory=list)
    payment_mode: PaymentMode = PaymentMode.CASH
    status: str = "PAID"


@dataclass
class BillingContext:
    """Mutable working state passed sequentially through the rule pipeline."""

    visit: Visit
    exit_request: ExitRequest
    tariff: TariffRule
    total_minutes: int
    has_valid_pass: bool = False
    pass_label: str = "NONE"
    misuse_triggered: bool = False
    grace_applied: bool = False
    billable_blocks: list[int] = field(default_factory=list)
    slab_fee: Decimal = Decimal("0.00")
    base_parking_fee: Decimal = Decimal("0.00")
    surcharges: list[BillLine] = field(default_factory=list)
    ev_energy_fee: Decimal = Decimal("0.00")
    ev_idle_fee: Decimal = Decimal("0.00")
    overstay_flagged: bool = False
    notes: list[str] = field(default_factory=list)
