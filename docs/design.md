# PS-041 Design Document: Parking Garage Billing Engine

**Author:** 1SnowFlake  
**Language:** Python 3.10+  
**Repository:** `AI-003-PS-041`

---

## 1. Glossary

| Term | Plain-English Meaning |
|---|---|
| **Bay** | One physical parking spot on a garage level, tagged with one bay type (`TWO_WHEELER`, `CAR`, `SUV`, `EV_CAR`). |
| **Vehicle Type** | Category of vehicle entering the garage: `TWO_WHEELER`, `CAR`, or `SUV`. |
| **EV Flag** | Boolean (`True`/`False`) showing whether the vehicle is electric and wants an EV charger. |
| **Visit / Session** | One end-to-end parking stay for a vehicle, from entry attempt to paid exit receipt. |
| **Grace Period** | First 15 minutes (inclusive) of a regular stay; exiting within 15 minutes costs Rs 0 parking fee. |
| **Slab** | Step-wise parking price inside a 24-hour block (a fixed base price for the first 2 hours, then a per-hour rate for each started hour). |
| **24-Hour Block** | One 24-hour slice counted from the exact entry timestamp (for example, Day 1 10:00 to Day 2 10:00). |
| **Daily Cap** | Maximum slab fee charged inside one 24-hour block (Rs 300 CAR, Rs 450 SUV, Rs 80 TWO_WHEELER). |
| **Night Rate** | Flat overnight price (Rs 150 CAR) for entries between 20:00 and 06:00 that exit before 09:00 that morning, used if cheaper than slabs. |
| **Lost Ticket** | Exit where the driver lost the entry ticket; requires an exact plate lookup in the active log and enforces a minimum charge. |
| **Monthly Pass** | Prepaid calendar-month subscription bound to one plate, covering 06:00 to 23:00 daily. |
| **Pass Misuse** | Using a monthly pass on a vehicle whose plate does not match the pass's bound plate. |
| **EV Energy Fee** | Charge for electricity delivered during charging, billed at Rs 18 per kWh (5% GST). |
| **EV Idle Fee** | Penalty of Rs 2/min for staying in an `EV_CAR` bay beyond 120 minutes after reaching 100% charge (capped at Rs 400, 18% GST). |
| **Overstay** | Staying parked continuously for more than 72 hours (flagged on receipt; non-pass vehicles pay Rs 100/day from day 4). |
| **Reserved Bay** | Pre-booked hourly parking slot for a plate that allows entry even when walk-in bays are full, at Rs 20/hour extra. |
| **GST** | Goods and Services Tax: 18% on parking, surcharges, and EV idle fees; 5% on EV energy fees. |

---

## 2. Business-Rule Register

