# Deploying PARE with HTTPS (Oracle Cloud / Ubuntu VM)

PARE runs on one Linux VM with Docker Compose, behind **Caddy**, which:
- gets and renews the HTTPS certificate automatically;
- serves the web app and the API from a single origin, `https://<your domain>`.

| Path | Goes to | Notes |
|---|---|---|
| `/api/*` | `api:8000` | `flush_interval -1` and no compression, so live run status (server-sent events) streams without buffering |
| everything else | `web:3000` | gzip/zstd compressed |

Only Caddy publishes ports (80, 443 and 443/udp). The other services (postgres, redis,
searxng, api, worker and web) have no host ports. They talk only on the internal Docker
network.

Files involved:
- `docker-compose.prod.yml`;
- `Caddyfile`;
- `.env.prod.example`. Copy it to `.env.prod`, which is git-ignored.

## 1. The VM

- **Size:** an Oracle Cloud *Ampere A1* (ARM) VM with 2 OCPUs and 12 GB RAM is plenty. 1 GB
  of RAM is not enough for the worker's headless Chromium.
- **OS:** Ubuntu 22.04 or 24.04.
- **Open ports 80 and 443 in two places:**
  1. **Oracle VCN:** Networking → your VCN → Security Lists (or the instance's Network
     Security Group) → add ingress rules for TCP 80 and TCP 443 from `0.0.0.0/0`. Optionally
     add UDP 443 for HTTP/3.
  2. **The Ubuntu firewall.** Oracle's Ubuntu images ship iptables rules that drop
     everything except SSH:
     ```bash
     sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
     sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
     sudo iptables -I INPUT 6 -m state --state NEW -p udp --dport 443 -j ACCEPT
     sudo netfilter-persistent save
     ```
- **Install Docker and the Compose plugin:**
  ```bash
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker $USER   # log out and back in
  ```

## 2. A domain

Point a domain at the VM's public IP before the first start. Caddy needs it to get the
certificate.

- **DuckDNS (free):** create a subdomain at duckdns.org (for example `pare.duckdns.org`) and
  set its IP to the VM's public IP.
- **Your own domain:** add an `A` record pointing at the VM's public IP.

Check it with `dig +short pare.duckdns.org`. It must print the VM's IP.

## 3. Configure

```bash
git clone <your PARE repository> pare && cd pare
cp .env.prod.example .env.prod
nano .env.prod
```

Fill in every `CHANGE_ME`:
- `PARE_DOMAIN` (for example `pare.duckdns.org`) and `ACME_EMAIL`;
- the secrets `POSTGRES_PASSWORD`, `JWT_SECRET`, `SECRETS_MASTER_KEY` and `SEARXNG_SECRET`.

Generate each secret with:

```bash
openssl rand -base64 48 | tr -d '\n=+/'; echo
```

Keep a copy of `SECRETS_MASTER_KEY` somewhere safe. Without it, the AI provider keys stored
in PARE can't be decrypted.

## 4. Start

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.prod ps
```

- **Database migrations:** the API container runs `alembic upgrade head` every time it
  starts, so a fresh server gets the full schema on the first start. To run migrations by
  hand (for example after a restore):
  ```bash
  docker compose -f docker-compose.prod.yml --env-file .env.prod exec api alembic upgrade head
  ```
- **The web app's API address** is baked in at build time from `PARE_DOMAIN`
  (`web.build.args.NEXT_PUBLIC_API_URL`). After changing the domain, rebuild with
  `up -d --build`.
- **Session cookies** are `Secure` (`SESSION_COOKIE_SECURE=true`). uvicorn trusts Caddy's
  `X-Forwarded-*` headers, so it sees HTTPS and the real client IP.

Open `https://<your domain>` and create your account. Then set `ALLOW_REGISTRATION=false` in
`.env.prod` and apply it with `up -d`.

Follow the logs with:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod logs -f caddy api worker
```

## 5. Upgrade

```bash
git pull
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
```

Migrations run when the new API container starts. Runs that were in progress are recovered
from PostgreSQL by the worker's sweep.

## 6. Back up

Everything that matters is in PostgreSQL. Back it up regularly and copy the files off the
VM:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod exec -T postgres \
  pg_dump -U pare -d pare -Fc > pare-$(date +%F).dump
```

To restore into a fresh stack:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod exec -T postgres \
  pg_restore -U pare -d pare --clean --if-exists < pare-YYYY-MM-DD.dump
```

Also keep `.env.prod`, or at least `SECRETS_MASTER_KEY`. The `caddy_data` volume holds the
certificates; if it is lost, Caddy simply gets new ones.

## Troubleshooting

- **No certificate / Caddy keeps retrying:** check the DNS record, and that ports 80 and 443
  are open in *both* the VCN security list and iptables.
- **Live run status doesn't update:** check that requests reach the API at `/api/...`. The
  stream must not pass through another proxy or CDN that buffers responses.
- **400 "Invalid host header":** `PARE_DOMAIN` must match the domain you browse to exactly.
