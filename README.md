# PS-041 · Parking Garage Billing Engine

A command-file-driven billing engine for a multi-level parking garage supporting vehicle bay allocation (`TWO_WHEELER`, `CAR`, `SUV`, `EV_CAR`), time-slab tariffs, 15-minute grace periods, overnight flat rates, lost tickets, plate-bound monthly passes with misuse suspension, EV energy + idle billing, overstay tracking, split GST (18% / 5%), and daily collection reports.

## Requirements

- **Python 3.10+**
- **Dependencies** (`requirements.txt`): `pytest>=8.0`, `pytest-cov>=5.0` (application code uses the Python standard library only).

Install test dependencies:

```powershell
pip install -r requirements.txt
```

## Quick Start

### Run the Test Suite (One Command)

```powershell
pytest
```

Run with line-by-line coverage:

```powershell
pytest --cov=src/parking --cov-report=term-missing
```

### Run on a Command File

On Windows PowerShell:

```powershell
$env:PYTHONPATH = "src"
python -m parking.cli data/sample_commands.txt
```

To save output to a file:

```powershell
$env:PYTHONPATH = "src"
python -m parking.cli data/sample_commands.txt -o output.txt
```

## Command-File Format

Blank lines and lines starting with `#` are ignored. Timestamps use ISO-8601 format (`YYYY-MM-DDTHH:MM`).

| Command | Syntax | Purpose |
|---|---|---|
| `CONFIG` | `CONFIG LEVEL <n> TWO_WHEELER=<c> CAR=<c> SUV=<c> EV_CAR=<c>` | Add bays on a garage level |
| `TARIFF` | `TARIFF <TYPE> FIRST2H=<x> EXTRA_HR=<x> CAP=<x> NIGHT=<x> LOST=<x> PASS=<x>` | Override tariff numbers for a vehicle type |
| `WALLET` | `WALLET <plate> <balance>` | Set starting wallet balance for a plate |
| `RESERVE` | `RESERVE <plate> <YYYY-MM-DDTHH:MM>` | Reserve a bay for the plate's entry hour |
| `PASS_ISSUE` | `PASS_ISSUE <pass_id> <plate> <TYPE> <YYYY-MM-DD>` | Issue a new plate-bound monthly pass (pro-rated mid-month) |
| `PASS_RENEW` | `PASS_RENEW <pass_id> <YYYY-MM-DD>` | Renew an existing pass for a new month |
| `ENTER` | `ENTER <plate> <TYPE> <EV\|NO_EV> <YYYY-MM-DDTHH:MM>` | Admit vehicle and allocate bay (or reject if full) |
| `CHARGE` | `CHARGE <plate> <kwh> <YYYY-MM-DDTHH:MM\|NONE>` | Record EV kWh delivered and optional 100%-charge timestamp |
| `EXIT` | `EXIT <plate> <YYYY-MM-DDTHH:MM> <CASH\|CARD\|UPI\|WALLET> [PASS=<id>] [LOST=YES\|NO]` | Settle exit, print receipt, and release bay |
| `REPORT` | `REPORT <YYYY-MM-DD>` | Print daily collection report by payment mode |

## Project Structure

```text
├── src/parking/
│   ├── interfaces.py   # Shared enums, tariffs, and dataclasses (Visit, Receipt, etc.)
│   ├── garage.py       # Level/bay config, allocation rules (BR-01..BR-07), reservations
│   ├── passes.py       # Monthly pass issue/renew, pro-rating, misuse & suspension
│   ├── billing.py      # Ordered RULE_PIPELINE of pure BR functions (BR-08..BR-28)
│   ├── reporting.py    # Deterministic receipt and daily report formatters
│   └── cli.py          # Line-based command-file parser and CLI entry point
├── tests/
│   ├── test_happy_path.py         # Core happy-path unit tests
│   ├── test_garage_allocation.py  # Bay allocation, overflow, capacity & reservation tests
│   ├── test_billing_rules.py      # Table-driven tests for all slabs, passes, EV & GST
│   ├── test_golden_cli.py         # End-to-end golden output diff against /data/expected
│   └── test_rule_coverage.py      # Fails if any BR-xx in design.md lacks a test
├── data/
│   ├── sample_commands.txt        # 300-bay, 3-day sample scenario (40 visits, 6 passes, 8 EV)
│   └── expected/                  # Hand-verified receipts and daily collection reports
├── docs/
│   ├── design.md                  # Glossary, BR register, diagrams, evaluation order, edge cases
│   ├── design.pdf                 # PDF export of design.md with rendered diagrams
│   └── demo_script.md             # 5-minute narrated demo script
├── DECISIONS.md                   # Design assumptions and trade-off log
├── pyproject.toml                 # Configures pytest pythonpath=["src"]
└── requirements.txt               # Test dependencies (pytest, pytest-cov)
```