| ID | Rule | Inputs | Worked Numeric Example |
|---|---|---|---|
| **BR-01** | EV vehicles prefer `EV_CAR` bays; if none free, an EV `CAR` falls back to a `CAR` bay (no charging) and an EV `SUV` falls back to an `SUV` bay (no charging). | `vehicle_type`, `is_ev`, free bay counts | EV `CAR` arrives when `EV_CAR` free = 0, `CAR` free = 5 -> assigned `CAR` bay, `can_charge = False`. |
| **BR-02** | Non-EV `CAR` tries `CAR` first, overflows to `SUV` if `CAR` is full, and may use `EV_CAR` only when both `CAR` and `SUV` bays are full. | `vehicle_type=CAR`, `is_ev=False`, free bay counts | Non-EV `CAR` arrives when `CAR` free = 0, `SUV` free = 0, `EV_CAR` free = 2 -> assigned `EV_CAR` bay. |
| **BR-03** | A non-EV car assigned to an `EV_CAR` bay pays a flat Rs 50 surcharge, locked at entry (not waived if a `CAR` bay frees up later). | `vehicle_type`, `is_ev`, `assigned_bay_type` | Non-EV `CAR` enters into `EV_CAR` bay at 10:00; `CAR` bay frees at 10:15; exit at 12:00 -> Rs 40 slab + Rs 50 surcharge = Rs 90. |
| **BR-04** | `SUV` vehicles may never use `CAR` or `TWO_WHEELER` bays (non-EV `SUV` uses `SUV` only; EV `SUV` uses `EV_CAR` then `SUV`). | `vehicle_type=SUV`, `is_ev`, free bay counts | Non-EV `SUV` arrives when `SUV` free = 0, `CAR` free = 10 -> rejected (unless reserved). |
| **BR-05** | `TWO_WHEELER` vehicles use only `TWO_WHEELER` bays. | `vehicle_type=TWO_WHEELER`, free bay counts | `TWO_WHEELER` arrives when `TWO_WHEELER` free = 0, `CAR` free = 20 -> rejected (unless reserved). |
| **BR-06** | When no eligible bay is free, entry is rejected (`REJECTED`) unless a reserved-bay booking exists for that plate covering the entry hour. | `plate`, `entry_time`, free bays, reservations | `CAR` without reservation arrives when `CAR`/`SUV`/`EV_CAR` all full -> `REJECTED: Garage full for CAR`. |
| **BR-07** | A valid reserved-bay booking for the plate at the entry hour admits the vehicle and adds Rs 20 per started hour of stay. | `reservation`, `stay_minutes` | Reserved `CAR` stays 2h 10m (3 started hours) -> reservation fee = `3 * 20 = Rs 60`. |
| **BR-08** | Regular (non-lost-ticket, non-pass) exit within 15 minutes (`<= 15` min) of entry has Rs 0 parking fee. | `stay_minutes`, `lost_ticket`, `has_valid_pass` | `CAR` enters 10:00, exits 10:15 (`15` min) -> parking fee = Rs 0. |
| **BR-09** | Lost-ticket exits and monthly-pass exits ignore the 15-minute grace period. | `lost_ticket`, `pass_id`, `stay_minutes` | `CAR` exits after 10 min with `lost_ticket=True` -> grace ignored, charged lost-ticket minimum Rs 500. |
| **BR-10** | `CAR` slab rates per 24h block: first 2 hours (`<= 120` min) = Rs 40; each additional started hour = Rs 30. | `CAR` billable minutes in block | `CAR` stays 2h 01m (121 min = 3 started hours) -> `40 + 1 * 30 = Rs 70`. |
| **BR-11** | `SUV` slab rates and 24h cap are 1.5x `CAR`: first 2 hours = Rs 60, each additional started hour = Rs 45, 24h cap = Rs 450. | `SUV` billable minutes in block | `SUV` stays 3h 00m -> `60 + 1 * 45 = Rs 105`. |
| **BR-12** | `TWO_WHEELER` slab rates per 24h block: first 2 hours = Rs 15; each additional started hour = Rs 10. | `TWO_WHEELER` billable minutes in block | `TWO_WHEELER` stays 4h 30m (5 started hours) -> `15 + 3 * 10 = Rs 45`. |
| **BR-13** | Stays are split into 24-hour blocks from entry time; each block is billed independently and capped at Rs 300 (`CAR`), Rs 450 (`SUV`), Rs 80 (`TWO_WHEELER`). | `vehicle_type`, block durations | `CAR` stays 26h: Block 1 (24h) raw Rs 700 -> capped Rs 300; Block 2 (2h) = Rs 40; total = Rs 340. |
| **BR-14** | Night flat rate: single-night stay (`< 24h`) entering in `[20:00, 06:00]` and exiting strictly before `09:00` that morning pays `min(slab_fee, night_flat)` (`CAR` Rs 150, `SUV` Rs 225, `TWO_WHEELER` Rs 50). | `entry_time`, `exit_time`, `vehicle_type`, `slab_fee` | `CAR` enters 20:00, exits 08:59 next day (12h 59m): slab capped Rs 300, night flat Rs 150 -> pays Rs 150. |
| **BR-15** | Lost ticket requires an exact plate match in active visits and charges `max(computed_parking_fee, lost_min)` (`CAR` Rs 500, `SUV` Rs 750, `TWO_WHEELER` Rs 200), plus any EV charges. | `plate`, active visits, `computed_parking_fee` | `CAR` stays 3h (computed Rs 70) and loses ticket -> `max(70, 500) = Rs 500`. |
| **BR-16** | If `lost_ticket=True` and no active visit matches the exact plate, exit fails with an explicit `UNKNOWN_PLATE_LOST_TICKET` error. | `plate`, active visits | Exit for `KA99ZZ9999` with `lost_ticket=True` when not parked -> error rejected. |
| **BR-17** | Monthly pass costs Rs 2,500 (`CAR`), Rs 3,750 (`SUV`), Rs 800 (`TWO_WHEELER`); bound to 1 plate for the calendar month; mid-month purchase pro-rated as `ceil(fee * remaining_days / 30)` capped at `fee`. | `vehicle_type`, `plate`, `purchase_date` | `CAR` pass bought on 30th of a 31-day month: `remaining_days = 31 - 30 + 1 = 2` -> `ceil(2500 * 2 / 30) = Rs 167`. |
| **BR-18** | Active monthly pass covers `06:00–23:00` daily at Rs 0; uncovered minutes outside `06:00–23:00` are grouped per 24h block and billed at slab/cap/night rates. | `pass`, `entry_time`, `exit_time` | `CAR` pass holder enters 05:30, exits 23:30: `05:30–06:00` (30m) + `23:00–23:30` (30m) = 60m uncovered -> Rs 40. |
| **BR-19** | Presenting a monthly pass bound to a different plate rejects coverage, bills normal slab rate + Rs 100 misuse surcharge, and increments monthly `misuse_count`. | `pass.plate`, `visit.plate` | Pass for `KA01AB1234` used by `KA01CD9999` for 2h `CAR` stay -> Rs 40 slab + Rs 100 misuse = Rs 140; `misuse_count` becomes 1. |
| **BR-20** | After 2 misuses in a month (`misuse_count >= 2`), the pass status becomes `SUSPENDED` and any subsequent use (even by owner) is rejected with an error and billed normally. | `pass.misuse_count`, `pass.status` | On 2nd mismatch, `misuse_count = 2` -> `SUSPENDED`. Next visit with that pass gets no coverage and logs `PASS_SUSPENDED`. |
| **BR-21** | EV charging in an `EV_CAR` bay bills Rs 18 per kWh consumed (`kwh * 18`). EVs in fallback bays cannot charge. | `kwh_used`, `assigned_bay_type` | EV consumes `22.5 kWh` -> `22.5 * 18 = Rs 405.00` EV energy fee. |
| **BR-22** | EV idle fee: after reaching 100% charge, the first 120 minutes (`<= 120` min) in the bay are free; each minute after 120 costs Rs 2/min, capped at Rs 400 per session. | `charge_complete_time`, `exit_time` | Reaches 100% at 14:00; exits 16:00 (120m) -> Rs 0. Exits 17:30 (210m) -> `(210 - 120) * 2 = Rs 180`. |
| **BR-23** | Continuous stay strictly longer than 72 hours (`> 4320` min) is flagged as `OVERSTAY` on the receipt and report. | `stay_minutes` | Stay of 72h 01m -> `overstay_flagged = True`. Stay of 72h 00m -> `False`. |
| **BR-24** | For non-pass stays `> 72` hours, each started 24h day from the 4th day adds Rs 100 (`ceil((minutes - 4320) / 1440) * 100`). Valid pass holders are flagged only (Rs 0 surcharge). | `stay_minutes`, `has_valid_pass` | Non-pass `CAR` stays 75h -> `ceil(3h / 24h) = 1` extra day -> Rs 100 overstay surcharge. |
| **BR-25** | 18% GST applies to all parking fees, surcharges, and EV idle fees (`ROUND_HALF_UP` to 2 decimal places). | `parking_and_idle_subtotal` | Parking Rs 100 + Idle Rs 50 = Rs 150 -> 18% GST = `Rs 27.00`. |
| **BR-26** | 5% GST applies to EV energy fees (`ROUND_HALF_UP` to 2 decimal places), printed as a separate receipt line. | `ev_energy_subtotal` | EV energy Rs 405.00 -> 5% GST = `Rs 20.25`. |
| **BR-27** | Payment must be `CASH`, `CARD`, `UPI`, or `WALLET` and must cover the full grand total in one transaction (no partial payments). | `payment_mode`, `amount_paid`, `grand_total` | Grand total Rs 236.00 paid via `UPI` -> `PAID`. Partial Rs 100 -> rejected. |
| **BR-28** | For `WALLET` payments, if `wallet_balance < grand_total`, payment fails with `INSUFFICIENT_WALLET_BALANCE` and the wallet is not debited. | `wallet_balance`, `grand_total` | Grand total Rs 236.00, wallet Rs 200.00 -> rejected, wallet remains Rs 200.00. |

