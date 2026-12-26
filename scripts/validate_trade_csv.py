#!/usr/bin/env python3
"""Validátor obchodního CSV pro Daily_trade (CI / GitHub Actions) + export JSON."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return float(cleaned)


def calc_worst_case_rr(
    side: str,
    entry_low: float | None,
    entry_high: float | None,
    sl: float | None,
    tp: float | None,
) -> float | None:
    side_u = side.strip().upper()
    if side_u == "FILTER":
        return None
    if None in (entry_low, entry_high, sl, tp):
        raise ValueError("Chybí entry_low, entry_high, sl nebo tp pro aktivní obchod.")

    assert entry_low is not None and entry_high is not None and sl is not None and tp is not None

    if side_u == "LONG":
        worst_entry = entry_high
        risk = worst_entry - sl
        reward = tp - worst_entry
    elif side_u == "SHORT":
        worst_entry = entry_low
        risk = sl - worst_entry
        reward = worst_entry - tp
    else:
        raise ValueError(f"Neznámý směr: {side}")

    if risk <= 0:
        raise ValueError(f"Neplatné riziko (risk={risk:.6f} <= 0).")
    return reward / risk


def validate_csv(
    csv_path: Path,
    min_rr: float = 1.50,
    max_r_total: float = 2.50,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    total_r = 0.0
    usd_r = 0.0

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        required = {"asset", "basket", "side", "r_size", "entry_low", "entry_high", "sl", "tp", "fresh"}
        missing_cols = required - set(reader.fieldnames or [])
        if missing_cols:
            return [f"Chybí povinné sloupce v CSV: {', '.join(sorted(missing_cols))}"], []

        for idx, row in enumerate(reader, start=2):
            asset = (row.get("asset") or "").strip() or f"řádek {idx}"
            basket = (row.get("basket") or "").strip()
            side = (row.get("side") or "").strip().upper()
            fresh_raw = (row.get("fresh") or "").strip().lower()

            if fresh_raw != "true":
                if side == "FILTER":
                    warnings.append(
                        f"Filtr {asset}: fresh='{row.get('fresh')}' (varování, neblokuje CI)."
                    )
                else:
                    errors.append(f"{asset}: fresh='{row.get('fresh')}' (vyžadováno true).")

            try:
                r_size = float((row.get("r_size") or "0").strip())
            except ValueError:
                errors.append(f"{asset}: neplatné r_size='{row.get('r_size')}'.")
                continue

            total_r += r_size
            if "USD" in basket.upper():
                usd_r += r_size

            if side in ("LONG", "SHORT"):
                try:
                    rr = calc_worst_case_rr(
                        side=side,
                        entry_low=parse_float(row.get("entry_low")),
                        entry_high=parse_float(row.get("entry_high")),
                        sl=parse_float(row.get("sl")),
                        tp=parse_float(row.get("tp")),
                    )
                except ValueError as exc:
                    errors.append(f"{asset}: {exc}")
                    continue

                if rr is None or rr < min_rr:
                    rr_str = "N/A" if rr is None else f"{rr:.2f}"
                    errors.append(f"{asset} ({side}): R:R z nejhorší hrany = {rr_str} < {min_rr:.2f}.")

    if total_r > max_r_total:
        errors.append(f"Překročen celkový rozpočet rizika: {total_r:.2f}R > {max_r_total:.2f}R.")

    if total_r > 0 and (usd_r / total_r) > 0.50:
        warnings.append(
            f"Koncentrace USD / makro-komodit: {usd_r:.2f}R / {total_r:.2f}R ({usd_r / total_r:.0%})."
        )

    return errors, warnings


def build_dashboard_payload(
    csv_path: Path,
    min_rr: float = 1.50,
    max_r_total: float = 2.50,
) -> dict[str, object]:
    items: list[dict[str, object]] = []
    total_r = 0.0
    usd_r = 0.0
    active_count = 0
    stale_count = 0

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            asset = (row.get("asset") or "").strip()
            basket = (row.get("basket") or "").strip()
            side = (row.get("side") or "FILTER").strip().upper()
            fresh = (row.get("fresh") or "").strip().lower() == "true"
            r_size = parse_float(row.get("r_size")) or 0.0
            entry_low = parse_float(row.get("entry_low"))
            entry_high = parse_float(row.get("entry_high"))
            sl = parse_float(row.get("sl"))
            tp = parse_float(row.get("tp"))
            fund_note = (row.get("fund_note") or "").strip()

            total_r += r_size
            if "USD" in basket.upper():
                usd_r += r_size
            if not fresh:
                stale_count += 1

            worst_rr = None
            if side in ("LONG", "SHORT"):
                active_count += 1
                worst_rr = calc_worst_case_rr(side, entry_low, entry_high, sl, tp)

            items.append(
                {
                    "asset": asset,
                    "basket": basket,
                    "side": side,
                    "r_size": r_size,
                    "entry_low": entry_low,
                    "entry_high": entry_high,
                    "sl": sl,
                    "tp": tp,
                    "worst_case_rr": round(worst_rr, 2) if worst_rr is not None else None,
                    "fresh": fresh,
                    "fund_note": fund_note,
                }
            )

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source_log": csv_path.name,
        "risk_budget": {
            "total_r": round(total_r, 2),
            "max_r": round(max_r_total, 2),
            "usd_basket_r": round(usd_r, 2),
            "usd_share_pct": round((usd_r / total_r) * 100, 1) if total_r > 0 else 0.0,
        },
        "counts": {
            "total": len(items),
            "active": active_count,
            "stale": stale_count,
        },
        "min_rr": min_rr,
        "items": items,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validace Daily_trade CSV v CI.")
    parser.add_argument("csv_file", type=Path, help="Cesta k CSV souboru")
    parser.add_argument("--min-rr", type=float, default=1.50, help="Minimální R:R z nejhorší hrany")
    parser.add_argument("--max-r", type=float, default=2.50, help="Maximální součet r_size")
    parser.add_argument("--output-json", type=Path, default=None, help="Cesta pro výstupní JSON podklad")
    args = parser.parse_args()

    if not args.csv_file.exists():
        print(f"ERROR: Soubor neexistuje: {args.csv_file}", file=sys.stderr)
        return 1

    errors, warnings = validate_csv(args.csv_file, min_rr=args.min_rr, max_r_total=args.max_r)

    for w in warnings:
        print(f"WARN: {w}")
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)

    if errors:
        print(f"Validace selhala ({len(errors)} chyb).", file=sys.stderr)
        return 1

    if args.output_json is not None:
        payload = build_dashboard_payload(args.csv_file, min_rr=args.min_rr, max_r_total=args.max_r)
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote JSON: {args.output_json}")

    print(f"OK: {args.csv_file} splňuje limity (min R:R >= {args.min_rr:.2f}, max R <= {args.max_r:.2f}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
