#!/usr/bin/env python3
"""
Logs NTA GTFS-Realtime TripUpdates into a local SQLite database.

Setup:
    export NTA_API_KEY="your-primary-key"      # never paste the key into code or share it
    python3 tfi_logger.py --once               # test: fetch one snapshot and print a summary
    python3 tfi_logger.py                      # run forever (default: every 60 seconds)
    caffeinate -i python3 tfi_logger.py        # macOS: stop the Mac sleeping while it runs

No extra packages needed (standard library only).
Check the NTA "fair usage" page before lowering --interval.

To keep the database small, a trip is only saved again when its next stop or delay has
changed since the last saved row. Trips with a live delay are also saved at least every
--heartbeat seconds (default 120), so the check_delays.py stop-change timing still works.
Trips with no live data yet (not departed) are saved once, then skipped until they change.
Use --no-dedupe to save every trip on every poll, as earlier versions did.

Two tables are written:
    trip_updates  trips per successful poll (unchanged ones skipped, see above)
    poll_log      one row per poll attempt (success or failure), so outages and gaps
                  can be measured later instead of guessed
"""
import argparse
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

URL = "https://api.nationaltransport.ie/gtfsr/v2/TripUpdates?format=json"
DB_DEFAULT = "tfi_trip_updates.db"
MAX_BACKOFF = 300  # never wait longer than 5 minutes between attempts


def pick(d, *names):
    """Return the first present key (handles snake_case or camelCase JSON)."""
    for n in names:
        if isinstance(d, dict) and n in d and d[n] is not None:
            return d[n]
    return None