---

## 3. Billing Evaluation Order

Every exit runs through a fixed, ordered list of pure rule functions (our billing pipeline):

1. **Plate Lookup & Lost-Ticket Check (BR-15, BR-16):** Find the active visit by exact plate match. If `lost_ticket=True` and no match exists, stop with `UNKNOWN_PLATE_LOST_TICKET`.
2. **Pass Validation & Misuse Check (BR-17, BR-19, BR-20):** If a `pass_id` is given:
   - If expired or `SUSPENDED`: reject coverage (`has_valid_pass = False`), record warning/error.
   - If `pass.plate != visit.plate`: reject coverage, add Rs 100 misuse surcharge, increment `misuse_count` (and suspend if `misuse_count >= 2`).
   - Otherwise: `has_valid_pass = True`.
3. **Grace Period Check (BR-08, BR-09):** If `not lost_ticket` and `not has_valid_pass` and `total_minutes <= 15`: base parking fee is Rs 0 (skip steps 4–7; surcharges/EV energy still evaluated if applicable).
4. **Pass Coverage Window Split (BR-18):** Partition the stay into 24-hour blocks from entry. If `has_valid_pass=True`, strip out all minutes inside `06:00–23:00` daily and keep only the uncovered minutes (`23:00–06:00`) in each 24-hour block. Otherwise keep all minutes.
5. **Slab Calculation & 24-Hour Cap (BR-10, BR-11, BR-12, BR-13):** For each 24-hour block, calculate the slab charge from its billable minutes (`ceil` to started hours) and cap each block independently at the daily cap (`Rs 300 CAR / Rs 450 SUV / Rs 80 TWO_WHEELER`). Sum the capped block amounts to get `slab_fee`.
6. **Night Flat Rate Comparison (BR-14):** If the stay is a single-night stay (`< 24h`), entered between `20:00` and `06:00` (inclusive), and exited strictly before `09:00` of that night's morning (and `billable_minutes > 0`), compare `slab_fee` against the flat night rate (`Rs 150 CAR / Rs 225 SUV / Rs 50 TWO_WHEELER`) and take `min(slab_fee, night_flat_rate)`.
7. **Lost-Ticket Minimum Floor (BR-15):** If `lost_ticket=True`, set `base_parking_fee = max(parking_fee_so_far, lost_ticket_minimum)`.
8. **Surcharges & Overstay (BR-03, BR-07, BR-23, BR-24):**
   - Add Rs 50 if non-EV car was assigned to an `EV_CAR` bay at entry.
   - Add `Rs 20 * ceil(total_minutes / 60)` if admitted via a reserved-bay booking.
   - Add Rs 100 pass misuse fee if triggered in step 2.
   - Flag `OVERSTAY` if `total_minutes > 72h`; if `not has_valid_pass`, add `Rs 100 * ceil((total_minutes - 72h) / 24h)`.
