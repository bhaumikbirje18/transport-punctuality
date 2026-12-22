# Running the TFI logger on a small rented server

Goal: the logger runs 24/7 on a server, so your Mac can be switched off.
Your key stays on the server in a `.env` file. Never paste it into GitHub.

## 0. Before you start
- Keep the Mac logger running until the server version is confirmed working.
- Put these files together in one folder on your Mac called `tfi-logger`:
  `tfi_logger.py`, `Dockerfile`, `docker-compose.yml`, `env.example`

## 1. Make an SSH key on your Mac (skip if you already have one)
```
ssh-keygen -t ed25519
cat ~/.ssh/id_ed25519.pub
```
Press Enter through the prompts. The second command prints your *public* key.
You paste that into the provider's "SSH key" box when creating the server.
Never share the file without `.pub`.

## 2. Create the server
- Provider: any reputable one (Hetzner, DigitalOcean, Vultr, AWS Lightsail...).
  Check current prices yourself, as they change.
- Image: **Ubuntu 24.04 LTS**
- Size: the smallest option (1 vCPU, 1-2 GB RAM) is plenty.
- Location: an EU region. If the NTA API refuses the server later (HTTP 403),
  the server's location is one thing to rule out.
- Add your SSH public key. Skip paid extras. Set a billing alert if the provider offers one.

## 3. First login and basic safety
On your Mac (replace SERVER_IP):
```
ssh root@SERVER_IP
```
On the server:
```
apt update && apt upgrade -y
ufw allow OpenSSH && ufw --force enable
curl -fsSL https://get.docker.com | sh
adduser --disabled-password --gecos "" tfi
usermod -aG docker tfi
rsync --archive --chown=tfi:tfi ~/.ssh /home/tfi
apt install -y sqlite3
exit
```
The logger needs no open ports, so the firewall only allows SSH.
From now on, log in as the `tfi` user:
```
ssh tfi@SERVER_IP
```

## 4. Upload the files
On your Mac, from the folder that contains `tfi-logger`:
```
scp -r tfi-logger tfi@SERVER_IP:~/
```

## 5. Add your key on the server
```
ssh tfi@SERVER_IP
cd ~/tfi-logger
mkdir -p data
cp env.example .env
nano .env          # replace the placeholder with your primary key, then Ctrl+O, Enter, Ctrl+X
chmod 600 .env
```

## 6. Test, then start
```
docker compose run --rm logger python tfi_logger.py --once
```
You should see "OK: ... trips in feed". Then:
```
docker compose up -d --build
docker compose ps                  # STATUS should become "healthy" after ~2 minutes
docker compose logs --tail 20      # look for "saved ... trips" lines
```
Now stop the logger on your Mac (Ctrl+C), so two loggers don't write the same data.

## 7. Everyday commands (run inside ~/tfi-logger)
| What | Command |
|---|---|
| Watch live logs | `docker compose logs -f --tail 20` |
| Stop | `docker compose down` |
| Restart | `docker compose restart` |
| Update after editing files | `docker compose up -d --build` |
| Row count | `sqlite3 data/tfi_trip_updates.db "select count(*) from trip_updates;"` |
| Disk space | `df -h /` |

## 8. Back up the data to your Mac (do this weekly)
On the server, make a consistent copy:
```
sqlite3 ~/tfi-logger/data/tfi_trip_updates.db ".backup '/home/tfi/tfi-logger/data/backup.db'"
```
On your Mac:
```
scp tfi@SERVER_IP:~/tfi-logger/data/backup.db ~/tfi-project/server_backup.db
```
Your analysis script can read that copy with `--db server_backup.db`.
The first Mac-collected data uses the same table layout, so it can be merged later.

## 9. If something goes wrong
- `HTTP 401/403` in the logs: key wrong or not active. Edit `.env`, then `docker compose up -d`.
  A 403 only from the server (while it works from your Mac) can mean the server's location is the problem.
- Status shows `unhealthy` or the container keeps restarting: read `docker compose logs --tail 50`.
- Can't log in over SSH: confirm you added the public key (`.pub`) when creating the server.
- Server rebooted: the container starts again by itself (`restart: unless-stopped`).
