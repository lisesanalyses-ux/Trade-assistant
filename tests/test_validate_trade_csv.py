from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.validate_trade_csv import build_dashboard_payload, validate_csv


def _write_csv(tmp_path: Path, rows: list[str]) -> Path:
    header = "asset,basket,side,r_size,entry_low,entry_high,sl,tp,fresh,fund_note"
    csv_path = tmp_path / "trade_orders_test.csv"
    csv_path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return csv_path


def test_filter_stale_returns_warning_only(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            "Bitcoin,Krypto / rizikové beta,LONG,0.50,49716.5,50115.83,46172.45,56030.90,true,sleva 22%",
            "DXY,Makro filtry,FILTER,0.00,,,,false,filtr",
            "VIX,Makro filtry,FILTER,0.00,,,,false,filtr",
        ],
    )

    errors, warnings = validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert errors == []
    assert len(warnings) == 2
    assert any("DXY" in w and "neblokuje CI" in w for w in warnings)
    assert any("VIX" in w and "neblokuje CI" in w for w in warnings)


def test_long_stale_returns_error(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            "Bitcoin,Krypto / rizikové beta,LONG,0.50,49716.5,50115.83,46172.45,56030.90,false,sleva 22%",
            "DXY,Makro filtry,FILTER,0.00,,,,true,filtr",
        ],
    )

    errors, warnings = validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert len(errors) == 1
    assert "Bitcoin" in errors[0]
    assert "fresh=" in errors[0]
    assert warnings == []


def test_short_stale_returns_error(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            "EUR/USD,USD / makro-komoditní SHORT,SHORT,0.25,1.0632,1.0717,1.0781,1.0408,false,FX",
            "DXY,Makro filtry,FILTER,0.00,,,,true,filtr",
        ],
    )

    errors, warnings = validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert len(errors) == 1
    assert "EUR/USD" in errors[0]
    assert "fresh=" in errors[0]
    assert warnings == []


def test_mixed_stale_filter_and_active_returns_both_warning_and_error(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            "Crude Oil,USD / makro-komoditní SHORT,SHORT,0.25,80.606,81.254,85.138,73.808,false,proxy",
            "DXY,Makro filtry,FILTER,0.00,,,,false,filtr",
        ],
    )

    errors, warnings = validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert len(errors) == 1
    assert "Crude Oil" in errors[0]
    assert len(warnings) == 1
    assert "DXY" in warnings[0]


def test_build_dashboard_payload_counts_and_risk_budget(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            "Bitcoin,Krypto / rizikové beta,LONG,0.50,49716.5,50115.83,46172.45,56030.90,true,sleva 22%",
            "Gold,USD / makro-komoditní SHORT,SHORT,0.25,3632.11,3661.29,3803.51,3375.01,true,proxy",
            "DXY,Makro filtry,FILTER,0.00,,,,false,filtr",
        ],
    )

    payload = build_dashboard_payload(csv_path, min_rr=1.50, max_r_total=2.50)

    assert payload["source_log"] == "trade_orders_test.csv"
    assert payload["risk_budget"] == {
        "total_r": 0.75,
        "max_r": 2.5,
        "usd_basket_r": 0.25,
        "usd_share_pct": 33.3,
    }
    assert payload["counts"] == {"total": 3, "active": 2, "stale": 1}
    assert len(payload["items"]) == 3


def test_cli_output_json_stale_filter_exits_0(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            "Bitcoin,Krypto / rizikové beta,LONG,0.50,49716.5,50115.83,46172.45,56030.90,true,sleva 22%",
            "DXY,Makro filtry,FILTER,0.00,,,,false,filtr",
        ],
    )
    out_json = tmp_path / "latest.json"

    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "validate_trade_csv.py"),
            str(csv_path),
            "--min-rr",
            "1.50",
            "--max-r",
            "2.50",
            "--output-json",
            str(out_json),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode == 0
    assert "WARN:" in proc.stdout
    assert "DXY" in proc.stdout
    assert out_json.exists()

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["counts"]["stale"] == 1
    assert payload["source_log"] == "trade_orders_test.csv"


def test_cli_output_json_stale_long_exits_1(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        [
            "Bitcoin,Krypto / rizikové beta,LONG,0.50,49716.5,50115.83,46172.45,56030.90,false,sleva 22%",
            "DXY,Makro filtry,FILTER,0.00,,,,true,filtr",
        ],
    )
    out_json = tmp_path / "latest.json"

    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "validate_trade_csv.py"),
            str(csv_path),
            "--min-rr",
            "1.50",
            "--max-r",
            "2.50",
            "--output-json",
            str(out_json),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode == 1
    assert "ERROR:" in proc.stderr
    assert "Bitcoin" in proc.stderr
    assert not out_json.exists()