9. **EV Energy & Idle Fees (BR-21, BR-22):**
   - `ev_energy_fee = kwh_used * Rs 18` (only in `EV_CAR` bay).
   - `ev_idle_fee = min(Rs 400, max(0, idle_minutes_after_100pct - 120) * Rs 2)`.
10. **GST Calculation (BR-25, BR-26):**
    - `parking_and_idle_subtotal = base_parking_fee + surcharges + overstay + ev_idle_fee`.
    - `gst_18 = round_2dp(parking_and_idle_subtotal * 0.18)` (`ROUND_HALF_UP`).
    - `gst_5 = round_2dp(ev_energy_fee * 0.05)` (`ROUND_HALF_UP`).
    - `grand_total = parking_and_idle_subtotal + gst_18 + ev_energy_fee + gst_5`.
11. **Payment Settlement (BR-27, BR-28):** Validate mode (`CASH`, `CARD`, `UPI`, `WALLET`) and full amount; for `WALLET`, verify `balance >= grand_total` before deducting.

### Worked Example: Night Rate + Slab Cap + Pass Coverage Together

Suppose a **`CAR` monthly pass holder** (`pass_id=P01`, valid, matching plate) enters at **`20:00` on Day 1** and exits at **`08:30` on Day 2** (`12 hours 30 minutes = 750 minutes`), paying by `UPI`.

| Step | Calculation | Amount (Rs) |
|---|---|---|
| Full stay (for reference) | 12h 30m = 13 started hours -> `40 + 11 * 30 = 370`, which hits the **24h slab cap** (`300`). | *(ref: 300.00)* |
| **Step 4: Pass coverage (BR-18)** | `20:00–23:00` (180 min) = **covered (Rs 0)**. `23:00–06:00` (420 min = 7h) = **uncovered**. `06:00–08:30` (150 min) = **covered (Rs 0)**. Billable minutes = `420 min` (7h). | — |
| **Step 5: Slabs & 24h cap (BR-10, BR-13)** | 7 started hours -> first 2h = `40`, remaining 5h = `5 * 30 = 150`. Raw slab = `40 + 150 = 190`. Apply 24h block cap (`300`): `min(190, 300) = 190`. | 190.00 |
| **Step 6: Night rate check (BR-14)** | Entry `20:00` is in `[20:00, 06:00]`, exit `08:30 < 09:00` next day, stay `< 24h`. Night flat = `150`. Compare: `min(190, 150) = 150`. | **150.00** |
| **Step 8–9: Surcharges & EV** | None. | 0.00 |
| **Step 10: GST (BR-25, BR-26)** | `18%` of `150.00` = `27.00`. EV energy GST (`5%`) = `0.00`. | 27.00 |
| **Total Payable (BR-27)** | `150.00 + 27.00` = **Rs 177.00** via `UPI`. | **177.00** |

**Why this evaluation order is correct:**
1. **Pass coverage runs BEFORE slabs** because the pass holder already paid for `06:00–23:00`; subtracting hours after slab pricing would be ambiguous (first-2h Rs 40 vs extra-hour Rs 30).
2. **24-hour cap runs on the slab amount** so no single 24-hour block ever exceeds Rs 300 (`CAR`).
3. **Night rate runs LAST via `min(slab_fee, night_flat)`** because BR-14 gives the flat night rate *"if that is lower"*. If the pass holder had stayed only `22:30–23:30` (30 uncovered min -> Rs 40 slab), `min(40, 150) = Rs 40` avoids overcharging them Rs 150; for 7 uncovered hours (`Rs 190`), `min(190, 150) = Rs 150` gives them the promised night discount.

---

## 4. Ambiguities & Chosen Defaults (`[ASSUMPTION]`)

