# Two Sites on One Server

> **Audience:** Technical staff who want a demo or test site beside a live one.
> **Most agencies do not need this.** To set up KoNote, see [Installing KoNote](install-konote.md).

You can run a demo instance alongside production on the same VPS -- useful for testing, training, and showing KoNote to prospective agencies. The two instances share a single Caddy reverse proxy but have completely separate databases and encryption keys.

## Architecture

```
Internet
  |
  +-- konote.yourdomain.ca -----> Caddy -----> konote-web-1:8000 (production)
  |                                 |
  +-- konote-dev.yourdomain.ca ---> +--------> konote-dev-web:8000 (demo)
```

Both web containers connect to a shared Docker network (`konote-proxy`) so the production Caddy can reach the dev instance. Each instance has its own databases, encryption keys, and volumes.

## Step 1: Add the dev DNS record

Add an A record for `konote-dev.yourdomain.ca` pointing to the same VPS IP. See [Point the web address at the server](install-konote.md#2-point-the-web-address-at-the-server).

## Step 2: Create the shared Docker network

```bash
sudo docker network create konote-proxy
```

## Step 3: Create the production override

The production instance needs a `docker-compose.override.yml` that connects its web and caddy containers to the shared network:

```bash
sudo nano /opt/konote/docker-compose.override.yml
```

```yaml
# Production override — connects Caddy and web to the shared proxy network
# so Caddy can reach both prod and dev web containers by container name.
# This file is automatically merged with docker-compose.yml when you run
# "docker compose up". You don't need to reference it explicitly.
services:
  web:
    networks:
      - frontend
      - backend
      - konote-proxy    # adds the shared network so Caddy can route to this container

  caddy:
    networks:
      - frontend
      - konote-proxy    # adds the shared network so Caddy can also reach the dev container

networks:
  konote-proxy:
    external: true      # "external" means this network already exists (created in Step 2)
```

Apply the override:

```bash
cd /opt/konote
sudo docker compose up -d
```

## Step 4: Update the production Caddyfile

Replace the Caddyfile with one that serves both domains. Use **explicit container names** (not service names) to avoid DNS conflicts between the two instances:

```bash
sudo nano /opt/konote/Caddyfile
```

```
konote.yourdomain.ca {
    reverse_proxy konote-web-1:8000

    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains; preload"
        X-Content-Type-Options "nosniff"
        Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=()"
        -Server
    }

    encode gzip
}

konote-dev.yourdomain.ca {
    reverse_proxy konote-dev-web-1:8000

    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains; preload"
        X-Content-Type-Options "nosniff"
        Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=()"
        -Server
    }

    encode gzip
}
```

> **CRITICAL: Use explicit container names, never bare service names.** Both instances define a `web` service. When Caddy is connected to both frontend networks, Docker DNS can resolve the bare name `web` to either container unpredictably. If it resolves to the wrong one, the production site returns 404 on every page (because django-tenants doesn't recognise the domain). Use `konote-web-1` and `konote-dev-web-1` (the container names) to avoid this.

## Step 5: Clone and configure the dev instance

```bash
# Clone to a separate directory
sudo git clone https://github.com/Staffordshire-Projects/konote.git /opt/konote-dev
cd /opt/konote-dev
```

Generate new credentials (different from production):

```bash
echo "DEV_SECRET_KEY:"
python3 -c "import secrets; print(secrets.token_urlsafe(48))"

echo "DEV_FIELD_ENCRYPTION_KEY:"
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

echo "DEV_EMAIL_HASH_KEY:"
python3 -c "import secrets; print(secrets.token_urlsafe(32))"

echo "DEV_POSTGRES_PASSWORD:"
python3 -c "import secrets; print(secrets.token_urlsafe(32))"

echo "DEV_AUDIT_POSTGRES_PASSWORD:"
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Create the dev `.env`:

```bash
sudo nano /opt/konote-dev/.env
```

```ini
# KoNote Dev/Demo Instance
SECRET_KEY=PASTE_DEV_SECRET_KEY
FIELD_ENCRYPTION_KEY=PASTE_DEV_ENCRYPTION_KEY
EMAIL_HASH_KEY=PASTE_DEV_EMAIL_HASH_KEY

# Main database
POSTGRES_USER=konote_dev
POSTGRES_PASSWORD=PASTE_DEV_POSTGRES_PASSWORD
POSTGRES_DB=konote_dev

# Audit database
AUDIT_POSTGRES_USER=audit_dev
AUDIT_POSTGRES_PASSWORD=PASTE_DEV_AUDIT_PASSWORD
AUDIT_POSTGRES_DB=konote_dev_audit

# Domain
DOMAIN=konote-dev.yourdomain.ca
ALLOWED_HOSTS=konote-dev.yourdomain.ca,localhost
CSRF_TRUSTED_ORIGINS=https://konote-dev.yourdomain.ca

# Auth and mode
AUTH_MODE=local
KONOTE_MODE=demo
DEMO_MODE=true

# Email (console backend -- demo doesn't need real email)
DEFAULT_FROM_EMAIL=KoNote Dev <noreply@konote.app>
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
EMAIL_PORT=587
EMAIL_USE_TLS=True
```

## Step 6: Create the dev docker-compose override

```bash
sudo nano /opt/konote-dev/docker-compose.override.yml
```

```yaml
# Dev instance override — gives each container a unique name, disables its own
# Caddy (production Caddy handles both domains), and uses separate database
# volumes so dev data is completely isolated from production.
services:
  web:
    container_name: konote-dev-web       # unique name so Caddy can address it directly
    ports: !reset []                     # removes the host port mapping from the base file
                                         # (Caddy reaches this container via Docker network instead)
    networks:
      - frontend
      - backend
      - konote-proxy                     # shared network so production Caddy can reach this container

  db:
    container_name: konote-dev-db
    volumes:
      - dev_pgdata:/var/lib/postgresql/data   # separate volume — dev data stays isolated from prod

  audit_db:
    container_name: konote-dev-audit-db
    volumes:
      - dev_audit_pgdata:/var/lib/postgresql/data
      - ./scripts/audit_db_init.sql:/docker-entrypoint-initdb.d/01-init.sql

  caddy:
    profiles:
      - disabled                         # disables this container — production Caddy handles both domains

  autoheal:
    container_name: konote-dev-autoheal

volumes:
  dev_pgdata:                            # separate named volumes prevent data mixing
  dev_audit_pgdata:

networks:
  konote-proxy:
    external: true                       # connects to the shared network created in Step 2
```

Key details:
- `ports: !reset []` removes the host port mapping (Caddy reaches it via Docker network)
- `caddy: profiles: [disabled]` disables the dev's own Caddy (production Caddy handles both domains)
- Separate volume names (`dev_pgdata`, `dev_audit_pgdata`) keep data isolated from production
- Unique container names prevent conflicts

## Step 7: Start the dev instance

```bash
cd /opt/konote-dev
sudo docker compose up -d --build
```

## Step 8: Reload production Caddy

```bash
cd /opt/konote
sudo docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
```

## Step 9: Verify

```bash
# Check all containers
sudo docker compose -f /opt/konote/docker-compose.yml ps
sudo docker compose -f /opt/konote-dev/docker-compose.yml ps
```

You should see 9 containers total (5 prod + 4 dev).

Open `https://konote-dev.yourdomain.ca` in your browser. You should see the login page with **demo quick-login buttons** that let you switch between different roles without passwords.

> **Note:** Caddy provisions the dev certificate separately. If DNS is still propagating for the dev subdomain, the certificate may take a few minutes to appear. Caddy retries automatically.

## Dev Instance: Automatic Database Reset on Migration Failure

The dev instance uses `DEMO_MODE=true` and only contains demo data. When the deploy script detects a migration failure on the dev instance (e.g., because the dev database was created from an older branch), it automatically:

1. Stops the web container
2. Drops and recreates both databases (main + audit)
3. Restarts the web container (which auto-migrates and re-seeds demo data)

This means the dev instance **always comes back to a working state** after a deploy, even if the database schema is completely out of sync. Production never auto-resets — it fails loudly so you can investigate.

If you need to manually reset the dev database:

```bash
cd /opt/konote-dev
docker compose stop web
docker compose exec -T db psql -U konote_dev -d postgres \
    -c "DROP DATABASE IF EXISTS konote_dev;" \
    -c "CREATE DATABASE konote_dev OWNER konote_dev;"
docker compose exec -T audit_db psql -U audit_dev -d postgres \
    -c "DROP DATABASE IF EXISTS konote_dev_audit;" \
    -c "CREATE DATABASE konote_dev_audit OWNER audit_dev;"
docker compose up -d web
# Wait ~60s for migrations + seed to complete, then check health
docker compose ps
```

## "404 Not Found" on production but dev works (multi-instance)

If all URLs on the production domain return 404 but the dev domain works fine, **Caddy is routing production traffic to the dev web container**. This happens because of a Docker DNS conflict:

- Both instances define a `web` service
- When Caddy is connected to both frontend networks, Docker DNS can resolve `web` to the dev container instead of production
- The dev container doesn't recognise the production domain, so django-tenants returns 404

**Fix:**

1. Check the Caddyfile uses explicit container names (not bare service names):

```
# Wrong — ambiguous when multiple instances share a network
reverse_proxy web:8000

# Correct — unambiguous container name
reverse_proxy konote-web-1:8000
```

2. Edit the Caddyfile on the VPS:

```bash
sudo nano /opt/konote/Caddyfile
```

3. Restart Caddy to pick up the change:

```bash
sudo docker restart konote-caddy-1
```

> **Note:** The deploy script preserves the Caddyfile across deploys (it backs up and restores custom Caddyfiles that differ from the repo template). You can also protect it manually with `git update-index --skip-worktree Caddyfile`.
