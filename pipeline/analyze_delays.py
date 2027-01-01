#!/usr/bin/env python3
"""
Summarises the delays logged by tfi_logger.py.

Usage (from ~/tfi-project):
    python3 -m pip install pandas
    python3 analyze_delays.py
    python3 analyze_delays.py --gtfs GTFS_Realtime --min-trips 20 --extreme-min 60

It is safe to run while the logger is still running.

How "delay" is measured: each trip is logged every minute while it is in the feed.
For each trip on each day we keep its LAST logged delay and ignore rows with no delay
value. The database picks these rows itself, so millions of log rows are fine.
Delay is in minutes: positive = late, negative = early. "On time" = between
1 minute early and 5 minutes late (a common public-transport convention).

Data-quality rules (the live feed contains impossible values such as 6-hour delays):
  * Trips whose last delay is beyond +/- --extreme-min (default 60) are EXCLUDED from
    the statistics, but counted and reported for every route.
  * A route where more than --max-extreme-pct (default 10) percent of trips are extreme
    is marked "unreliable" and left out of the rankings.
  * The route table also keeps the UNFILTERED median and on-time share, so the effect of the cut-off is visible.
  * Buses, trams and other modes (from route_type in routes.txt) are reported separately.
"""
import argparse
import json
import os
import sqlite3
import sys

import pandas as pd

ON_TIME_EARLY_S = -60
ON_TIME_LATE_S = 300
MODES = {"0": "Tram (Luas)", "2": "Rail", "3": "Bus"}


def load_data(db_path):
    """Returns (last_delay_per_trip_df, total_rows, poll_stats)."""
    if not os.path.exists(db_path):
        sys.exit(f"Can't find {db_path}. Run this from the folder where the logger is running.")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    total = con.execute("SELECT COUNT(*) FROM trip_updates").fetchone()[0]
    last = pd.read_sql_query(
        """
        SELECT trip_id, start_date, route_id, start_time,
               COALESCE(arrival_delay, departure_delay) AS delay_s,
               MAX(captured_at) AS last_seen
        FROM trip_updates
        WHERE COALESCE(arrival_delay, departure_delay) IS NOT NULL AND trip_id IS NOT NULL
        GROUP BY trip_id, start_date
        """, con)
    poll_stats = None
    try:
        poll_stats = con.execute(
            "SELECT SUM(ok), SUM(1-ok), MIN(captured_at), MAX(captured_at) FROM poll_log").fetchone()
    except sqlite3.OperationalError:
        pass  # older databases have no poll_log table
    con.close()
    return last, total, poll_stats


def add_start_hour(last):
    last = last.copy()
    hours = pd.to_numeric(last["start_time"].astype(str).str.split(":").str[0], errors="coerce")
    last["start_hour"] = hours % 24  # GTFS times can pass 24:00
    return last


def add_route_info(last, gtfs_dir):
    path = os.path.join(gtfs_dir, "routes.txt")
    if not os.path.exists(path):
        print(f"(No routes.txt in {gtfs_dir}; showing raw route IDs, mode unknown.)")
        last["route"] = last["route_id"]
        last["mode"] = "Unknown"
        return last
    routes = pd.read_csv(path, dtype=str)
    name_col = "route_short_name" if "route_short_name" in routes.columns else "route_id"
    keep = ["route_id", name_col] + (["route_type"] if "route_type" in routes.columns else [])
    routes = routes[keep].drop_duplicates("route_id").rename(columns={name_col: "route"})
    merged = last.merge(routes, on="route_id", how="left")
    merged["route"] = merged["route"].fillna(merged["route_id"])
    if "route_type" in merged.columns:
        merged["mode"] = merged["route_type"].map(MODES).fillna("Other")
    else:
        merged["mode"] = "Unknown"
    return merged