1. **`[ASSUMPTION]` Night rate for SUV & TWO_WHEELER:** Problem specifies Rs 150 for `CAR`. Since `SUV` slabs are 1.5x `CAR`, `SUV` night rate = `Rs 225`. `TWO_WHEELER` night rate = `Rs 50` (roughly 1/3 of CAR, matching 15/40 and 10/30, and below its Rs 80 daily cap).
2. **`[ASSUMPTION]` Night entry window boundary & midnight crossing:** "Entry between 20:00 and 06:00 and exit before 09:00 next day" means: entry in `[20:00, 23:59]` exiting strictly `< 09:00` the next calendar day, OR entry in `[00:00, 06:00]` inclusive exiting strictly `< 09:00` the same morning, with total stay `< 24h`. Entry at `19:59` does not qualify; entry at `20:00` qualifies.
3. **`[ASSUMPTION]` Lost-ticket minimum for SUV & EV:** `CAR` is Rs 500 and `TWO_WHEELER` is Rs 200. `SUV` uses the 1.5x rule -> `Rs 750`. An EV `CAR` uses `CAR` minimum (`Rs 500`); an EV `SUV` uses `SUV` minimum (`Rs 750`).
4. **`[ASSUMPTION]` Lost ticket with unknown plate:** Exact plate match is required (after `.strip().upper()`). If no active session exists for that plate, the system rejects the exit with `UNKNOWN_PLATE_LOST_TICKET`.
5. **`[ASSUMPTION]` Pro-rating on the 30th of a 31-day month:** Monthly passes run for the calendar month of purchase. Remaining inclusive days = `days_in_month - purchase_day + 1`. On the 30th of a 31-day month, `31 - 30 + 1 = 2` days remain, billed at `ceil(monthly_fee * 2 / 30)` (e.g. `CAR`: `Rs 167`, `TWO_WHEELER`: `Rs 54`). Buying on day 1 of a 31-day month is capped at 100% (`monthly_fee`).
6. **`[ASSUMPTION]` Monthly pass rate for SUV:** `1.5 * 2500 = Rs 3,750`. Renewal extends for the next calendar month at full monthly rate; a `SUSPENDED` pass cannot be used in the current month and resets `misuse_count = 0` only upon renewal for a new month.
7. **`[ASSUMPTION]` Pass outside-window calculation:** When a pass stay crosses `06:00` or `23:00`, each 24-hour block from entry keeps only the minutes outside `[06:00, 23:00]` (minute-by-minute intersection with `[23:00, 06:00)`), sums them per block, and applies slab rates (`ceil(uncovered_minutes / 60)` started hours), block cap, and night rate comparison.
8. **`[ASSUMPTION]` Grace exclusivity & inclusivity:** Grace applies to `stay_minutes <= 15` (so exactly 15 minutes is Rs 0 parking fee). Lost-ticket and pass-holder stays ignore grace. Any EV energy actually consumed is still billed.
9. **`[ASSUMPTION]` Non-EV in EV bay surcharge lock & overflow order:** Non-EV `CAR` tries `CAR` -> `SUV` -> `EV_CAR` (only when both `CAR` and `SUV` are full). Once assigned an `EV_CAR` bay, the Rs 50 surcharge is locked for that visit even if a `CAR` bay frees up before exit.
10. **`[ASSUMPTION]` EV SUV fallback:** An EV `SUV` prefers `EV_CAR`; if full, it falls back to `SUV` (not `CAR`, obeying BR-04) without charging. `TWO_WHEELER` cannot set `is_ev=True` for `EV_CAR` bays.
11. **`[ASSUMPTION]` Reserved-bay capacity & fee:** A valid hourly reservation for `plate` at the entry hour is consumed on admission (`reserved=True`) even if a physical bay is free (or via a pre-allocated slot when walk-in bays are full), and charges `Rs 20 * ceil(stay_minutes / 60)` extra.
12. **`[ASSUMPTION]` Overstay for pass holders:** Continuous stay `> 72h` (`> 4320` min) flags `OVERSTAY` for all vehicles. Non-pass vehicles pay `Rs 100 * ceil((stay_minutes - 4320) / 1440)`; valid active pass holders are flagged `OVERSTAY` with Rs 0 surcharge.
13. **`[ASSUMPTION]` GST scope & rounding:** All calculations use Python `Decimal`. 18% GST applies to parking slabs/night rate, Rs 50 EV-bay surcharge, Rs 100 pass misuse fee, Rs 20/h reservation fee, overstay fee, lost-ticket fee, and EV idle fee. 5% GST applies to EV energy fees. Each GST line is rounded separately to 2 decimal places using `ROUND_HALF_UP`.
14. **`[ASSUMPTION]` Wallet insufficient balance outcome:** If `payment_mode == WALLET` and `wallet_balance < grand_total`, payment fails with `INSUFFICIENT_WALLET_BALANCE`; partial payment is rejected and wallet balance stays unchanged.

---

## 5. Class & Rule-Pipeline Diagram

The billing engine uses a **plain rule-pipeline design**: a simple Python list of pure rule functions (`RULE_PIPELINE`), where each function handles one or two related BR IDs and cites the BR ID in its docstring.

