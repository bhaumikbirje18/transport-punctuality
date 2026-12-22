# Fully automatic: logger + daily analysis + website, with your Mac off

Server (always on) does everything:
  logger container (every minute)  ->  database
  daily at 04:30: analysis -> dashboard page -> pushed to GitHub -> GitHub Pages serves it free

Prerequisite: the server from SERVER_SETUP.md (Docker installed, `tfi-logger` folder uploaded).

## 0. Move your existing data to the server (so the history isn't lost)
On your Mac (the logger can stay running):
    cd ~/tfi-project
    sqlite3 tfi_trip_updates.db ".backup 'mac_snapshot.db'"
    ssh tfi@SERVER_IP "mkdir -p ~/tfi-logger/data"
    scp mac_snapshot.db tfi@SERVER_IP:~/tfi-logger/data/tfi_trip_updates.db
(It is over a gigabyte, so the upload takes a while.) Do this BEFORE starting the server logger.
Then, once the server logger is running, stop the one on your Mac. A few minutes of overlap is harmless.

## 1. Upload the new files and the timetable names
From your Mac, copy everything in this kit over the old folder, plus the routes file:
    scp -r tfi-logger-deploy/* tfi@SERVER_IP:~/tfi-logger/
    ssh tfi@SERVER_IP "mkdir -p ~/tfi-logger/GTFS_Realtime"
    scp ~/tfi-project/GTFS_Realtime/routes.txt tfi@SERVER_IP:~/tfi-logger/GTFS_Realtime/
Only routes.txt is needed (route names and types). Refresh it every month or two, as the NTA changes it.
Start (or restart) the logger on the server:
    ssh tfi@SERVER_IP
    cd ~/tfi-logger && docker compose up -d --build logger

## 2. A GitHub repo for the website
1. On github.com create a PUBLIC repo, e.g. `transport-punctuality` (empty, no README).
2. Settings > Pages > Source: "Deploy from a branch", branch `main`, folder `/ (root)`.
3. On the server, make a key only this repo can use:
       ssh-keygen -t ed25519 -f ~/.ssh/gh_deploy -N ""
       cat ~/.ssh/gh_deploy.pub
4. In the repo: Settings > Deploy keys > Add deploy key. Paste the .pub text, tick "Allow write access".
5. Tell ssh to use it:
       printf 'Host github.com\n  IdentityFile ~/.ssh/gh_deploy\n  IdentitiesOnly yes\n' >> ~/.ssh/config
       chmod 600 ~/.ssh/config
6. Clone the repo as the `site` folder and set your name:
       cd ~/tfi-logger
       git clone git@github.com:YOUR_USERNAME/transport-punctuality.git site
       cd site && git config user.name "Your Name" && git config user.email "you@example.com" && cd ..
   (Type "yes" if ssh asks about github.com's fingerprint.)
Only the aggregated page (index.html) is ever pushed. Never the database or your NTA key.

## 3. Test the whole chain once
    cd ~/tfi-logger
    ./daily_update.sh
The first run builds the image and takes a few minutes. Success ends with "published".
Your site appears at https://YOUR_USERNAME.github.io/transport-punctuality/ after a minute or two.

## 4. Schedule it
    crontab -e
Add this line (daily at 04:30 server time):
    30 4 * * * /home/tfi/tfi-logger/daily_update.sh >> /home/tfi/tfi-logger/daily_update.log 2>&1

## Checking on it
    docker compose ps                  # logger should say "healthy"
    tail -n 5 daily_update.log         # last lines: "published" or an error
    df -h /                            # disk space (the database grows about a gigabyte a day)

## Known limits
- Disk: the logger now skips unchanged rows. Measure the saving after an hour or two:
      sqlite3 data/tfi_trip_updates.db "select round(100.0*sum(n_saved)/sum(n_trips)) as pct_saved_of_feed from poll_log where n_saved is not null;"
  Keep an eye on `df -h /` weekly. If it still grows too fast, poll every 2 minutes (`--interval 120` in docker-compose.yml).
- No alerts: if the logger dies you only find out by checking. A free uptime monitor can be added later.
- The page is only as good as the feed: bus and rail delays are the feed's own numbers (see the note on the page).
- Weekly backup: use the sqlite .backup + scp steps in SERVER_SETUP.md.