def summarise(g):
    d = g["delay_s"]
    return pd.Series({
        "trips_used": len(g),
        "avg_delay_min": round(d.mean() / 60, 1),
        "median_delay_min": round(d.median() / 60, 1),
        "pct_on_time": round(100 * ((d >= ON_TIME_EARLY_S) & (d <= ON_TIME_LATE_S)).mean(), 1),
        "pct_late_5min_plus": round(100 * (d > ON_TIME_LATE_S).mean(), 1),
        "pct_early_1min_plus": round(100 * (d < ON_TIME_EARLY_S).mean(), 1),
    })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="tfi_trip_updates.db")
    ap.add_argument("--gtfs", default="GTFS_Realtime")
    ap.add_argument("--min-trips", type=int, default=20,
                    help="ignore routes/hours with fewer usable trips than this")
    ap.add_argument("--extreme-min", type=int, default=60,
                    help="exclude trips whose last delay is beyond +/- this many minutes")
    ap.add_argument("--max-extreme-pct", type=float, default=10.0,
                    help="routes with a larger share of extreme trips are marked unreliable")
    ap.add_argument("--out", default="output")
    args = ap.parse_args()

    last, total_rows, poll_stats = load_data(args.db)
    print(f"Database holds {total_rows:,} log rows.")
    if poll_stats and poll_stats[0] is not None:
        print(f"Poll log: {int(poll_stats[0]):,} successful polls, {int(poll_stats[1]):,} failed "
              f"(from {poll_stats[2]} to {poll_stats[3]}).")
    if last.empty:
        sys.exit("No usable delay values yet. Let the logger run longer.")
    last = add_route_info(add_start_hour(last), args.gtfs)
    print(f"{len(last):,} distinct trips with a delay value, across {last['start_date'].nunique()} service date(s).")

    limit_s = args.extreme_min * 60
    last["extreme"] = last["delay_s"].abs() > limit_s
    n_ext = int(last["extreme"].sum())
    print(f"Excluded {n_ext:,} trips ({100 * n_ext / len(last):.1f}%) with a delay beyond "
          f"+/-{args.extreme_min} min, as likely feed errors.\n")
    os.makedirs(args.out, exist_ok=True)

    # route-level quality table (all trips) -> decides which routes are reliable
    quality = (last.groupby(["mode", "route"])
               .agg(trips_total=("delay_s", "size"), trips_extreme=("extreme", "sum"),
                    median_all_min=("delay_s", lambda d: round(d.median() / 60, 1)),
                    pct_on_time_all=("delay_s", lambda d: round(100 * ((d >= ON_TIME_EARLY_S) & (d <= ON_TIME_LATE_S)).mean(), 1)))
               .reset_index())
    quality["pct_extreme"] = (100 * quality["trips_extreme"] / quality["trips_total"]).round(1)
    quality["reliable"] = quality["pct_extreme"] <= args.max_extreme_pct

    clean = last[~last["extreme"]]
    by_route = (clean.groupby(["mode", "route"]).apply(summarise, include_groups=False).reset_index())
    by_route["trips_used"] = by_route["trips_used"].astype(int)
    by_route = quality.merge(by_route, on=["mode", "route"], how="left")
    by_route["trips_used"] = by_route["trips_used"].astype("Int64")
    by_route.to_csv(os.path.join(args.out, "route_summary.csv"), index=False)

    good_routes = set(zip(by_route.loc[by_route["reliable"], "mode"], by_route.loc[by_route["reliable"], "route"]))
    good = clean[[(m, r) in good_routes for m, r in zip(clean["mode"], clean["route"])]]
    by_hour = (good.dropna(subset=["start_hour"]).groupby(["mode", "route", "start_hour"])
               .apply(summarise, include_groups=False).reset_index())
    by_hour["trips_used"] = by_hour["trips_used"].astype(int)
    by_hour["start_hour"] = by_hour["start_hour"].astype(int)
    by_hour = by_hour[by_hour["trips_used"] >= max(5, args.min_trips // 4)]
    by_hour.to_csv(os.path.join(args.out, "route_by_hour.csv"), index=False)

    unreliable = by_route[~by_route["reliable"]].sort_values("pct_extreme", ascending=False)
    unreliable.to_csv(os.path.join(args.out, "unreliable_routes.csv"), index=False)

    mode_rows = []
    for mode, grp in clean.groupby("mode"):
        s = summarise(grp)
        allg = last.loc[last["mode"] == mode, "delay_s"]
        mode_rows.append(dict(mode=mode, trips=int(s["trips_used"]), median=s["median_delay_min"],
                              ontime=s["pct_on_time"], late=s["pct_late_5min_plus"],
                              median_all=round(allg.median() / 60, 1),
                              ontime_all=round(100 * ((allg >= ON_TIME_EARLY_S) & (allg <= ON_TIME_LATE_S)).mean(), 1)))
        print(f"=== {mode}: {int(s['trips_used']):,} usable trips ===")
        print(f"median delay {s['median_delay_min']} min | on time {s['pct_on_time']}% | "
              f"late 5+ min {s['pct_late_5min_plus']}% | early 1+ min {s['pct_early_1min_plus']}%")
        rel = by_route[(by_route["mode"] == mode) & by_route["reliable"] & (by_route["trips_used"] >= args.min_trips)]
        cols = ["route", "trips_used", "median_delay_min", "pct_on_time", "pct_late_5min_plus"]
        if rel.empty:
            print(f"No reliable route has {args.min_trips}+ usable trips yet.\n")
            continue
        rel = rel.sort_values("median_delay_min", ascending=False)
        print("Most delayed (by median):");  print(rel[cols].head(5).to_string(index=False))
        print("Most punctual (by median):"); print(rel[cols].tail(5).iloc[::-1].to_string(index=False))
        print()

    pd.DataFrame(mode_rows).to_csv(os.path.join(args.out, "mode_summary.csv"), index=False)
    fmt_d = lambda d: f"{str(d)[:4]}-{str(d)[4:6]}-{str(d)[6:]}"
    with open(os.path.join(args.out, "meta.json"), "w") as f:
        json.dump(dict(trips=int(len(last)), dates=int(last["start_date"].nunique()),
                       **{"from": fmt_d(last["start_date"].min()), "to": fmt_d(last["start_date"].max())},
                       rows=int(total_rows), excluded=n_ext, excl_pct=round(100 * n_ext / len(last), 1),
                       unrel=int(len(unreliable)),
                       updated=pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC")), f)

    print(f"{len(unreliable)} route(s) marked unreliable (more than {args.max_extreme_pct:g}% extreme trips).")
    if not unreliable.empty:
        print(unreliable[["mode", "route", "trips_total", "pct_extreme"]].head(10).to_string(index=False))
    print(f"\nSaved to ./{args.out}/: route_summary.csv, route_by_hour.csv, unreliable_routes.csv")


if __name__ == "__main__":
    main()
