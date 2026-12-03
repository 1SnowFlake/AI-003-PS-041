# Decision Log (`PS-041`)

1. Use Python `Decimal` with `ROUND_HALF_UP` to 2 decimal places for all money and GST lines - because binary floats introduce paisa rounding drift on receipts and daily totals.
2. Structure billing as a plain ordered list of pure rule functions (`RULE_PIPELINE`) - because each business rule can be read, tested, and reordered in isolation without class inheritance magic.
3. Evaluate Pass coverage (`06:00-23:00`) before slabs, then 24h cap, then Night rate `min(slab, flat)` - because pass hours are already prepaid and night rate applies only when cheaper than the billable slab fee.
4. Set `SUV` night rate to Rs 225, lost-ticket minimum to Rs 750, and monthly pass to Rs 3,750 - because the brief defines `SUV` tariffs as 1.5x `CAR` rates.
5. Set `TWO_WHEELER` night flat rate to Rs 50 - because two-wheeler slabs are roughly one-third of `CAR` rates and Rs 50 stays below its Rs 80 daily cap.
6. Treat the night window `[20:00, 06:00]` inclusive with exit strictly `< 09:00` for single-night stays (`< 24h`) - because 20:00 is the stated start boundary while "before 09:00" excludes 09:00 and multi-day stays.
7. Require exact normalized uppercase plate match for lost tickets and reject unknown plates with `UNKNOWN_PLATE_LOST_TICKET` - because the brief specifies exact plate lookup and we cannot fabricate entry times.
8. Pro-rate mid-month passes using `ceil(monthly_fee * (days_in_month - purchase_day + 1) / 30)` capped at `monthly_fee` - because buying on the 30th of a 31-day month leaves 2 inclusive days and avoids zero-day passes.
9. Bill outside-pass-window hours by summing uncovered minutes (`23:00-06:00`) inside each 24-hour block - because splitting across 06:00 and 23:00 inside one stay should bill total uncovered time fairly without double-charging the first-2h slab.
10. Lock the Rs 50 non-EV-in-EV-bay surcharge onto `BayAssignment` at entry time - because occupying a scarce EV bay during full capacity is decided at admission, even if a `CAR` bay frees before exit.
11. Route EV `SUV` fallback to `SUV` bays (never `CAR`) and allow non-EV `CAR` to try `SUV` before `EV_CAR` - because BR-04 forbids SUVs in `CAR` bays and BR-02 allows non-EV cars in `EV_CAR` only when both `CAR` and `SUV` bays are full.
12. Apply 15-minute grace (`<= 15` min inclusive) only to regular base parking, not lost tickets or monthly passes - because BR-08/BR-09 explicitly exempt lost-ticket and pass exits while surcharges/EV energy reflect actual bay/energy use.
13. Tax parking, surcharges, overstay, reservation, and EV idle fees at 18% GST and EV kWh energy at 5% GST on separate lines - because BR-25/BR-26 mandate separate tax buckets on every exit receipt.
14. Flag pass holders as `OVERSTAY` beyond 72 hours with Rs 0 overstay surcharge while billing non-pass stays Rs 100/day from day 4 - because BR-24 explicitly exempts pass holders from the surcharge.
15. Reject `WALLET` exits with `INSUFFICIENT_WALLET_BALANCE` and reject `amount_paid < grand_total` without partial debit - because BR-27/BR-28 forbid partial payments.
16. Isolate command-file parsing in `src/parking/cli.py` using a simple line-based format - because Week 2 sample files can be adapted inside one parser module without touching billing or garage logic.
