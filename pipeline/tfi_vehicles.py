#!/usr/bin/env python3
"""
Logs vehicle GPS positions from the NTA GTFS-Realtime Vehicles feed for a chosen set of routes.
Purpose: an independent measurement of where buses really are, to check the feed's delay figures.

    export NTA_API_KEY="your-key"
    python3 tfi_vehicles.py --once --routes-file GTFS_Realtime/routes.txt     # test
    python3 tfi_vehicles.py --routes-file GTFS_Realtime/routes.txt            # run forever
    python3 tfi_vehicles.py --route-names 46A 39A X25 ...                      # choose routes

Writes its own database (vehicle_positions.db), so it cannot disturb the delay logger.
Only vehicles assigned to a trip on a chosen route are kept. A position is saved once, when the
vehicle reports a new timestamp, and reports older than --max-age seconds (against the feed's
own timestamp) are skipped as stale. Standard library only.
"""
import argparse, csv, gzip, json, os, sqlite3, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone

URL = "https://api.nationaltransport.ie/gtfsr/v2/Vehicles?format=json"
DEFAULT_ROUTES = ["X25", "55", "31", "40", "B1", "99", "46A", "39A", "15", "145", "16"]
MAX_BACKOFF = 300


def pick(d, *names):
    for n in names:
        if isinstance(d, dict) and n in d and d[n] is not None:
            return d[n]
    return None


def num(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def fetch(key, url, timeout):
    req = urllib.request.Request(url, headers={"x-api-key": key, "Ocp-Apim-Subscription-Key": key,
                                               "Cache-Control": "no-cache", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(); n = len(raw)
        if r.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8")), n


def load_route_ids(path, names):
    ids = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r.get("route_short_name") in names:
                ids[r["route_id"]] = r["route_short_name"]
    return ids


def parse(feed, captured_at, route_ids, max_age):
    feed_ts = num(pick(pick(feed, "header") or {}, "timestamp"))
    rows, stats = [], dict(total=0, on_routes=0, stale=0)
    for ent in pick(feed, "entity") or []:
        v = pick(ent, "vehicle")
        if not v:
            continue
        stats["total"] += 1
        trip = pick(v, "trip") or {}
        rid = pick(trip, "route_id", "routeId")
        pos = pick(v, "position") or {}
        lat, lon = pick(pos, "latitude"), pick(pos, "longitude")
        if rid not in route_ids or lat is None or lon is None:
            continue
        stats["on_routes"] += 1
        ts = num(pick(v, "timestamp"))
        if feed_ts and ts and feed_ts - ts > max_age:
            stats["stale"] += 1
            continue
        rows.append((captured_at, pick(pick(v, "vehicle") or {}, "id"), pick(trip, "trip_id", "tripId"), rid,
                     pick(trip, "start_date", "startDate"), pick(trip, "start_time", "startTime"),
                     pick(trip, "direction_id", "directionId"), lat, lon, pick(pos, "bearing"), ts, feed_ts,
                     pick(v, "current_stop_sequence", "currentStopSequence"), pick(v, "stop_id", "stopId"),
                     str(pick(v, "current_status", "currentStatus"))))
    return rows, stats


def dedupe(rows, state):
    """Keep a position only when the vehicle reported a new timestamp."""
    keep, new_state = [], {}
    for r in rows:
        key = (r[1], r[2])
        new_state[key] = r[10]
        if state.get(key) != r[10]:
            keep.append(r)
    return keep, new_state


def init_db(path):
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE IF NOT EXISTS vehicle_positions (
        captured_at TEXT, vehicle_id TEXT, trip_id TEXT, route_id TEXT, start_date TEXT, start_time TEXT,
        direction_id INTEGER, lat REAL, lon REAL, bearing REAL, position_ts INTEGER, feed_ts INTEGER,
        current_stop_sequence INTEGER, stop_id TEXT, current_status TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS poll_log (
        captured_at TEXT, ok INTEGER, http_status INTEGER, seconds REAL, bytes INTEGER,
        n_vehicles INTEGER, n_on_routes INTEGER, n_saved INTEGER, error TEXT)""")
    con.commit()
    return con


def log_poll(con, when, ok, status, secs, nbytes, nv, nr, ns, err):
    if con is not None:
        con.execute("INSERT INTO poll_log VALUES (?,?,?,?,?,?,?,?,?)",
                    (when, int(ok), status, round(secs, 2), nbytes, nv, nr, ns, err))
        con.commit()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--db", default="vehicle_positions.db")
    ap.add_argument("--routes-file", default="GTFS_Realtime/routes.txt")
    ap.add_argument("--route-names", nargs="+", default=DEFAULT_ROUTES)
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--max-age", type=int, default=180, help="skip GPS reports older than this (seconds)")
    ap.add_argument("--url", default=URL, help=argparse.SUPPRESS)
    a = ap.parse_args()
    key = os.environ.get("NTA_API_KEY")
    if not key:
        sys.exit("Set NTA_API_KEY first")
    if not os.path.exists(a.routes_file):
        sys.exit(f"Can't find {a.routes_file}")
    route_ids = load_route_ids(a.routes_file, set(a.route_names))
    missing = sorted(set(a.route_names) - set(route_ids.values()))
    print(f"Tracking {len(route_ids)} route IDs for: {', '.join(sorted(set(route_ids.values())))}")
    if missing:
        print(f"Warning: no route found for: {', '.join(missing)}")
    if not route_ids:
        sys.exit("No routes matched, nothing to track.")
    con = None if a.once else init_db(a.db)
    state, failures = {}, 0
    while True:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds"); t0 = time.time()
        try:
            feed, nbytes = fetch(key, a.url, a.timeout)
            rows, st = parse(feed, now, route_ids, a.max_age)
            secs, failures = time.time() - t0, 0
            if a.once:
                print(f"OK: {st['total']} vehicles in feed, {st['on_routes']} on tracked routes "
                      f"({st['stale']} stale), {len(rows)} usable.")
                for r in rows[:5]:
                    print("  route", r[3], "vehicle", r[1], "trip", r[2], "lat/lon", r[7], r[8], "age(s)", (r[11] or 0) - (r[10] or 0))
                return
            keep, state = dedupe(rows, state)
            con.executemany("INSERT INTO vehicle_positions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", keep)
            con.commit()
            log_poll(con, now, True, 200, secs, nbytes, st["total"], st["on_routes"], len(keep), None)
            print(f"{now}  saved {len(keep)} positions ({st['on_routes']} vehicles on tracked routes, {st['stale']} stale)")
        except urllib.error.HTTPError as e:
            failures += 1; log_poll(con, now, False, e.code, time.time() - t0, None, None, None, None, f"HTTP {e.code}")
            if e.code in (401, 403):
                sys.exit(f"HTTP {e.code}: key rejected")
            print(f"{now}  HTTP error {e.code}")
            if a.once: sys.exit(1)
        except Exception as e:
            failures += 1; log_poll(con, now, False, None, time.time() - t0, None, None, None, None, str(e)[:200])
            print(f"{now}  error: {e}")
            if a.once: sys.exit(1)
        time.sleep(min(a.interval * 2 ** (failures - 1), MAX_BACKOFF) if failures else a.interval)


if __name__ == "__main__":
    main()
