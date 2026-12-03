# 5-Minute Demo Script (`PS-041`)

**Goal:** Show how the parking garage billing engine admits vehicles, enforces every business rule and edge case, settles payments, and passes automated tests.

---

### 0:00 – 0:45 · Project Overview & Architecture
- **Show:** Repository layout (`src/parking/`, `tests/`, `data/`, `docs/design.pdf`).
- **Say:**
  "Hi, this is PS-041, a command-file-driven Parking Garage Billing Engine in Python 3.10. I split it into six clean modules: `interfaces.py` for shared dataclasses, `garage.py` for bay allocation and capacity, `passes.py` for monthly passes, `billing.py` for the ordered rule pipeline, `reporting.py` for receipts and daily reports, and `cli.py` for running command files."
- **Show:** Open `src/parking/billing.py` around `RULE_PIPELINE` (`apply_grace_rule` -> `apply_pass_window_rule` -> `apply_slabs_and_cap_rule` -> `apply_night_rate_rule` -> `apply_lost_ticket_rule` -> `apply_surcharges_and_overstay_rule` -> `apply_ev_charges_rule`).

### 0:45 – 2:00 · Running the 300-Bay Sample Command File
- **Run in PowerShell:**
  ```powershell
  $env:PYTHONPATH = "src"
  python -m parking.cli data/sample_commands.txt | Select-Object -First 45
  ```
- **Show:** Point out `CONFIG LEVEL 1..3` (300 bays across 4 types), `ADMITTED` bay assignments, and the first few receipts showing separate `GST @ 18% (Parking)` and `GST @ 5% (EV Energy)` lines.
- **Run to view the 3 daily reports:**
  ```powershell
  python -m parking.cli data/sample_commands.txt | Select-String -Pattern "DAILY COLLECTION REPORT|CASH|CARD|UPI|WALLET|Total Collected" -Context 0,1
  ```
- **Say:** "Each day's collections reconcile cleanly across CASH, CARD, UPI, and WALLET, and paid visits plus tax subtotals add up to the exact Total Collected."

### 2:00 – 3:30 · Highlighting Key Edge Cases
- **Show:** Open `data/sample_commands.txt` and highlight:
  1. **Night rate boundary (`19:59` vs `20:00`):** `KA01NT0001` pays the Rs 300 slab cap (`Rs 354.00` with GST), while `KA01NT0002` pays the Rs 150 night flat rate (`Rs 177.00`).
  2. **Night + Pass + Cap together (`KA01PS0001`):** `20:00` to `08:30` strips `06:00–23:00` first, prices the 7 uncovered hours (`Rs 190`), and then picks the lower night rate (`Rs 150`).
  3. **Pass misuse & suspension (`P-03`):** First and second wrong-plate uses add Rs 100 misuse penalty and suspend `P-03`; the owner's third attempt is rejected and billed normally.
  4. **EV 120-minute idle boundary & cap:** `KA01EV0001` leaves at exactly 120m (Rs 0 idle), while `KA01EV0004` caps at Rs 400 idle.
  5. **Wallet failure & lost ticket unknown plate:** `KA01WL1006` fails WALLET and retries CASH; `KA01NOPE99` returns `ERROR: UNKNOWN_PLATE_LOST_TICKET`.

### 3:30 – 4:30 · Running the Full Test Suite & Rule Coverage Gate
- **Run in PowerShell:**
  ```powershell
  pytest --cov=src/parking --cov-report=term-missing -v
  ```
- **Show:** All 47 tests passing in under 1 second with 98% code coverage, including:
  - `test_golden_sample_commands_match_expected_output` (exact output match)
  - `test_every_business_rule_has_a_test` (verifies every `BR-01`..`BR-28` in `docs/design.md` is tested).

### 4:30 – 5:00 · Closing & Design Documentation
- **Show:** `docs/design.pdf` (BR register, evaluation order justification, class & state diagrams) and `DECISIONS.md`.
- **Say:** "Everything is documented in `docs/design.pdf` and `DECISIONS.md`, and the entire suite runs with one command: `pytest`. Thank you!"
