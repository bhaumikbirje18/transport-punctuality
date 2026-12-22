#!/usr/bin/env python3
"""
Recomputes delays yourself and compares them with the delays the live feed reports.

Why: the feed's own delay field sometimes contains impossible values (e.g. 6-hour delays).
This script does not trust it. Instead it watches when each trip's "next stop" moves on:
    if the next stop changes from stop k to a later stop between two polls, the vehicle left
    stop k at roughly the midpoint of those two polls. Comparing that moment with the timetable
    (stop_times.txt) gives an independent delay figure ("own delay").

Usage (from ~/tfi-project):
    python3 check_delays.py
    python3 check_delays.py --routes X25 55 31 40 B1 99
Safe to run while the logger is running. May take a few minutes on millions of rows.

Accuracy: the passing time is only known to about +/- half the polling interval (about 30 s),
and the feed may switch to the next stop a little before or after the vehicle really leaves.
Treat differences of a minute or two as noise; look for differences of 5+ minutes.
Positive delay = late. "Error" = feed delay minus own delay (positive = feed says later than we measure).
"""
import argparse
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

MODES = {"0": "Tram (Luas)", "2": "Rail", "3": "Bus"}
ON_TIME_EARLY_S, ON_TIME_LATE_S = -60, 300


def load_events(db_path):
    """Every moment a trip's next stop moved on, with the feed's delay just before it."""
    if not os.path.exists(db_path):
        sys.exit(f"Can't find {db_path}. Run this from the folder where the logger is running.")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    ev = pd.read_sql_query("""
        WITH o AS (
          SELECT trip_id, start_date, route_id, captured_at, stop_sequence,
                 COALESCE(arrival_delay, departure_delay) AS feed_delay_s,
                 LEAD(stop_sequence) OVER w AS next_seq,
                 LEAD(captured_at)   OVER w AS next_at
          FROM trip_updates
          WHERE stop_sequence IS NOT NULL AND trip_id IS NOT NULL
          WINDOW w AS (PARTITION BY trip_id, start_date ORDER BY captured_at)
        )
        SELECT trip_id, start_date, route_id, captured_at, next_at, stop_sequence, feed_delay_s
        FROM o WHERE next_seq > stop_sequence
        """, con)
    con.close()
    return ev


def hms_to_s(series):
    p = series.astype(str).str.strip().str.split(":", expand=True)
    if p.shape[1] < 3:
        return pd.Series(float("nan"), index=series.index)
    return (pd.to_numeric(p[0], errors="coerce") * 3600
            + pd.to_numeric(p[1], errors="coerce") * 60
            + pd.to_numeric(p[2], errors="coerce"))


def load_schedule(gtfs_dir, trip_ids):
    path = os.path.join(gtfs_dir, "stop_times.txt")
    if not os.path.exists(path):
        sys.exit(f"Can't find {path}")
    parts = []
    for chunk in pd.read_csv(path, usecols=["trip_id", "stop_sequence", "arrival_time", "departure_time"],
                             dtype=str, chunksize=1_000_000):
        parts.append(chunk[chunk["trip_id"].isin(trip_ids)])
    sched = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["trip_id", "stop_sequence", "arrival_time", "departure_time"])
    sched["stop_sequence"] = pd.to_numeric(sched["stop_sequence"], errors="coerce")
    sched["sched_s"] = hms_to_s(sched["departure_time"]).fillna(hms_to_s(sched["arrival_time"]))
    return sched[["trip_id", "stop_sequence", "sched_s"]].drop_duplicates(["trip_id", "stop_sequence"])


def add_route_info(df, gtfs_dir):
    path = os.path.join(gtfs_dir, "routes.txt")
    routes = pd.read_csv(path, dtype=str)
    name_col = "route_short_name" if "route_short_name" in routes.columns else "route_id"
    keep = ["route_id", name_col] + (["route_type"] if "route_type" in routes.columns else [])
    routes = routes[keep].drop_duplicates("route_id").rename(columns={name_col: "route"})
    out = df.merge(routes, on="route_id", how="left")
    out["route"] = out["route"].fillna(out["route_id"])
    out["mode"] = out["route_type"].map(MODES).fillna("Other") if "route_type" in out.columns else "Unknown"
    return out


