"""Golden-file end-to-end test and CLI command coverage."""

from pathlib import Path

from parking.cli import main, run_command_file

ROOT = Path(__file__).resolve().parent.parent


def test_golden_sample_commands_match_expected_output():
    """Verify full CLI output on data/sample_commands.txt matches golden output exactly."""
    actual = run_command_file(ROOT / "data" / "sample_commands.txt").strip()
    expected = (ROOT / "data" / "expected" / "sample_output.txt").read_text(encoding="utf-8").strip()
    assert actual == expected


def test_golden_daily_reports_match_expected():
    """Verify all three daily collection reports match data/expected/daily_reports.txt."""
    actual = run_command_file(ROOT / "data" / "sample_commands.txt")
    expected_reports = (ROOT / "data" / "expected" / "daily_reports.txt").read_text(encoding="utf-8").strip()
    for block in expected_reports.split("\n\n"):
        assert block.strip() in actual


def test_cli_main_writes_output_file(tmp_path: Path):
    """CLI main() writes formatted output when -o is provided."""
    cmd_file = tmp_path / "mini.txt"
    out_file = tmp_path / "nested" / "out.txt"
    cmd_file.write_text(
        "\n".join(
            [
                "CONFIG LEVEL 1 TWO_WHEELER=1 CAR=1 SUV=1 EV_CAR=1",
                "TARIFF CAR FIRST2H=40 EXTRA_HR=30 CAP=300 NIGHT=150 LOST=500 PASS=2500",
                "ENTER KA01MN0001 CAR NO_EV 2026-10-01T10:00",
                "EXIT KA01MN0001 2026-10-01T12:00 CASH",
                "REPORT 2026-10-01",
            ]
        ),
        encoding="utf-8",
    )
    rc = main([str(cmd_file), "-o", str(out_file)])
    assert rc == 0
    text = out_file.read_text(encoding="utf-8")
    assert "Grand Total           : Rs 47.20" in text
    assert "Paid Visits      : 1" in text


def test_cli_handles_rejections_and_malformed_lines():
    """CLI reports capacity rejection and malformed lines without crashing."""
    from parking.cli import GarageCommandRunner

    runner = GarageCommandRunner()
    outputs = runner.run_lines(
        [
            "CONFIG LEVEL 1 TWO_WHEELER=0 CAR=1 SUV=0 EV_CAR=0",
            "ENTER KA01A1 CAR NO_EV 2026-10-01T10:00",
            "ENTER KA01A2 CAR NO_EV 2026-10-01T10:05",
            "CHARGE KA01A1 5.0 NONE",
            "EXIT KA01NOPE 2026-10-01T10:10 CASH",
            "BOGUS_CMD 123",
        ]
    )
    assert any("REJECTED: KA01A2" in line for line in outputs)
    assert any("EV_CHARGING_NOT_AVAILABLE" in line for line in outputs)
    assert any("ERROR: UNKNOWN_PLATE for KA01NOPE" in line for line in outputs)
    assert any("Unknown command: BOGUS_CMD" in line for line in outputs)
