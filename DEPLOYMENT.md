# Deployment — Oracle Cloud (Ubuntu) + Docker Compose + Caddy

> **Status: not deployed yet.** These are the steps to deploy. Nothing here has been run on a real Oracle VM, and
> no public URL exists until you complete them and DNS/HTTPS are working.

## 1. Create the VM

- OCI Console → Compute → Instance: Ubuntu 22.04 or 24.04. Ampere A1 (ARM) works because all images are multi-arch.
  2 OCPU / 8–12 GB RAM is comfortable. Add your SSH key.
- Reserve a **public IP** and point a DNS **A record** (for example `api.yourdomain.com`) at it.

## 2. Open the firewall (both layers)

1. OCI: VCN → Security List (or NSG) → add ingress rules for TCP **80** and **443** from `0.0.0.0/0`.
2. On the VM (Oracle Ubuntu images ship with restrictive iptables rules):
```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```
Do **not** expose 5432 (PostgreSQL), 6379 (Redis) or 8000 publicly.

## 3. Install Docker

```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker
docker compose version
```

## 4. Get the code and configure

```bash
git clone <your-repo-url> h2h && cd h2h/backend
cp .env.example .env && chmod 600 .env
nano .env
```
Production values (all required, because startup fails fast otherwise):
```
APP_ENV=production
DEBUG=false
SECRET_KEY=<python -c "import secrets;print(secrets.token_urlsafe(48))">
JWT_SECRET_KEY=<different random value>
POSTGRES_PASSWORD=<strong random>
DATABASE_URL=postgresql+asyncpg://postgres:<POSTGRES_PASSWORD>@postgres:5432/h2h_whatsapp
REDIS_URL=redis://redis:6379/0
QUEUE_BACKEND=redis
LLM_PROVIDER=nvidia          # or groq
NVIDIA_API_KEY=...           # rotate any key that was ever pasted into chat
TYPESAFE_API_KEY=...         # or JEV_ENABLED=false
META_APP_SECRET=... META_VERIFY_TOKEN=... META_ACCESS_TOKEN=... META_PHONE_NUMBER_ID=... META_WABA_ID=... META_API_VERSION=v22.0
CORS_ORIGINS=https://your-admin-frontend.example
METRICS_TOKEN=<random>
CAMPAIGNS_ENABLED=false
```

## 5. Start, migrate, seed and create the admin

```bash
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose exec api python scripts/seed_business.py
docker compose exec api python scripts/seed_knowledge.py
docker compose exec api python scripts/bootstrap_admin.py     # interactive; no default password
docker compose ps        # api, worker, postgres, redis should be healthy
curl -s localhost:8000/health/ready
```
The API container runs uvicorn as a non-root user with `--proxy-headers`, so the client IP is taken from Caddy's
`X-Forwarded-For`.

## 6. HTTPS with Caddy

Use the provided `Caddyfile.example`. Copy it to `Caddyfile` and set your domain:
```
api.yourdomain.com {
    encode gzip
    reverse_proxy api:8000
}
```
Run Caddy on the same Docker network. For example, add a `caddy` service to the compose file (image `caddy:2`,
ports `80:80` and `443:443`, mount `./Caddyfile:/etc/caddy/Caddyfile` and a `caddy_data` volume), or install Caddy
on the host and use `reverse_proxy 127.0.0.1:8000` with the API port bound to localhost only. Caddy obtains and
renews Let's Encrypt certificates automatically once DNS points at the VM.

Verify:
```bash
curl https://api.yourdomain.com/health
curl "https://api.yourdomain.com/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=$META_VERIFY_TOKEN&hub.challenge=ok"
```
Then configure Meta as described in [META_SETUP.md](META_SETUP.md). The callback URL is `https://api.yourdomain.com/webhooks/whatsapp`.

## 7. Health checks and monitoring

- `/health/live` (process), `/health/ready` (DB, and Redis if configured), and `/health/providers` (admin token required).
- Docker health checks are defined for postgres, redis and api. Restart policy is `unless-stopped`.
- `/metrics` returns Prometheus text, protected by `Authorization: Bearer $METRICS_TOKEN`.
- Logs are structured JSON on stdout: `docker compose logs -f api worker`. Secrets and phone numbers are redacted.

## 8. Backups

```bash
mkdir -p ~/backups
# nightly at 02:30 (crontab -e)
30 2 * * * cd ~/h2h/backend && docker compose exec -T postgres pg_dump -U postgres -Fc h2h_whatsapp > ~/backups/h2h_$(date +\%F).dump && find ~/backups -name 'h2h_*.dump' -mtime +14 -delete
```
Restore:
```bash
docker compose exec -T postgres pg_restore -U postgres -d h2h_whatsapp --clean --if-exists < ~/backups/h2h_YYYY-MM-DD.dump
```
Copy the backups off the VM as well (for example OCI Object Storage via `oci os object put`). Redis holds only
transient queue and rate-limit data, which the DB sweep recovers, so it needs no backup.

## 9. Upgrades and rollback

```bash
cd ~/h2h && git pull
cd backend && docker compose build && docker compose up -d
docker compose exec api alembic upgrade head
```
To roll back, take a backup first, then `git checkout <previous tag>`, `docker compose up -d --build`, and
`alembic downgrade <revision>` only if a migration has to be reverted. Otherwise restore the backup.

## 10. Graceful shutdown

`docker compose stop` sends SIGTERM. The API drains in-flight inline jobs, and the worker finishes its current
event and exits. Events that were not finished stay in `webhook_events` and are picked up on the next start.
