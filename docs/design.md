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
