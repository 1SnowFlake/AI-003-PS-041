"""Deterministic text formatters for exit receipts and daily collection reports."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from parking.interfaces import PaymentMode, Receipt


def _fmt_money(amount: Decimal) -> str:
    return f"Rs {amount:.2f}"


def _fmt_duration(minutes: int) -> str:
    hours, rem = divmod(minutes, 60)
    return f"{minutes} min ({hours}h {rem:02d}m)"


def format_receipt(receipt: Receipt) -> str:
    """Format an exit receipt with separate GST 18% and GST 5% lines (BR-25, BR-26)."""
    out = [
        "=== PARKING RECEIPT ===",
        f"Receipt ID   : {receipt.receipt_id}",
        f"Visit ID     : {receipt.visit_id}",
        f"Plate        : {receipt.plate}",
        f"Vehicle Type : {receipt.vehicle_type.value} (EV: {'YES' if receipt.is_ev else 'NO'})",
        f"Bay          : {receipt.bay_id} ({receipt.bay_type.value})",
        f"Entry        : {receipt.entry_time.strftime('%Y-%m-%d %H:%M')}",
        f"Exit         : {receipt.exit_time.strftime('%Y-%m-%d %H:%M')}",
        f"Duration     : {_fmt_duration(receipt.duration_minutes)}",
        f"Pass Applied : {receipt.pass_applied}",
        f"Overstay     : {'YES' if receipt.overstay_flagged else 'NO'}",
    ]
    if receipt.notes:
        out.append(f"Notes        : {', '.join(receipt.notes)}")
    out.append("--- Fee Breakdown ---")
    for line in receipt.lines:
        out.append(f"{line.code:<18} {line.description:<46} {_fmt_money(line.amount):>10}")
    out.extend(
        [
            "--- Taxes & Totals ---",
            f"Parking/Idle Subtotal : {_fmt_money(receipt.parking_idle_subtotal)}",
            f"GST @ 18% (Parking)   : {_fmt_money(receipt.gst_18)}",
            f"EV Energy Subtotal    : {_fmt_money(receipt.ev_energy_subtotal)}",
            f"GST @ 5% (EV Energy)  : {_fmt_money(receipt.gst_5)}",
            f"Grand Total           : {_fmt_money(receipt.grand_total)}",
            f"Payment Mode          : {receipt.payment_mode.value}",
            f"Status                : {receipt.status}",
            "=======================",
        ]
    )
    return "\n".join(out)


def format_daily_report(
    report_date: date,
    receipts: list[Receipt],
    rejected_count: int = 0,
    failed_exits: int = 0,
) -> str:
    """Format daily collections grouped by payment mode (BR-27)."""
    day_receipts = [r for r in receipts if r.exit_time.date() == report_date]
    overstay_count = sum(1 for r in day_receipts if r.overstay_flagged)
    parking_sub = sum((r.parking_idle_subtotal for r in day_receipts), Decimal("0.00"))
    gst_18_total = sum((r.gst_18 for r in day_receipts), Decimal("0.00"))
    ev_sub = sum((r.ev_energy_subtotal for r in day_receipts), Decimal("0.00"))
    gst_5_total = sum((r.gst_5 for r in day_receipts), Decimal("0.00"))
    grand_total = sum((r.grand_total for r in day_receipts), Decimal("0.00"))

    lines = [
        f"=== DAILY COLLECTION REPORT: {report_date.isoformat()} ===",
        f"Paid Visits      : {len(day_receipts)}",
        f"Rejected Entries : {rejected_count}",
        f"Failed Exits     : {failed_exits}",
        f"Overstay Flags   : {overstay_count}",
        "--- Collections by Payment Mode ---",
    ]
    for mode in (PaymentMode.CASH, PaymentMode.CARD, PaymentMode.UPI, PaymentMode.WALLET):
        mode_items = [r for r in day_receipts if r.payment_mode == mode]
        mode_sum = sum((r.grand_total for r in mode_items), Decimal("0.00"))
        lines.append(f"{mode.value:<7}: {len(mode_items):>3} visits | {_fmt_money(mode_sum)}")

    lines.extend(
        [
            "--- Tax & Revenue Summary ---",
            f"Parking & Idle Subtotal : {_fmt_money(parking_sub)}",
            f"GST @ 18%               : {_fmt_money(gst_18_total)}",
            f"EV Energy Subtotal      : {_fmt_money(ev_sub)}",
            f"GST @ 5%                : {_fmt_money(gst_5_total)}",
            f"Total Collected         : {_fmt_money(grand_total)}",
            "=============================================",
        ]
    )
    return "\n".join(lines)
