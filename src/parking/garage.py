"""Garage bay configuration, capacity tracking, and admission rules."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from parking.interfaces import (
    DEFAULT_TARIFFS,
    BayAssignment,
    BayType,
    SessionState,
    TariffRule,
    VehicleType,
    Visit,
)

EV_BAY_NON_EV_SURCHARGE = Decimal("50.00")


@dataclass
class Bay:
    """Physical parking bay on a specific garage level."""

    bay_id: str
    level: int
    bay_type: BayType
    occupied_by: Optional[str] = None


def normalize_plate(plate: str) -> str:
    """Normalize license plates consistently for exact matching (BR-15)."""
    return plate.strip().upper()


def _hour_key(dt: datetime) -> tuple[int, int, int, int]:
    return (dt.year, dt.month, dt.day, dt.hour)


def bay_preference_order(vehicle_type: VehicleType, is_ev: bool) -> list[BayType]:
    """Return ordered eligible bay types for a vehicle (BR-01, BR-02, BR-04, BR-05)."""
    if vehicle_type == VehicleType.TWO_WHEELER:
        return [BayType.TWO_WHEELER]  # BR-05: two-wheelers use only TWO_WHEELER bays
    if vehicle_type == VehicleType.SUV:
        if is_ev:
            return [BayType.EV_CAR, BayType.SUV]  # BR-01 + BR-04: EV SUV never uses CAR
        return [BayType.SUV]  # BR-04: SUVs may not use CAR bays
    if is_ev:
        return [BayType.EV_CAR, BayType.CAR]  # BR-01: EV car prefers EV_CAR, else CAR
    return [BayType.CAR, BayType.SUV, BayType.EV_CAR]  # BR-02: non-EV overflow order


class GarageManager:
    """Manages garage levels, bays, reservations, and active visits."""

    def __init__(self, tariffs: Optional[dict[VehicleType, TariffRule]] = None) -> None:
        self.bays: list[Bay] = []
        self.tariffs: dict[VehicleType, TariffRule] = dict(tariffs or DEFAULT_TARIFFS)
        self.reservations: set[tuple[str, tuple[int, int, int, int]]] = set()
        self.active_visits: dict[str, Visit] = {}
        self._visit_counter = 0
        self._reserved_counter = 0

    def add_level(self, level: int, counts: dict[BayType, int]) -> None:
        """Create bays on a garage level for each configured bay type."""
        for bay_type in (BayType.TWO_WHEELER, BayType.CAR, BayType.SUV, BayType.EV_CAR):
            count = counts.get(bay_type, 0)
            for idx in range(1, count + 1):
                bay_id = f"L{level}-{bay_type.value}-{idx:03d}"
                self.bays.append(Bay(bay_id=bay_id, level=level, bay_type=bay_type))

    def add_reservation(self, plate: str, hour_start: datetime) -> None:
        """Register an hourly reserved-bay booking for a plate (BR-06, BR-07)."""
        self.reservations.add((normalize_plate(plate), _hour_key(hour_start)))

    def has_reservation(self, plate: str, entry_time: datetime) -> bool:
        """Return True if plate holds a reservation covering entry_time's hour."""
        return (normalize_plate(plate), _hour_key(entry_time)) in self.reservations

    def free_count(self, bay_type: BayType) -> int:
        """Return number of unoccupied physical bays of the given type."""
        return sum(1 for b in self.bays if b.bay_type == bay_type and b.occupied_by is None)

    def _find_free_bay(self, preferences: list[BayType]) -> Optional[Bay]:
        for preferred in preferences:
            for bay in self.bays:
                if bay.bay_type == preferred and bay.occupied_by is None:
                    return bay
        return None

    def _next_visit_id(self) -> str:
        self._visit_counter += 1
        return f"VIS-{self._visit_counter:04d}"

    def admit(
        self,
        plate: str,
        vehicle_type: VehicleType,
        is_ev: bool,
        entry_time: datetime,
    ) -> Visit:
        """Admit a vehicle and allocate a bay, or reject when full (BR-01..BR-07)."""
        clean_plate = normalize_plate(plate)
        visit_id = self._next_visit_id()
        if clean_plate in self.active_visits:
            return Visit(
                visit_id=visit_id,
                plate=clean_plate,
                vehicle_type=vehicle_type,
                is_ev=is_ev,
                entry_time=entry_time,
                state=SessionState.REJECTED,
                rejection_reason=f"Vehicle {clean_plate} is already parked",
            )

        has_res = self.has_reservation(clean_plate, entry_time)
        preferences = bay_preference_order(vehicle_type, is_ev)
        free_bay = self._find_free_bay(preferences)
        if free_bay is not None:
            free_bay.occupied_by = clean_plate
            can_charge = free_bay.bay_type == BayType.EV_CAR and is_ev
            surcharge = (
                EV_BAY_NON_EV_SURCHARGE
                if (free_bay.bay_type == BayType.EV_CAR and not is_ev)
                else Decimal("0.00")
            )
            assignment = BayAssignment(
                bay_id=free_bay.bay_id,
                level=free_bay.level,
                bay_type=free_bay.bay_type,
                can_charge=can_charge,
                ev_bay_surcharge=surcharge,
            )
            visit = Visit(
                visit_id=visit_id,
                plate=clean_plate,
                vehicle_type=vehicle_type,
                is_ev=is_ev,
                entry_time=entry_time,
                state=SessionState.PARKED,
                bay_assignment=assignment,
                reserved=has_res,
            )
            if has_res:
                self.reservations.discard((clean_plate, _hour_key(entry_time)))
            self.active_visits[clean_plate] = visit
            return visit

        if has_res:
            self.reservations.discard((clean_plate, _hour_key(entry_time)))
            return self._admit_reserved(visit_id, clean_plate, vehicle_type, is_ev, entry_time)

        return Visit(
            visit_id=visit_id,
            plate=clean_plate,
            vehicle_type=vehicle_type,
            is_ev=is_ev,
            entry_time=entry_time,
            state=SessionState.REJECTED,
            rejection_reason=f"Garage full for {vehicle_type.value} (no reservation)",
        )

    def _admit_reserved(
        self,
        visit_id: str,
        plate: str,
        vehicle_type: VehicleType,
        is_ev: bool,
        entry_time: datetime,
    ) -> Visit:
        """Admit a vehicle via reserved-bay override when walk-in bays are full (BR-06, BR-07)."""
        self._reserved_counter += 1
        primary_type = bay_preference_order(vehicle_type, is_ev)[0]
        assignment = BayAssignment(
            bay_id=f"L0-RES-{primary_type.value}-{self._reserved_counter:03d}",
            level=0,
            bay_type=primary_type,
            can_charge=(primary_type == BayType.EV_CAR and is_ev),
            ev_bay_surcharge=Decimal("0.00"),
        )
        visit = Visit(
            visit_id=visit_id,
            plate=plate,
            vehicle_type=vehicle_type,
            is_ev=is_ev,
            entry_time=entry_time,
            state=SessionState.PARKED,
            bay_assignment=assignment,
            reserved=True,
        )
        self.active_visits[plate] = visit
        return visit

    def record_charge(
        self,
        plate: str,
        kwh_used: Decimal,
        charge_complete_time: Optional[datetime] = None,
    ) -> Visit:
        """Record EV energy usage and optional 100%-charge timestamp (BR-21, BR-22)."""
        clean_plate = normalize_plate(plate)
        visit = self.active_visits.get(clean_plate)
        if visit is None:
            raise KeyError(f"UNKNOWN_PLATE: {clean_plate} is not currently parked")
        if visit.bay_assignment is None or not visit.bay_assignment.can_charge:
            raise ValueError(f"EV_CHARGING_NOT_AVAILABLE: {clean_plate} cannot charge in assigned bay")
        if kwh_used < Decimal("0"):
            raise ValueError("kwh_used cannot be negative")

        visit.kwh_used += kwh_used
        if charge_complete_time is not None:
            visit.charge_complete_time = charge_complete_time
            visit.state = SessionState.IDLE
        else:
            visit.state = SessionState.CHARGING
        return visit

    def get_active_visit(self, plate: str) -> Optional[Visit]:
        """Look up an active visit using exact plate match (BR-15)."""
        return self.active_visits.get(normalize_plate(plate))

    def release_visit(self, plate: str) -> Optional[Visit]:
        """Free the occupied bay and remove the visit from active tracking."""
        clean_plate = normalize_plate(plate)
        visit = self.active_visits.pop(clean_plate, None)
        if visit is None:
            return None
        if visit.bay_assignment is not None:
            for bay in self.bays:
                if bay.bay_id == visit.bay_assignment.bay_id:
                    bay.occupied_by = None
                    break
        return visit