def stats(g):
    err = g["error_s"].dropna()
    return pd.Series({
        "trips": g[["trip_id", "start_date"]].drop_duplicates().shape[0],
        "events": len(g),
        "median_own_min": round(g["own_delay_s"].median() / 60, 1),
        "median_feed_min": round(g["feed_delay_s"].median() / 60, 1),
        "median_error_min": round(err.median() / 60, 1) if len(err) else float("nan"),
        "pct_error_over_2min": round(100 * (err.abs() > 120).mean(), 1) if len(err) else float("nan"),
        "pct_error_over_10min": round(100 * (err.abs() > 600).mean(), 1) if len(err) else float("nan"),
    })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="tfi_trip_updates.db")
    ap.add_argument("--gtfs", default="GTFS_Realtime")
    ap.add_argument("--max-gap", type=int, default=180,
                    help="ignore stop changes where the two polls were more than this many seconds apart")
    ap.add_argument("--min-events", type=int, default=100)
    ap.add_argument("--routes", nargs="*", help="also show these route names, e.g. X25 55")
    ap.add_argument("--out", default="output")
    args = ap.parse_args()

    print("Reading stop changes from the database (this can take a few minutes)...")
    ev = load_events(args.db)
    print(f"Found {len(ev):,} stop changes.")
    if ev.empty:
        sys.exit("No stop changes found yet.")

    t0 = pd.to_datetime(ev["captured_at"], utc=True)
    t1 = pd.to_datetime(ev["next_at"], utc=True)
    gap = (t1 - t0).dt.total_seconds()
    ev = ev[gap <= args.max_gap].copy()
    t0, gap = t0[ev.index], gap[ev.index]
    print(f"Kept {len(ev):,} with polls at most {args.max_gap}s apart.")
    pass_utc = t0 + pd.to_timedelta(gap / 2, unit="s")
    ev["pass_local"] = pass_utc.dt.tz_convert("Europe/Dublin").dt.tz_localize(None)

    print("Reading the timetable...")
    sched = load_schedule(args.gtfs, set(ev["trip_id"]))
    ev = ev.merge(sched, on=["trip_id", "stop_sequence"], how="left")
    missing = ev["sched_s"].isna().sum()
    ev = ev.dropna(subset=["sched_s"])
    print(f"{missing:,} stop changes had no matching timetable row and were skipped; {len(ev):,} remain.")

    service_day = pd.to_datetime(ev["start_date"], format="%Y%m%d", errors="coerce")
    sched_dt = service_day + pd.to_timedelta(ev["sched_s"], unit="s")
    ev["own_delay_s"] = (ev["pass_local"] - sched_dt).dt.total_seconds()
    ev["error_s"] = ev["feed_delay_s"] - ev["own_delay_s"]
    ev = add_route_info(ev, args.gtfs)

    os.makedirs(args.out, exist_ok=True)

    ev = ev.sort_values("pass_local")
    ev.to_csv(os.path.join(args.out, "own_vs_feed_events.csv"), index=False)

    # how do the two delay figures behave at the start, middle and end of a journey?
    ev["idx"] = ev.groupby(["trip_id", "start_date"]).cumcount()
    ev["n_events"] = ev.groupby(["trip_id", "start_date"])["idx"].transform("max") + 1
    along = ev[ev["n_events"] >= 6].copy()
    along["where_in_trip"] = np.select(
        [along["idx"] == 0, along["idx"] == along["n_events"] - 1, along["idx"] == along["n_events"] // 2],
        ["1_first_stop_change", "3_last_stop_change", "2_middle"], default="")
    along = along[along["where_in_trip"] != ""]
    tab = (along.groupby(["mode", "where_in_trip"])
           .agg(events=("own_delay_s", "size"),
                own_median_min=("own_delay_s", lambda x: round(x.median() / 60, 1)),
                feed_median_min=("feed_delay_s", lambda x: round(x.median() / 60, 1)),
                own_p25_min=("own_delay_s", lambda x: round(x.quantile(.25) / 60, 1)),
                own_p75_min=("own_delay_s", lambda x: round(x.quantile(.75) / 60, 1)))
           .reset_index())
    print("\n=== Delay along the journey (trips with 6+ stop changes) ===")
    print(tab.to_string(index=False))

    # one result per trip: its last stop change
    trips = ev.groupby(["trip_id", "start_date"], as_index=False).last()
    trips.to_csv(os.path.join(args.out, "own_vs_feed_trips.csv"), index=False)

    print("\n=== By mode: own delay vs feed delay (last stop change of each trip) ===")
    rows = []
    for mode, g in trips.groupby("mode"):
        own, feed = g["own_delay_s"], g["feed_delay_s"].dropna()
        rows.append({
            "mode": mode, "trips": len(g),
            "own_median_min": round(own.median() / 60, 1),
            "feed_median_min": round(feed.median() / 60, 1) if len(feed) else None,
            "own_on_time_%": round(100 * ((own >= ON_TIME_EARLY_S) & (own <= ON_TIME_LATE_S)).mean(), 1),
            "feed_on_time_%": round(100 * ((feed >= ON_TIME_EARLY_S) & (feed <= ON_TIME_LATE_S)).mean(), 1) if len(feed) else None,
            "median_abs_error_min": round(g["error_s"].abs().median() / 60, 1),
        })
    print(pd.DataFrame(rows).to_string(index=False))

    per_route = ev.groupby(["mode", "route"]).apply(stats, include_groups=False).reset_index()
    per_route[["trips", "events"]] = per_route[["trips", "events"]].astype(int)
    per_route.to_csv(os.path.join(args.out, "own_vs_feed_routes.csv"), index=False)

    big = per_route[per_route["events"] >= args.min_events].copy()
    big["abs_err"] = big["median_error_min"].abs()
    print(f"\n=== Routes where the feed and your own measurement disagree most "
          f"(at least {args.min_events} events) ===")
    print(big.sort_values("abs_err", ascending=False).drop(columns="abs_err").head(12).to_string(index=False))

    if args.routes:
        sel = per_route[per_route["route"].isin(args.routes)]
        print("\n=== Routes you asked for ===")
        print(sel.to_string(index=False) if not sel.empty else "None of those routes have data.")

    print(f"\nSaved to ./{args.out}/: own_vs_feed_routes.csv, own_vs_feed_trips.csv, own_vs_feed_events.csv")


if __name__ == "__main__":
    main()
