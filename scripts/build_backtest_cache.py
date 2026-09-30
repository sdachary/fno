"""Build the derived archive the backtest walks, once.

Loading the bhavcopy costs ~320s per pass because it unzips 869 files, and a
backtest needs several: the lot timeline, the spread sweep, the random baseline
and the three frozen windows. So the per-session rows the engine actually reads
are extracted once into a cache, and every run after that is seconds.

The cache is a pickle rather than a CSV because the rows are dicts of mixed
types and round-tripping them through text costs more code than it saves. It is
derived data, not evidence: `derivation` records the archive it came from, and
`--rebuild` regenerates it when the archive moves.
"""

from __future__ import annotations

import argparse
import csv
import pathlib
import pickle
import sys
from datetime import datetime
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import nse  # noqa: E402

CACHE = pathlib.Path("data/nse/derived/backtest_sessions.pkl")
# The identity columns have to be here, not just the prices. A cache holding
# only OHLC turns every row into an anonymous future: `OPTION_TYP` reads None on
# all 2121 rows of a session, the chain is silently empty, and the backtest then
# reports zero trades for a reason that looks exactly like the gate refusing
# every setup.
FIELDS = (
    "INSTRUMENT",
    "SYMBOL",
    "EXPIRY_DT",
    "STRIKE_PR",
    "OPTION_TYP",
    "OPEN",
    "HIGH",
    "LOW",
    "CLOSE",
    "CONTRACTS",
    "SETTLE_PR",
    "OPEN_INT",
    "CHG_IN_OI",
)


def index_bars(dest: pathlib.Path) -> list[dict[str, Any]]:
    """The continuous Nifty 50 OHLCV series, de-duplicated across yearly files."""
    seen: dict[Any, dict[str, float]] = {}
    for path in sorted(dest.glob("ind_close_all_*.csv")):
        with path.open() as handle:
            for row in csv.DictReader(handle):
                if row.get("Index Name") != "Nifty 50":
                    continue
                day = datetime.strptime(row["Index Date"], "%d-%m-%Y").date()
                seen[day] = {
                    "open": float(row["Open Index Value"]),
                    "high": float(row["High Index Value"]),
                    "low": float(row["Low Index Value"]),
                    "close": float(row["Closing Index Value"]),
                    "volume": float(row["Volume"]),
                }
    return [
        {"date": day.isoformat(), **bars}
        for day, bars in sorted(seen.items())
    ]


def build(dest: pathlib.Path, symbol: str = "NIFTY") -> dict[str, Any]:
    """Every session shared by the index series and the bhavcopy.

    Only shared sessions are kept: a day with a chain but no index bar cannot
    produce features, and a day with an index bar but no chain has nothing to
    trade, so including either would report coverage the archive does not have.
    """
    bars = index_bars(dest / "index")
    fo = {
        nse._fo_stamp_to_date(path.name): path
        for path in sorted((dest / "fo").glob("fo*bhav.csv.zip"))
    }
    fo = {day: path for day, path in fo.items() if day is not None}

    sessions: list[dict[str, Any]] = []
    skipped_no_index: list[str] = []
    skipped_unreadable: list[str] = []
    for i, bar in enumerate(bars):
        day = datetime.strptime(bar["date"], "%Y-%m-%d").date()
        path = fo.get(day)
        if path is None:
            continue
        try:
            rows = [
                {key: row[key] for key in FIELDS if key in row}
                for row in nse.read_fo_rows(path)
                if (row.get("SYMBOL") or "").strip() == symbol
            ]
        except (OSError, KeyError, IndexError) as exc:
            skipped_unreadable.append(f"{bar['date']}: {exc}")
            continue
        if not rows:
            continue
        sessions.append(
            {
                "date": day,
                # The growing window, so the engine cannot look past its own day.
                "index": bars[: i + 1],
                "rows": rows,
                # The chain for the session this one could be entered in.
                "next_rows": None,
            }
        )

    for day in sorted(set(fo) - {datetime.strptime(b["date"], "%Y-%m-%d").date() for b in bars}):
        skipped_no_index.append(day.isoformat())

    # `next_rows` filled after the fact: only sessions whose successor is also in
    # the archive can be entered, and the pairing is positional.
    for current, following in zip(sessions, sessions[1:]):
        current["next_rows"] = following["rows"]
    if sessions:
        # The last session has no successor, so it can never be entered.
        sessions[-1]["next_rows"] = None

    return {
        "symbol": symbol,
        "bars": bars,
        "sessions": sessions,
        "lot_timeline": nse.lot_size_timeline(dest / "fo", (symbol,)),
        "skipped_no_index": skipped_no_index,
        "skipped_unreadable": skipped_unreadable,
    }


def load(path: pathlib.Path = CACHE) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not built; run: python scripts/build_backtest_cache.py --rebuild"
        )
    with path.open("rb") as handle:
        return pickle.load(handle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true", help="ignore any existing cache")
    parser.add_argument("--dest", default="data/nse", type=pathlib.Path)
    parser.add_argument("--cache", default=CACHE, type=pathlib.Path)
    args = parser.parse_args(argv)

    if args.cache.exists() and not args.rebuild:
        print(f"{args.cache} exists; pass --rebuild to regenerate")
        return 0

    data = build(args.dest)
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    with args.cache.open("wb") as handle:
        pickle.dump(data, handle, protocol=pickle.HIGHEST_PROTOCOL)

    print(f"index bars    {len(data['bars'])}")
    print(f"sessions      {len(data['sessions'])}")
    print(f"lot timeline  {data['lot_timeline']}")
    print(f"fo days with no index bar  {len(data['skipped_no_index'])}")
    print(f"unreadable    {len(data['skipped_unreadable'])}")
    print(f"wrote {args.cache}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
