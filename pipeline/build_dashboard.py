#!/usr/bin/env python3
"""Builds the single-page dashboard (site/index.html) from the CSVs written by analyze_delays.py."""
import argparse, json, os
import pandas as pd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default="output")
    ap.add_argument("--site", default="site")
    a = ap.parse_args()
    rd = lambda n: pd.read_csv(os.path.join(a.out_dir, n), dtype={"route": str})
    s, h, u, m = rd("route_summary.csv"), rd("route_by_hour.csv"), rd("unreliable_routes.csv"), rd("mode_summary.csv")
    meta = json.load(open(os.path.join(a.out_dir, "meta.json")))
    nn = lambda v: None if pd.isna(v) else float(v)
    rows = [dict(mode=r.mode, route=r.route, total=int(r.trips_total), ext=round(float(r.pct_extreme), 1),
                 rel=bool(r.reliable), used=None if pd.isna(r.trips_used) else int(r.trips_used),
                 median=nn(r.median_delay_min), ontime=nn(r.pct_on_time), late5=nn(r.pct_late_5min_plus),
                 medAll=nn(getattr(r, "median_all_min", float("nan"))), onAll=nn(getattr(r, "pct_on_time_all", float("nan"))))
            for r in s.itertuples()]
    rows = [x for x in rows if x["used"] is None or x["median"] is not None]
    hh = {}
    for r in h.itertuples():
        hh.setdefault(f"{r.mode}|{r.route}", []).append(
            [int(r.start_hour), int(r.trips_used), float(r.median_delay_min), float(r.pct_on_time)])
    uu = sorted([dict(route=r.route, ext=round(float(r.pct_extreme), 1), total=int(r.trips_total))
                 for r in u.itertuples() if r.trips_total >= 20], key=lambda x: -x["ext"])
    order = {k: i for i, k in enumerate(["Bus", "Rail", "Tram (Luas)", "Other"])}
    modes = {r.mode: dict(trips=int(r.trips), median=float(r.median), ontime=float(r.ontime), late=float(r.late),
                            medAll=nn(getattr(r, "median_all", float("nan"))), onAll=nn(getattr(r, "ontime_all", float("nan"))))
             for r in sorted(m.itertuples(), key=lambda r: order.get(r.mode, 9))}
    data = dict(meta=meta, modes=modes, s=rows, h=hh, u=uu)
    tpl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard_template.html")).read()
    os.makedirs(a.site, exist_ok=True)
    open(os.path.join(a.site, "index.html"), "w").write(tpl.replace("/*DATA*/", json.dumps(data, separators=(",", ":"))))
    print(f"Wrote {a.site}/index.html ({len(rows)} routes)")


if __name__ == "__main__":
    main()