```mermaid
classDiagram
    class Visit {
        +str visit_id
        +str plate
        +VehicleType vehicle_type
        +bool is_ev
        +datetime entry_time
        +BayAssignment bay_assignment
        +SessionState state
        +bool reserved
        +Decimal kwh_used
        +datetime charge_complete_time
    }

    class BayAssignment {
        +str bay_id
        +int level
        +BayType bay_type
        +bool can_charge
        +Decimal ev_bay_surcharge
    }

    class MonthlyPass {
        +str pass_id
        +str plate
        +VehicleType vehicle_type
        +date valid_from
        +date valid_until
        +int misuse_count
        +PassStatus status
    }

    class ExitRequest {
        +str plate
        +datetime exit_time
        +PaymentMode payment_mode
        +bool lost_ticket
        +str pass_id
        +Decimal wallet_balance
        +Decimal amount_paid
    }

    class BillLine {
        +str code
        +str description
        +Decimal amount
        +Decimal gst_rate
        +str br_id
    }

    class Receipt {
        +str receipt_id
        +str visit_id
        +str plate
        +datetime entry_time
        +datetime exit_time
        +list~BillLine~ lines
        +Decimal parking_idle_subtotal
        +Decimal gst_18
        +Decimal ev_energy_subtotal
        +Decimal gst_5
        +Decimal grand_total
        +bool overstay_flagged
        +PaymentMode payment_mode
    }

    class GarageManager {
        +admit(plate, vehicle_type, is_ev, entry_time) Visit
        +record_charge(plate, kwh_used, charge_complete_time) Visit
        +get_active_visit(plate) Visit
        +release_visit(plate) Visit
        +add_reservation(plate, hour_start) None
    }

    class PassManager {
        +issue(pass_id, plate, vehicle_type, purchase_date) MonthlyPass
        +renew(pass_id, renew_date) MonthlyPass
        +validate_for_exit(pass_id, plate, exit_date) tuple
    }

    class BillingEngine {
        +list~Callable~ rule_pipeline
        +calculate_bill(visit, exit_req, pass_mgr) Receipt
    }

    class ReportFormatter {
        +format_receipt(receipt) str
        +format_daily_report(day, receipts) str
    }

    GarageManager "1" --> "*" Visit : creates
    Visit "1" --> "1" BayAssignment : holds
    BillingEngine --> Visit : reads
    BillingEngine --> ExitRequest : reads
    BillingEngine --> PassManager : validates pass
    BillingEngine --> Receipt : produces
    Receipt "1" --> "*" BillLine : contains
    ReportFormatter --> Receipt : formats
```

---

## 6. State Diagrams

### Parking Session Lifecycle

```mermaid
stateDiagram-v2
    [*] --> ENTERED : Vehicle arrives
    ENTERED --> REJECTED : Full and no reservation (BR-06)
    ENTERED --> PARKED : Bay assigned (BR-01..05, BR-07)
    PARKED --> CHARGING : Plugged in at EV_CAR bay (BR-21)
    CHARGING --> IDLE : Reaches 100% charge (BR-22)
    PARKED --> EXITING : Exit requested
    CHARGING --> EXITING : Exit requested
    IDLE --> EXITING : Exit requested
    EXITING --> BILLED : Rule pipeline computes Receipt
    BILLED --> PAID : Full payment accepted (BR-27, BR-28)
    REJECTED --> [*]
    PAID --> [*]
```

### Monthly Pass Lifecycle

```mermaid
stateDiagram-v2
    [*] --> ACTIVE : Pass issued / pro-rated (BR-17)
    ACTIVE --> SUSPENDED : 2 misuses in month (BR-20)
    ACTIVE --> EXPIRED : Calendar month ends
    SUSPENDED --> EXPIRED : Calendar month ends
    EXPIRED --> ACTIVE : Renewed for new month
    SUSPENDED --> ACTIVE : Renewed for new month
```

---

## 7. Module Ownership & Interface Contract

All modules are owned by **`1SnowFlake`** and live under `src/parking/`:

| Module | File(s) | Ownership / Responsibility |
|---|---|---|
| **Shared Interfaces** | `src/parking/interfaces.py` | Enums (`VehicleType`, `BayType`, `SessionState`, `PassStatus`, `PaymentMode`) and dataclasses (`Visit`, `BayAssignment`, `MonthlyPass`, `ExitRequest`, `BillLine`, `Receipt`, `BillingContext`). Written first. |
| **Garage Module** | `src/parking/garage.py` | Config parser for levels/bays/tariffs, reservation registry, capacity checks, bay allocation (BR-01 to BR-07), admission/rejection, bay release. |
| **Pass Module** | `src/parking/passes.py` | Monthly pass manager: issue, renew, mid-month 30-day pro-rating, plate binding, misuse counter, automatic suspension at 2 misuses (BR-17, BR-19, BR-20). |
| **Billing Module** | `src/parking/billing.py` | Time helpers, ordered `RULE_PIPELINE` of pure rule functions (grace, 24h blocks, slabs, cap, night rate, lost ticket, pass 06:00–23:00 split, overstay, EV energy/idle, GST 18%/5%, payment/wallet settlement: BR-08 to BR-28). |
| **Reporting Module** | `src/parking/reporting.py` | Deterministic plain-text exit receipt formatter (line items, pass coverage, GST 18% & 5% separate lines, overstay flag) and daily collection report grouped by payment mode. |
| **IO / CLI Module** | `src/parking/cli.py` | Line-based command-file parser (`CONFIG`, `RESERVE`, `PASS_ISSUE`, `PASS_RENEW`, `ENTER`, `CHARGE`, `EXIT`, `REPORT`), wallet ledger, and CLI entry point (`python -m parking.cli`). |

