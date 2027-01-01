# Methodology

## Data sources

- **GTFS-Realtime TripUpdates** from the National Transport Authority (NTA): live predictions for Dublin Bus, Bus Eireann and Go-Ahead Ireland, and, as it turned out, also rail and Luas trips. Polled every 60 seconds.
- **Static GTFS** (`routes.txt`): route names and `route_type`, used to split results into bus, rail, tram and other.

Both are licensed CC BY 4.0 by the NTA.

## Collection

Each poll stores one row per trip: trip and route IDs, scheduled start, the next stop, and the feed's arrival and departure delay in seconds (positive = late). To keep the database small, a trip is saved again only when its next stop or delay changes, and live trips are also saved at least every 2 minutes. Trips listed in the feed hours before departure have no delay yet and are saved once. Every poll attempt, successful or not, is recorded in `poll_log`.

## Metrics

- **Delay per trip:** the last delay the feed reported for that trip on that service date.
- **On time:** between 1 minute early and 5 minutes late.
- **Exclusion:** trips whose delay is beyond +/-60 minutes are excluded as likely feed errors. The count is shown per route and overall.
- **Unreliable routes:** routes with more than 10% excluded trips are left out of rankings and listed separately.
- **Ranking:** by median delay, which is less distorted by glitches than the mean.

Each route row on the dashboard also shows the median without the filter and the share of trips beyond the limit, so readers can see how much the cutoff changes a route's result (suggested by a reader on LinkedIn).

The 60-minute cutoff is a judgment call. It also removes the rare genuine long delays, so results are slightly flattering.

## Validation attempt

`pipeline/check_delays.py` recomputes delay without the feed's delay field: when a trip's next stop changes between two polls, the vehicle left the previous stop at about the midpoint, and that time is compared with the scheduled time in `stop_times.txt`.

| Mode | Own median delay | Feed median delay |
|---|---|---|
| Luas | about 1.3-1.9 min | about 0.9-1.5 min |
| Bus | about 56 min | about 2.5 min |
| Rail | about 57 min | about 1.0 min |

Luas agrees mid-journey. For buses and rail my figures are implausible (a median bus nearly an hour late with about 2% on time), and for Luas the first stop change of a journey also produced impossible values (about 54 minutes early). So the method has a flaw I could not identify, and neither side is verified for buses and rail. Hypotheses I did not test: the feed's "next stop" does not switch when the vehicle leaves the stop, or the live feed and the downloaded timetable use different versions.

## Known data issues

- Delays of several hours that grow as fast as the clock (the Tralee example in the README).
- Some routes show a median of exactly zero with very high on-time rates. I suspect "no live tracking, assume on time" but have not verified it.
- A few routes show consistently large offsets under 60 minutes, which the cutoff cannot catch.
- One evening (17 December) the API timed out for hours. The gap is visible in `poll_log`.

## Limitations

About five days of weekday data, partly in the Christmas run-up. No weekends, weather or school-holiday comparison yet. Only the first few weeks of results should be treated as indicative.

## Data dictionary

`trip_updates`: `captured_at` (UTC, when polled), `feed_timestamp`, `trip_id`, `route_id`, `start_date`, `start_time`, `direction_id`, `schedule_relationship`, `stop_id` and `stop_sequence` (the next stop), `arrival_delay` and `departure_delay` (seconds), `stops_remaining` (number of stop updates in the feed).

`poll_log`: `captured_at`, `ok`, `http_status`, `seconds`, `bytes`, `n_trips` (trips in the feed), `error`, `n_saved` (rows saved after skipping unchanged ones).

Analysis outputs (CSV): `route_summary` (per route and mode: trips, median, on-time share, extreme share, reliability flag), `route_by_hour`, `unreliable_routes`, `mode_summary`, plus `meta.json` for the dashboard header.
