# Irish Public Transport Punctuality

**Live dashboard: https://bhaumikbirje18.github.io/transport-punctuality/**

How punctual are Irish buses, rail and Luas? This project records the National Transport Authority's live GTFS-Realtime feed every minute, measures delays by route and hour, and publishes an interactive dashboard that rebuilds itself every morning on a small rented server.

<!-- Add a screenshot as docs/dashboard.png, then delete this line and the arrows around the next one -->
<!-- ![Dashboard screenshot](docs/dashboard.png) -->

## What the dashboard shows

- On-time percentage and median delay for buses, rail and Luas
- A searchable, sortable table of routes, with a delay-by-hour chart for each
- A data-quality panel listing routes whose live data looks unreliable

## First findings (about five days, 15-20 December 2026)

| Mode | Usable trips | Median delay | On time |
|---|---|---|---|
| Bus | 61,855 | +3.9 min | 46.7% |
| Rail | 3,492 | +2.0 min | 65.1% |
| Luas | 4,801 | +1.9 min | 33.2% |
| Other | 547 | +6.2 min | 26.1% |

"On time" means from 1 minute early to 5 minutes late. Luas runs every few minutes, so schedule adherence says little about passenger waiting there.

**Read these numbers with care.** They use the delay value the feed itself reports. For buses and rail I could not verify that value independently (see below), the sample is under a week of weekdays in the run-up to Christmas, and the live site updates daily while this table is a fixed snapshot.

## How it works

```mermaid
flowchart LR
  A[NTA GTFS-Realtime<br/>TripUpdates feed] -->|every 60 s| B[Logger<br/>Docker on a VPS]
  B --> C[(SQLite<br/>trip_updates, poll_log)]
  C --> D[Daily analysis<br/>pandas container]
  H[Static GTFS<br/>routes.txt] --> D
  D --> E[CSV summaries]
  E --> F[Dashboard builder]
  F --> G[GitHub Pages<br/>index.html]
```

- **Logger** (`pipeline/tfi_logger.py`): standard-library Python. Polls the feed, stores only trips whose next stop or delay changed (plus a 2-minute heartbeat for live trips), and records every poll attempt, including failures, in a `poll_log` table so outages can be measured instead of guessed.
- **Analysis** (`pipeline/analyze_delays.py`): picks each trip's last reported delay in SQL, excludes impossible values, flags unreliable routes, and reports each mode separately.
- **Dashboard** (`pipeline/build_dashboard.py` and `dashboard_template.html`): a single static page with no framework.
- **Automation**: Docker Compose runs the logger around the clock. A daily cron job runs the analysis in a second container, rebuilds the page and pushes it to this repository, and GitHub Pages serves it.

## Data quality: the interesting part

The live feed cannot be taken at face value. What I found, and what I did about it:

- **Impossible delays.** Some trips report delays of 5-7 hours. One example: a Tralee service scheduled for 15:30 appeared in the feed with a blank delay for hours, then reported 3 h 38 min late and climbing faster than the clock. I exclude trips beyond +/-60 minutes (about 1.9%, reported on the page) and mark any route with more than 10% such trips as unreliable.
- **Trying to verify the feed.** I recomputed delays independently from when each trip's next stop changed (`pipeline/check_delays.py`). For Luas the two methods agreed within about a minute mid-journey. For buses and rail my own figures came out about an hour off, and my method also failed at the start of Luas journeys, so I cannot say which side is wrong. I have not resolved this, and the dashboard says so.
- **Wider scope than expected.** The feed covers rail and Luas as well as buses, so results are split by mode using `route_type`.
- **Outages.** One evening the API stopped responding for several hours. The logger now backs off after repeated failures and records each attempt.

More detail is in [docs/methodology.md](docs/methodology.md).

## Run it yourself

1. Register at the [NTA developer portal](https://developer.nationaltransport.ie/) and subscribe to the GTFS-Realtime API for a key.
2. Download the static GTFS from the NTA and keep `routes.txt`.
3. Follow [pipeline/SERVER_SETUP.md](pipeline/SERVER_SETUP.md) to run the logger in Docker, then [pipeline/AUTOMATION_SETUP.md](pipeline/AUTOMATION_SETUP.md) for the daily publish.

Never commit your key. `.env` and the database are in `.gitignore`.

## Repository layout

```
index.html        generated dashboard (served by GitHub Pages; rebuilt daily)
pipeline/         logger, analysis, dashboard builder, Docker files, setup guides
docs/             methodology and data dictionary
```

## Built with

Python (standard library, pandas), SQLite, Docker Compose, cron, GitHub Pages, a small Hetzner VPS.

## Licence and attribution

Code: MIT, see [LICENSE](LICENSE). Transport data: National Transport Authority GTFS and GTFS-Realtime, licensed CC BY 4.0. This is an independent project, not affiliated with the NTA or any operator.

## Ideas for next

- Check the feed's delays against official published punctuality figures
- Add weather and compare delays on wet and dry days
- Estimate "ghost buses": scheduled trips that never appear in the feed
- Compare school term with holiday weeks
