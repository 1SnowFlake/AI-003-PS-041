"""Line-based command-file parser and CLI entry point for PS-041."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Optional

from parking.billing import BillingEngine, round_money
from parking.garage import GarageManager, normalize_plate
from parking.interfaces import (
    DEFAULT_TARIFFS,
    BayType,
    ExitRequest,
    PaymentMode,
    Receipt,
    SessionState,
    TariffRule,
    VehicleType,
)
from parking.passes import PassManager
from parking.reporting import format_daily_report, format_receipt


def _parse_kv(tokens: list[str]) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for tok in tokens:
        if "=" not in tok:
            raise ValueError(f"Expected KEY=VALUE token, got '{tok}'")
        key, value = tok.split("=", 1)
        pairs[key.upper()] = value
    return pairs


class GarageCommandRunner:
    """Executes parsed command lines against Garage, Pass, and Billing engines."""

    def __init__(self) -> None:
        self.tariffs: dict[VehicleType, TariffRule] = dict(DEFAULT_TARIFFS)
        self.garage = GarageManager(self.tariffs)
        self.passes = PassManager(self.tariffs)
        self.billing = BillingEngine(self.tariffs)
        self.wallets: dict[str, Decimal] = {}
        self.receipts: list[Receipt] = []
        self.rejected_by_date: dict[date, int] = defaultdict(int)
        self.failed_exits_by_date: dict[date, int] = defaultdict(int)

    def execute_line(self, raw_line: str) -> Optional[str]:
        """Parse and execute a single command line; return output block if any."""
        line = raw_line.strip()
        if not line or line.startswith("#"):
            return None
        parts = line.split()
        cmd = parts[0].upper()

        if cmd == "CONFIG":
            return self._handle_config(parts[1:])
        if cmd == "TARIFF":
            return self._handle_tariff(parts[1:])
        if cmd == "WALLET":
            plate, amount = normalize_plate(parts[1]), Decimal(parts[2])
            self.wallets[plate] = round_money(amount)
            return f"WALLET_SET: {plate} = Rs {self.wallets[plate]:.2f}"
        if cmd == "RESERVE":
            plate, hour_dt = normalize_plate(parts[1]), datetime.fromisoformat(parts[2])
            self.garage.add_reservation(plate, hour_dt)
            return f"RESERVED: {plate} at {hour_dt.strftime('%Y-%m-%d %H:00')}"
        if cmd == "PASS_ISSUE":
            return self._handle_pass_issue(parts[1:])
        if cmd == "PASS_RENEW":
            renewed = self.passes.renew(parts[1], date.fromisoformat(parts[2]))
            return f"PASS_RENEWED: {renewed.pass_id} valid until {renewed.valid_until.isoformat()} (Rs {renewed.price_paid:.2f})"
        if cmd == "ENTER":
            return self._handle_enter(parts[1:])
        if cmd == "CHARGE":
            return self._handle_charge(parts[1:])
        if cmd == "EXIT":
            return self._handle_exit(parts[1:])
        if cmd == "REPORT":
            report_day = date.fromisoformat(parts[1])
            return format_daily_report(
                report_day,
                self.receipts,
                rejected_count=self.rejected_by_date[report_day],
                failed_exits=self.failed_exits_by_date[report_day],
            )
        raise ValueError(f"Unknown command: {cmd}")

    def _handle_config(self, args: list[str]) -> str:
        if len(args) < 2 or args[0].upper() != "LEVEL":
            raise ValueError("CONFIG syntax: CONFIG LEVEL <num> TWO_WHEELER=<n> CAR=<n> SUV=<n> EV_CAR=<n>")
        level = int(args[1])
        kv = _parse_kv(args[2:])
        counts = {
            BayType.TWO_WHEELER: int(kv.get("TWO_WHEELER", "0")),
            BayType.CAR: int(kv.get("CAR", "0")),
            BayType.SUV: int(kv.get("SUV", "0")),
            BayType.EV_CAR: int(kv.get("EV_CAR", "0")),
        }
        self.garage.add_level(level, counts)
        return (
            f"CONFIG_OK: Level {level} "
            f"(2W={counts[BayType.TWO_WHEELER]}, CAR={counts[BayType.CAR]}, "
            f"SUV={counts[BayType.SUV]}, EV_CAR={counts[BayType.EV_CAR]})"
        )

    def _handle_tariff(self, args: list[str]) -> str:
        vtype = VehicleType(args[0].upper())
        kv = _parse_kv(args[1:])
        base = self.tariffs[vtype]
        updated = TariffRule(
            first_2h=Decimal(kv.get("FIRST2H", str(base.first_2h))),
            extra_per_hour=Decimal(kv.get("EXTRA_HR", str(base.extra_per_hour))),
            cap_24h=Decimal(kv.get("CAP", str(base.cap_24h))),
            night_flat=Decimal(kv.get("NIGHT", str(base.night_flat))),
            lost_ticket_min=Decimal(kv.get("LOST", str(base.lost_ticket_min))),
            monthly_pass_fee=Decimal(kv.get("PASS", str(base.monthly_pass_fee))),
        )
        self.tariffs[vtype] = updated
        self.garage.tariffs[vtype] = updated
        self.passes.tariffs[vtype] = updated
        self.billing.tariffs[vtype] = updated
        return f"TARIFF_OK: {vtype.value}"

    def _handle_pass_issue(self, args: list[str]) -> str:
        pass_id, plate, vtype_str, dt_str = args[0], args[1], args[2], args[3]
        p = self.passes.issue(
            pass_id=pass_id,
            plate=plate,
            vehicle_type=VehicleType(vtype_str.upper()),
            purchase_date=date.fromisoformat(dt_str),
        )
        return (
            f"PASS_ISSUED: {p.pass_id} for {p.plate} ({p.vehicle_type.value}) "
            f"valid {p.valid_from.isoformat()}..{p.valid_until.isoformat()} Rs {p.price_paid:.2f}"
        )

    def _handle_enter(self, args: list[str]) -> str:
        plate, vtype_str, ev_str, ts_str = args[0], args[1], args[2], args[3]
        is_ev = ev_str.upper() in ("EV", "YES", "TRUE", "1")
        entry_dt = datetime.fromisoformat(ts_str)
        visit = self.garage.admit(plate, VehicleType(vtype_str.upper()), is_ev, entry_dt)
        if visit.state == SessionState.REJECTED:
            self.rejected_by_date[entry_dt.date()] += 1
            return f"REJECTED: {visit.plate} - {visit.rejection_reason}"
        return f"ADMITTED: {visit.visit_id} {visit.plate} -> {visit.bay_assignment.bay_id}"

    def _handle_charge(self, args: list[str]) -> str:
        plate, kwh_str, ts_str = args[0], args[1], args[2]
        complete_dt = None if ts_str.upper() in ("NONE", "-") else datetime.fromisoformat(ts_str)
        try:
            visit = self.garage.record_charge(plate, Decimal(kwh_str), complete_dt)
        except (KeyError, ValueError) as exc:
            return f"ERROR: {exc}"
        return f"CHARGED: {visit.plate} total={visit.kwh_used} kWh state={visit.state.value}"

    def _handle_exit(self, args: list[str]) -> str:
        plate = normalize_plate(args[0])
        exit_dt = datetime.fromisoformat(args[1])
        mode = PaymentMode(args[2].upper())
        kv = _parse_kv(args[3:])
        pass_id = kv.get("PASS")
        lost_ticket = kv.get("LOST", "NO").upper() in ("YES", "TRUE", "1")

        visit = self.garage.get_active_visit(plate)
        if visit is None:
            self.failed_exits_by_date[exit_dt.date()] += 1
            if lost_ticket:
                return f"ERROR: UNKNOWN_PLATE_LOST_TICKET for {plate}"
            return f"ERROR: UNKNOWN_PLATE for {plate}"

        wallet_bal = self.wallets.get(plate, Decimal("0.00")) if mode == PaymentMode.WALLET else None
        req = ExitRequest(
            plate=plate,
            exit_time=exit_dt,
            payment_mode=mode,
            lost_ticket=lost_ticket,
            pass_id=pass_id,
            wallet_balance=wallet_bal,
        )
        try:
            receipt = self.billing.calculate_bill(visit, req, self.passes)
        except ValueError as exc:
            self.failed_exits_by_date[exit_dt.date()] += 1
            return f"ERROR: {exc}"

        if mode == PaymentMode.WALLET:
            self.wallets[plate] = round_money(wallet_bal - receipt.grand_total)
        self.garage.release_visit(plate)
        self.receipts.append(receipt)
        return format_receipt(receipt)

    def run_lines(self, lines: list[str]) -> list[str]:
        """Execute all command lines and collect non-empty output blocks."""
        outputs: list[str] = []
        for idx, line in enumerate(lines, start=1):
            try:
                out = self.execute_line(line)
                if out is not None:
                    outputs.append(out)
            except Exception as exc:
                outputs.append(f"ERROR (line {idx}): {exc}")
        return outputs


def run_command_file(path: Path) -> str:
    """Run a command file from disk and return the joined output text."""
    runner = GarageCommandRunner()
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(runner.run_lines(lines))


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entry point for processing a parking command file."""
    parser = argparse.ArgumentParser(description="PS-041 Parking Garage Billing CLI")
    parser.add_argument("command_file", type=Path, help="Path to command file")
    parser.add_argument("-o", "--output", type=Path, help="Optional output file path")
    args = parser.parse_args(argv)
    result = run_command_file(args.command_file)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