def fetch(api_key, url, timeout):
    """Returns (parsed_json, bytes_downloaded). Accepts gzip to shrink the download."""
    req = urllib.request.Request(url, headers={
        "x-api-key": api_key,
        "Ocp-Apim-Subscription-Key": api_key,
        "Cache-Control": "no-cache",
        "Accept-Encoding": "gzip",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        nbytes = len(raw)
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8")), nbytes


def parse(feed, captured_at):
    """One row per trip: the next upcoming stop's delay (seconds, + = late)."""
    header = pick(feed, "header") or {}
    feed_ts = pick(header, "timestamp")
    rows = []
    for ent in pick(feed, "entity") or []:
        tu = pick(ent, "trip_update", "tripUpdate")
        if not tu:
            continue
        trip = pick(tu, "trip") or {}
        stus = pick(tu, "stop_time_update", "stopTimeUpdate") or []
        first = stus[0] if stus else {}
        arr = pick(first, "arrival") or {}
        dep = pick(first, "departure") or {}
        rows.append((
            captured_at,
            int(feed_ts) if feed_ts is not None else None,
            pick(trip, "trip_id", "tripId"),
            pick(trip, "route_id", "routeId"),
            pick(trip, "start_date", "startDate"),
            pick(trip, "start_time", "startTime"),
            pick(trip, "direction_id", "directionId"),
            str(pick(trip, "schedule_relationship", "scheduleRelationship")),
            pick(first, "stop_id", "stopId"),
            pick(first, "stop_sequence", "stopSequence"),
            pick(arr, "delay"),
            pick(dep, "delay"),
            len(stus),
        ))
    return rows


def init_db(path):
    con = sqlite3.connect(path)
    con.execute("""
        CREATE TABLE IF NOT EXISTS trip_updates (
            captured_at TEXT, feed_timestamp INTEGER,
            trip_id TEXT, route_id TEXT, start_date TEXT, start_time TEXT,
            direction_id INTEGER, schedule_relationship TEXT,
            stop_id TEXT, stop_sequence INTEGER,
            arrival_delay INTEGER, departure_delay INTEGER, stops_remaining INTEGER
        )""")
    con.execute("""
        CREATE TABLE IF NOT EXISTS poll_log (
            captured_at TEXT, ok INTEGER, http_status INTEGER,
            seconds REAL, bytes INTEGER, n_trips INTEGER, error TEXT, n_saved INTEGER
        )""")
    cols = [r[1] for r in con.execute("PRAGMA table_info(poll_log)")]
    if "n_saved" not in cols:  # databases made by older versions
        con.execute("ALTER TABLE poll_log ADD COLUMN n_saved INTEGER")
    con.commit()
    return con


def save(con, rows):
    con.executemany("INSERT INTO trip_updates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()


def log_poll(con, when, ok, status, seconds, nbytes, n_trips, error, n_saved=None):
    if con is None:
        return
    con.execute("INSERT INTO poll_log (captured_at, ok, http_status, seconds, bytes, n_trips, error, n_saved) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (when, int(ok), status, round(seconds, 2), nbytes, n_trips, error, n_saved))
    con.commit()


def dedupe(rows, state, now_epoch, heartbeat):
    """Keep only rows that are new or changed. state maps (trip_id, start_date) ->
    (signature, epoch it was last saved). Returns (rows_to_save, new_state); trips that
    left the feed are forgotten."""
    keep, new_state = [], {}
    for r in rows:
        key, sig = (r[2], r[4]), (r[8], r[9], r[10], r[11])
        tracked = r[10] is not None or r[11] is not None
        prev = state.get(key)
        if prev is None or prev[0] != sig or (tracked and now_epoch - prev[1] >= heartbeat * 0.9):
            keep.append(r)
            new_state[key] = (sig, now_epoch)
        else:
            new_state[key] = prev
    return keep, new_state


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="fetch once, print summary, save nothing")
    ap.add_argument("--interval", type=int, default=60, help="seconds between polls (default 60)")
    ap.add_argument("--timeout", type=int, default=60, help="seconds to wait for the API (default 60)")
    ap.add_argument("--url", default=URL, help=argparse.SUPPRESS)  # for testing
    ap.add_argument("--heartbeat", type=int, default=120,
                    help="save a tracked trip at least this often even if unchanged (default 120s)")
    ap.add_argument("--no-dedupe", action="store_true", help="save every trip on every poll")
    ap.add_argument("--db", default=DB_DEFAULT)
    args = ap.parse_args()

    key = os.environ.get("NTA_API_KEY")
    if not key:
        sys.exit("Set NTA_API_KEY first:  export NTA_API_KEY='your-key'")

    con = None if args.once else init_db(args.db)
    failures = 0
    state = {}

    while True:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        t0 = time.time()
        wait = args.interval
        try:
            feed, nbytes = fetch(key, args.url, args.timeout)
            rows = parse(feed, now)
            secs = time.time() - t0
            failures = 0
            if args.once:
                delayed = [r for r in rows if (r[10] or 0) > 0]
                print(f"OK: {len(rows)} trips in feed, {len(delayed)} currently running late "
                      f"({nbytes / 1e6:.1f} MB downloaded in {secs:.1f}s).")
                for r in rows[:5]:
                    print("  route", r[3], "trip", r[2], "stop", r[8], "arrival delay (s):", r[10])
                return
            if args.no_dedupe:
                to_save = rows
            else:
                to_save, state = dedupe(rows, state, time.time(), args.heartbeat)
            save(con, to_save)
            log_poll(con, now, True, 200, secs, nbytes, len(rows), None, len(to_save))
            print(f"{now}  saved {len(to_save)} of {len(rows)} trips ({nbytes / 1e6:.1f} MB, {secs:.1f}s)")
        except urllib.error.HTTPError as e:
            secs = time.time() - t0
            failures += 1
            log_poll(con, now, False, e.code, secs, None, None, f"HTTP {e.code}")
            if e.code in (401, 403):
                sys.exit(f"HTTP {e.code}: key rejected. Check the key, and wait ~15 min after subscribing.")
            print(f"{now}  HTTP error {e.code} after {secs:.1f}s")
            if args.once:
                sys.exit(1)
        except Exception as e:  # timeouts, network drops, bad JSON...
            secs = time.time() - t0
            failures += 1
            log_poll(con, now, False, None, secs, None, None, str(e)[:200])
            print(f"{now}  error after {secs:.1f}s: {e}")
            if args.once:
                sys.exit(1)

        if failures:
            # wait a little longer after each failure (60s, 120s, 240s, then 300s max)
            wait = min(args.interval * (2 ** (failures - 1)), MAX_BACKOFF)
            if failures > 1:
                print(f"           {failures} failures in a row, waiting {wait}s")
        time.sleep(wait)


if __name__ == "__main__":
    main()