---

## 8. Edge-Case Table

| Edge Case | Input Scenario | Rule IDs | Expected Outcome | Step-by-Step Amounts (Rs) |
|---|---|---|---|---|
| **Exact 15-min exit** | Regular `CAR`, entry `10:00`, exit `10:15` (15m) | BR-08 | Free grace exit | Base = `0.00`, GST 18% = `0.00`, Total = `0.00` |
| **19:59 vs 20:00 night boundary** | `CAR` A enters `19:59`, exits `08:59` next day (13h); `CAR` B enters `20:00`, exits `08:59` next day (12h 59m) | BR-10, BR-13, BR-14, BR-25 | A misses night window (pays 24h cap); B gets night flat rate | A: raw `370` -> cap `300.00`, GST 18% = `54.00`, Total = **`354.00`**. B: night flat = `150.00`, GST 18% = `27.00`, Total = **`177.00`** |
| **2h vs 2h 01m stay** | `CAR` A stays `120` min; `CAR` B stays `121` min | BR-10, BR-25 | A stays in 1st slab; B crosses into 3rd started hour | A: `40.00` + GST `7.20` = **`47.20`**. B: `40 + 30 = 70.00` + GST `12.60` = **`82.60`** |
| **26-hour stay across 2 blocks** | `CAR` enters Day 1 `10:00`, exits Day 2 `12:00` (26h) | BR-10, BR-13, BR-25 | Block 1 (24h) capped at `300`; Block 2 (2h) = `40` | `300.00 + 40.00 = 340.00`, GST 18% = `61.20`, Total = **`401.20`** |
| **Pass bought on 30th of 31-day month** | `CAR` pass issued on `2026-07-30` (July has 31 days) | BR-17 | Pro-rated for 2 remaining inclusive days (`30, 31`) on 30-day basis, rounded up | `ceil(2500 * 2 / 30) = ceil(166.67)` = **`167`** (`TWO_WHEELER`: **`54`**) |
| **Pass crossing 06:00 and 23:00** | `CAR` pass holder enters `05:30`, exits `23:30` same day | BR-09, BR-10, BR-18, BR-25 | `06:00–23:00` free; `05:30–06:00` (30m) + `23:00–23:30` (30m) = 60m uncovered | 60m = 1 started hour -> `40.00`, GST 18% = `7.20`, Total = **`47.20`** |
| **EV leaves at 120m after 100%** | EV `CAR` in `EV_CAR` bay, 2h stay, `20 kWh`, hits 100% at `12:00`, exits `14:00` (120m idle) | BR-21, BR-22, BR-25, BR-26 | `120 <= 120` -> Rs 0 idle fee; parking + energy billed | Parking `40.00` (GST 18% `7.20`) + Energy `20 * 18 = 360.00` (GST 5% `18.00`) = **`425.20`** |
| **Non-EV in EV bay when CAR frees** | Non-EV `CAR` gets `EV_CAR` bay at `10:00` (all CAR/SUV full); a `CAR` exits at `10:15`; non-EV exits `12:00` | BR-02, BR-03, BR-25 | Rs 50 surcharge locked at entry, still charged at exit | Slab `40.00` + EV-bay surcharge `50.00` = `90.00`, GST 18% = `16.20`, Total = **`106.20`** |
| **Lost ticket unknown plate** | Exit with `lost_ticket=True` for unparked plate `KA99ZZ0000` | BR-16 | Explicit rejection error | `ERROR: UNKNOWN_PLATE_LOST_TICKET` |
| **Pass 2nd misuse -> suspended** | Pass for `KA01AA1111` used twice by `KA01BB2222`, then once by `KA01AA1111` | BR-19, BR-20 | Misuse 1 & 2 pay slab + Rs 100; pass becomes `SUSPENDED`; 3rd use rejected | Misuse: `40 + 100 = 140` + GST `25.20` = `165.20`. 3rd visit: `PASS_SUSPENDED`, normal `47.20` |
| **Wallet insufficient balance** | Grand total `236.00`, `WALLET` balance `200.00` | BR-27, BR-28 | Payment rejected, balance stays `200.00` | `ERROR: INSUFFICIENT_WALLET_BALANCE` |

---

## 9. Test Plan Table

