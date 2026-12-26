from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


def _load_validator_module():
    root = Path(__file__).resolve().parents[1]
    script_path = root / "scripts" / "validate_trade_csv.py"
    spec = importlib.util.spec_from_file_location("validate_trade_csv", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["validate_trade_csv"] = module
    spec.loader.exec_module(module)
    return module


validator = _load_validator_module()


def _write_csv(tmp_path: Path, rows: list[str]) -> Path:
    path = tmp_path / "trade_orders_test.csv"
    header = "asset,basket,side,r_size,entry_low,entry_high,sl,tp,fresh,fund_note"
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def test_long_worst_case_rr_uses_entry_high():
    # entry_high=110, sl=100 -> risk=10; tp=125 -> reward=15 => R:R = 1.50
    rr = validator.calc_worst_case_rr("LONG", entry_low=100.0, entry_high=110.0, sl=100.0, tp=125.0)
    assert rr == pytest.approx(1.5)


def test_short_worst_case_rr_uses_entry_low():
    # entry_low=90, sl=100 -> risk=10; tp=75 -> reward=15 => R:R = 1.50
    rr = validator.calc_worst_case_rr("SHORT", entry_low=90.0, entry_high=95.0, sl=100.0, tp=75.0)
    assert rr == pytest.approx(1.5)


def test_filter_row_returns_none_rr():
    assert validator.calc_worst_case_rr("FILTER", None, None, None, None) is None


@pytest.mark.parametrize(
    ("side", "entry_low", "entry_high", "sl", "tp"),
    [
        ("LONG", 100.0, 105.0, 105.0, 120.0),   # risk == 0
        ("SHORT", 100.0, 105.0, 99.0, 80.0),    # risk < 0
    ],
)
def test_non_positive_risk_raises(side, entry_low, entry_high, sl, tp):
    with pytest.raises(ValueError):
        validator.calc_worst_case_rr(side, entry_low, entry_high, sl, tp)


def test_valid_csv_passes_with_usd_warning(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path,
        [
            "EUR/USD,USD / makro-komoditní SHORT,SHORT,1.00,1.0600,1.0700,1.0750,1.0375,true,FX",
            "S&P 500,Akciový index,LONG,0.50,7400,7420,7320,7570,true,index",
            "DXY,Makro filtry,FILTER,0.00,,,,true,filtr",
        ],
    )

    errors, warnings = validator.validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert errors == []
    assert len(warnings) == 1
    assert "USD / makro-komoditní" in warnings[0]


def test_stale_row_fails_validation(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path,
        [
            "Bitcoin,Krypto / rizikové beta,LONG,0.50,49700,50100,46000,57500,false,stale",
        ],
    )

    errors, _ = validator.validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert any("fresh='false'" in e for e in errors)


def test_rr_below_threshold_fails_validation(tmp_path: Path):
    # EUR/USD SHORT: worst_entry=1.0632, sl=1.0781 (risk=0.0149), tp=1.0514 (reward=0.0118) => R:R ~ 0.79
    csv_path = _write_csv(
        tmp_path,
        [
            "EUR/USD,USD / makro-komoditní SHORT,SHORT,0.75,1.0632,1.0717,1.0781,1.0514,true,FX",
        ],
    )

    errors, _ = validator.validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert any("EUR/USD (SHORT)" in e and "0.79 < 1.50" in e for e in errors)


def test_exceeding_max_r_budget_fails_validation(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path,
        [
            "Bitcoin,Krypto / rizikové beta,LONG,1.50,49700,50100,46000,57500,true,krypto",
            "S&P 500,Akciový index,LONG,1.25,7400,7420,7320,7570,true,index",
        ],
    )

    errors, _ = validator.validate_csv(csv_path, min_rr=1.50, max_r_total=2.50)

    assert any("2.75R > 2.50R" in e for e in errors)


def test_cli_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bad_csv = _write_csv(
        tmp_path,
        [
            "EUR/USD,USD / makro-komoditní SHORT,SHORT,0.75,1.0632,1.0717,1.0781,1.0514,true,FX",
        ],
    )
    monkeypatch.setattr(sys, "argv", ["validate_trade_csv.py", str(bad_csv)])
    assert validator.main() == 1

    good_csv = _write_csv(
        tmp_path,
        [
            "S&P 500,Akciový index,LONG,0.50,7400,7420,7320,7570,true,index",
        ],
    )
    monkeypatch.setattr(sys, "argv", ["validate_trade_csv.py", str(good_csv)])
    assert validator.main() == 0