| BR ID | Test Scenario | Expected Result |
|---|---|---|
| **BR-01** | EV `CAR` prefers `EV_CAR`; falls back to `CAR` with `can_charge=False`; EV `SUV` falls back to `SUV`. | Bay type matches preference/fallback and `can_charge` is set properly. |
| **BR-02** | Non-EV `CAR` tries `CAR`, then `SUV`, and uses `EV_CAR` only when both `CAR` and `SUV` are full. | Non-EV `CAR` takes `SUV` if available; only takes `EV_CAR` when `CAR=0` and `SUV=0`. |
| **BR-03** | Non-EV `CAR` in `EV_CAR` bay pays Rs 50 even after another `CAR` bay frees up before exit. | Receipt includes `EV_BAY_SURCHARGE` Rs 50.00 + 18% GST. |
| **BR-04** | Non-EV `SUV` rejected when `SUV` bays are full even if `CAR` bays are free. | Entry state is `REJECTED` (never placed in `CAR` bay). |
| **BR-05** | `TWO_WHEELER` rejected when `TWO_WHEELER` bays are full even if `CAR` bays are free. | Entry state is `REJECTED`. |
| **BR-06** | Vehicle rejected when eligible bays are full and no reservation exists. | `Visit.state == REJECTED` with clear capacity error message. |
| **BR-07** | Reserved plate admitted when walk-in bays are full; billed Rs 20 per started hour. | Admitted (`PARKED`); 2h 15m stay adds `3 * 20 = Rs 60` reservation fee. |
| **BR-08** | Regular `CAR` exits at exactly 15 minutes (`<= 15m`). | Parking fee = Rs 0.00. |
| **BR-09** | Lost-ticket exit at 10m and pass exit at 10m outside window do not get grace. | Lost ticket pays Rs 500 min; pass exit at 23:10 pays 1h outside slab. |
| **BR-10** | `CAR` stays 2h 00m vs 2h 01m. | 2h 00m = Rs 40; 2h 01m = Rs 70. |
| **BR-11** | `SUV` stays 3h 00m and 12h 00m. | 3h = `60 + 45 = Rs 105`; 12h hits cap Rs 450. |
| **BR-12** | `TWO_WHEELER` stays 2h 00m and 4h 30m. | 2h = Rs 15; 4h 30m = `15 + 3*10 = Rs 45`. |
| **BR-13** | `CAR` stays 26h across two 24h blocks (`24h + 2h`). | Block 1 capped Rs 300 + Block 2 Rs 40 = Rs 340. |
| **BR-14** | `CAR` enters `19:59` vs `20:00` and exits `08:59` next day; also short night stay `< Rs 150`. | `19:59` pays Rs 300; `20:00` pays Rs 150; 1h night stay pays Rs 40 (`min(40, 150)`). |
| **BR-15** | Lost ticket on parked `CAR` (2h stay vs 24h stay) and `TWO_WHEELER`. | `max(40, 500) = 500` for `CAR`; `max(15, 200) = 200` for `TWO_WHEELER`. |
| **BR-16** | Lost ticket for plate not in active log. | Explicit `UNKNOWN_PLATE_LOST_TICKET` error raised/returned. |
| **BR-17** | Monthly pass issue on 1st vs 30th of 31-day month (`CAR` & `TWO_WHEELER`). | Day 1 = Rs 2500/800; Day 30 = Rs 167/54. |
| **BR-18** | Pass holder enters `05:30` and exits `23:30` same day; and `20:00` to `08:30` next day. | `05:30–23:30` bills 60m = Rs 40; `20:00–08:30` bills `min(190, 150) = Rs 150`. |
| **BR-19** | Different plate uses an active pass. | Coverage denied, Rs 100 misuse fee added, `misuse_count == 1`. |
| **BR-20** | Second misuse suspends pass; subsequent owner visit gets error & normal bill. | `status == SUSPENDED` after 2nd misuse; 3rd visit billed normally with `PASS_SUSPENDED` note. |
| **BR-21** | EV charges `22.5 kWh` in `EV_CAR` bay; EV in fallback `CAR` bay cannot charge. | `22.5 * 18 = Rs 405.00` energy fee; fallback `CHARGE` returns error. |
| **BR-22** | EV leaves at `120` min vs `121` min vs `400` min after 100% charge. | 120m = Rs 0; 121m = Rs 2; 400m = `(400-120)*2 = 560` -> capped at Rs 400. |
| **BR-23** | Stay of `72h 00m` vs `72h 01m`. | `72h 00m`: `overstay_flagged=False`; `72h 01m`: `overstay_flagged=True`. |
| **BR-24** | Non-pass `75h` stay vs pass holder `75h` stay. | Non-pass gets Rs 100 overstay surcharge; pass holder flagged with Rs 0 surcharge. |
| **BR-25** | 18% GST on parking + surcharges + EV idle with half-up rounding. | Exact `Decimal` 2-dp 18% GST line matches expected value. |
| **BR-26** | 5% GST on EV energy shown separately from 18% parking/idle GST. | Receipt shows separate `GST_18` and `GST_5` lines. |
| **BR-27** | Payment in `CASH`, `CARD`, `UPI`, `WALLET`, and rejected partial payment. | All 4 modes succeed on full amount; partial payment rejected. |
| **BR-28** | `WALLET` payment when balance `< grand_total` vs `>= grand_total`. | Rejected when short (balance unchanged); deducted when sufficient. |
