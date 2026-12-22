# Deployment Guide (Podman / CentOS)

This guide covers deploying Metron on a fresh CentOS droplet using rootless Podman
with Quadlet (systemd-managed containers).

## Table of Contents

- [Architecture](#architecture)
- [1. Create admin users and add SSH keys](#1-create-admin-users-and-add-ssh-keys)
- [2. Provision the droplet](#2-provision-the-droplet)
- [3. Create the deploy user](#3-create-the-deploy-user)
- [4. Clone the repo](#4-clone-the-repo)
- [5. Configure the environment file](#5-configure-the-environment-file)
- [6. Install Quadlet unit files](#6-install-quadlet-unit-files)
- [7. Obtain TLS certificates](#7-obtain-tls-certificates)
  - [Install certbot](#install-certbot)
  - [Migrating from an existing droplet — copy existing certificates](#migrating-from-an-existing-droplet--copy-existing-certificates)
  - [Fresh deployment — issue a new certificate](#fresh-deployment--issue-a-new-certificate)
  - [Certificate renewal](#certificate-renewal)
- [8. Build the app image](#8-build-the-app-image)
- [9. Migrate data from the existing droplet](#9-migrate-data-from-the-existing-droplet)
  - [9a. Dump the database on the old droplet](#9a-dump-the-database-on-the-old-droplet)
  - [9b. Transfer the dump to the new droplet](#9b-transfer-the-dump-to-the-new-droplet)
  - [9c. Restore the database on the new droplet](#9c-restore-the-database-on-the-new-droplet)
- [10. Start services](#10-start-services)
- [Pre-cutover testing](#pre-cutover-testing)
  - [Copy the existing TLS certificates from the old droplet](#copy-the-existing-tls-certificates-from-the-old-droplet)
  - [Override DNS on your local machine](#override-dns-on-your-local-machine)
- [Cutover: switching traffic from the old droplet to the new one](#cutover-switching-traffic-from-the-old-droplet-to-the-new-one)
  - [Reserved IP (~zero downtime)](#reserved-ip-zero-downtime)
- [Updating the application](#updating-the-application)
- [History cleanup](#history-cleanup)
- [Upload cleanup](#upload-cleanup)
- [Notification digests](#notification-digests)
  - [Upgrading from the review digest timer](#upgrading-from-the-review-digest-timer)
- [OpenCollective donor sync](#opencollective-donor-sync)
  - [Initial setup](#initial-setup)
  - [Automated sync with a systemd timer](#automated-sync-with-a-systemd-timer)
- [Database backups](#database-backups)
  - [One-time setup](#one-time-setup)
  - [Manual backup](#manual-backup)
  - [Automated backups with a systemd timer](#automated-backups-with-a-systemd-timer)
  - [Restoring from a backup](#restoring-from-a-backup)
- [Upgrading PostgreSQL](#upgrading-postgresql)
  - [Minor version updates](#minor-version-updates)
  - [Major version upgrade (16 → 18)](#major-version-upgrade-16--18)
- [Enable persistent journals](#enable-persistent-journals)
- [Fail2ban](#fail2ban)
  - [Install](#install)
  - [Ban ipset setup](#ban-ipset-setup)
  - [Deploy filters and jail config](#deploy-filters-and-jail-config)
  - [Thresholds](#thresholds)
  - [Useful fail2ban commands](#useful-fail2ban-commands)
  - [Manually blocked IP ranges](#manually-blocked-ip-ranges)
  - [Updating filters or jail config](#updating-filters-or-jail-config)
- [API observability](#api-observability)
  - [Logs](#logs)
  - [Redis counters](#redis-counters)
  - [Response cache audit](#response-cache-audit)
- [Account observability](#account-observability)
  - [Finding duplicate accounts by IP](#finding-duplicate-accounts-by-ip)
- [Useful commands](#useful-commands)
- [File locations on the droplet](#file-locations-on-the-droplet)

---

## Architecture

```
internet (80/443) → firewalld → nginx container (host network, :8080/:8443)
                                      ↓ 127.0.0.1:8923
                             metron-anubis (Anubis, metron.network)
                                      ↓ host.containers.internal:8000
                              metron-web (gunicorn, host network, :8000)
                                      ↓ 127.0.0.1:5432 / 127.0.0.1:6379
                          metron-postgres  metron-redis
                              (metron.network, published to loopback)
```

Both nginx and metron-web use `Network=host` so they sit directly on the host
network stack. This routes outbound connections (e.g. to DigitalOcean Spaces S3)
through the kernel network stack rather than through pasta's user-space proxy,
which eliminates intermittent connect timeouts. The trade-off is that
`Network=host` containers cannot use Podman's container-name DNS resolution;
any service metron-web needs to reach must be published to the host loopback
and addressed as `127.0.0.1`. metron-postgres and metron-redis
remain on the `metron` bridge network but publish their ports to `127.0.0.1`
so metron-web can reach them via the host loopback. metron-anubis stays on the
bridge network and is published on `127.0.0.1:8923` so nginx can reach it;
it forwards to metron-web via `host.containers.internal:8000`. Anubis enforces
a proof-of-work challenge for browser traffic; API requests (`/api/`) pass
through unconditionally. Static and media files are served from DigitalOcean
Spaces (S3-compatible); the containers have no local file storage responsibility
beyond database and cache data volumes.

---

## 1. Create admin users and add SSH keys

These steps are performed as root (or the default admin user provided by
DigitalOcean) before any other setup. For each server admin, create a user
account, grant sudo access, set a temporary password, and install their SSH
public key:

```bash
# Create the admin account
useradd -m -G wheel <admin-username>

# Set a temporary password — share it with the admin out-of-band and force
# them to change it on first login
passwd <admin-username>
chage -d 0 <admin-username>

# Add their SSH public key
mkdir -p /home/<admin-username>/.ssh
chmod 700 /home/<admin-username>/.ssh
echo "<paste-public-key>" > /home/<admin-username>/.ssh/authorized_keys
chmod 600 /home/<admin-username>/.ssh/authorized_keys
chown -R <admin-username>:<admin-username> /home/<admin-username>/.ssh
```

On CentOS, members of the `wheel` group have full sudo access by default.

Repeat for each admin, then verify SSH key login works for each account before
disabling password authentication:

```bash
# Once all admins can log in with their keys, disable password auth
sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart sshd
```

---

## 2. Provision the droplet

Install Podman and firewalld, then use firewalld to forward the standard
HTTP/HTTPS ports to unprivileged ports that the rootless nginx container binds
instead. This is more targeted than lowering the kernel's unprivileged port
start system-wide.

```bash
dnf install -y podman firewalld git
systemctl enable --now firewalld

# Forward external ports 80/443 to the ports the rootless nginx container
# binds (8080/8443). Masquerade is required for local port forwarding.
firewall-cmd --permanent --add-forward-port=port=80:proto=tcp:toport=8080
firewall-cmd --permanent --add-forward-port=port=443:proto=tcp:toport=8443
firewall-cmd --permanent --add-masquerade
firewall-cmd --reload
```

---

## 3. Create the deploy user

Create a dedicated `metron` service account and enable systemd linger so its
user services survive logout:

```bash
sudo useradd -m metron
sudo loginctl enable-linger metron
sudo usermod -aG systemd-journal metron
```

Admins can switch to the service user with:

```bash
sudo su - metron
```

Using `sudo su - metron` (rather than `sudo -u metron -s`) gives a full login
shell which correctly sets `XDG_RUNTIME_DIR` — required for `systemctl --user`
commands to work. Add it to the metron user's `~/.bashrc` as a safety net:

```bash
echo 'export XDG_RUNTIME_DIR=/run/user/$(id -u)' >> /home/metron/.bashrc
```

---

## 4. Clone the repo

```bash
sudo su - metron
cd ~
git clone https://github.com/Metron-Project/metron.git metron
```

---

## 5. Configure the environment file

```bash
mkdir -p ~/.config/containers
cp ~/metron/metron.env.example ~/.config/containers/metron.env
chmod 600 ~/.config/containers/metron.env
vi ~/.config/containers/metron.env   # fill in all values
```

Generate the Anubis signing key and paste it into `ED25519_PRIVATE_KEY_HEX`:

```bash
openssl rand -hex 32
```

---

## 6. Install Quadlet unit files

Quadlet reads `.container`, `.network`, and `.volume` files from
`~/.config/containers/systemd/` and generates systemd user units automatically.

```bash
mkdir -p ~/.config/containers/systemd
cp ~/metron/.quadlet/* ~/.config/containers/systemd/
systemctl --user daemon-reload
```

Verify the units were generated without errors:

```bash
systemctl --user list-unit-files 'metron-*'
```

---

## 7. Obtain TLS certificates

### Install certbot

Certbot is not included with CentOS. Install it from EPEL:

```bash
sudo dnf install -y epel-release
sudo dnf install -y certbot
```

### Migrating from an existing droplet — copy existing certificates

While DNS still points at the old droplet, issuing a new certificate will fail
because Let's Encrypt cannot reach this droplet to complete the ACME challenge.
Copy the existing valid certificates from the old droplet instead:

```bash
mkdir -p ~/.local/share/metron/{letsencrypt,certbot-webroot}

# On the OLD droplet — archive the letsencrypt directory
sudo tar -czf /tmp/letsencrypt.tar.gz -C /etc letsencrypt

# Transfer to the new droplet
scp /tmp/letsencrypt.tar.gz metron@<new-droplet-ip>:/tmp/

# On the NEW droplet — extract into the user cert directory
tar -xzf /tmp/letsencrypt.tar.gz -C ~/.local/share/metron/letsencrypt \
  --strip-components=1
rm /tmp/letsencrypt.tar.gz
```

### Fresh deployment — issue a new certificate

For a **fresh deployment** with DNS already pointing at this droplet, use the
standalone method (nginx is not yet running). Because firewalld forwards
external port 80 to 8080, certbot must bind on 8080 so the ACME challenge
traffic reaches it:

```bash
mkdir -p ~/.local/share/metron/{letsencrypt,certbot-webroot}

sudo certbot certonly --standalone \
  --http-01-port 8080 \
  -d metron.cloud -d www.metron.cloud \
  --config-dir /home/metron/.local/share/metron/letsencrypt \
  --work-dir /tmp/certbot \
  --logs-dir /tmp/certbot-logs

sudo chown -R metron:metron ~/.local/share/metron/letsencrypt
```

### Certificate renewal

Once nginx is running, renewals use the webroot method. Set up a systemd user
timer so renewal runs automatically as the `metron` user.

Create the service unit at `~/.config/systemd/user/certbot-renew.service`:

```ini
[Unit]
Description=Certbot renewal for metron.cloud

[Service]
Type=oneshot
ExecStart=certbot renew \
  --webroot -w %h/.local/share/metron/certbot-webroot \
  --config-dir %h/.local/share/metron/letsencrypt \
  --work-dir /tmp/certbot \
  --logs-dir /tmp/certbot-logs
ExecStartPost=systemctl --user restart metron-nginx
```

Create the timer unit at `~/.config/systemd/user/certbot-renew.timer`:

```ini
[Unit]
Description=Twice-daily certbot renewal check

[Timer]
OnCalendar=*-*-* 03,15:00:00
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
```

Enable and start the timer:

```bash
systemctl --user daemon-reload
systemctl --user enable --now certbot-renew.timer

# Verify the timer is scheduled
systemctl --user list-timers certbot-renew.timer
```

---

## 8. Build the app image

```bash
cd ~/metron
podman build -t localhost/metron:latest .
```

---

## 9. Migrate data from the existing droplet

Follow these steps when rebuilding from an existing droplet to preserve all database data.

### 9a. Dump the database on the old droplet

SSH into the old Ubuntu droplet and create a dump. Stop the web service first to avoid writes during the dump:

```bash
# Stop the web service on the old droplet
sudo systemctl stop gunicorn
# Dump the database in custom format (compressed, supports parallel restore)
sudo -u postgres pg_dump -Fc metron -f /tmp/metron.dump

# Verify the dump is non-empty
ls -lh /tmp/metron.dump
```

### 9b. Transfer the dump to the new droplet

From your local machine, or directly between droplets:

```bash
# From your local machine
scp old-droplet:/tmp/metron.dump /tmp/metron.dump
scp /tmp/metron.dump new-droplet:/tmp/metron.dump

# Or directly between droplets (run on the old droplet)
scp /tmp/metron.dump metron@<new-droplet-ip>:/tmp/metron.dump
```

### 9c. Restore the database on the new droplet

Start only Postgres first (the web service must not run until data is restored):

```bash
systemctl --user start metron-postgres

# Wait for the first-start initialization to finish. During init the entrypoint
# runs a temporary server on the Unix socket, so pg_isready alone is not enough.
until podman logs metron-postgres 2>&1 | grep -q 'PostgreSQL init process complete'; do sleep 1; done
until podman exec metron-postgres pg_isready -U {db_username} -d metron; do sleep 1; done

# Re-apply the unaccent IMMUTABLE change from migration 0050. pg_dump does not
# save changes to extension members, so without this the *_name_unaccent_trgm_idx
# indexes fail to restore (see "Major version upgrade" below for details).
podman exec metron-postgres psql -U {db_username} -d metron -c "
  CREATE EXTENSION IF NOT EXISTS unaccent;
  CREATE EXTENSION IF NOT EXISTS pg_trgm;
  ALTER FUNCTION unaccent(text) IMMUTABLE;"

# Restore the dump into the running container
podman exec -i metron-postgres pg_restore \
  --username {db_username} \
  --dbname metron \
  --no-owner \
  --role {db_username} \
  --verbose \
  < /tmp/metron.dump

# Remove the dump file once confirmed
rm /tmp/metron.dump
```

If the restore prints errors about existing objects or ownership, those are
typically harmless. Verify the data looks correct before continuing:

```bash
podman exec -it metron-postgres psql -U {db_username} -d metron \
  -c "SELECT COUNT(*) FROM comicsdb_issue;"
```

---

## 10. Start services

Start Redis and the app, then Anubis, then nginx:

```bash
systemctl --user start metron-redis
systemctl --user start metron-web

# Start Anubis (depends on metron-web)
systemctl --user start metron-anubis

# Now start nginx (depends on metron-anubis)
systemctl --user start metron-nginx
```

> **Fresh install only:** if you are not restoring from a dump, run these
> before starting nginx:
> ```bash
> podman exec metron-web python manage.py migrate
> podman exec metron-web python manage.py collectstatic --no-input
> ```
>
> When restoring from an existing droplet the schema and static files are
> already in place — `migrate` is a no-op and static files live on
> DigitalOcean Spaces, so `collectstatic` is only needed if Spaces holds no
> `static/staticfiles.json` manifest yet. If you run it after `metron-web` has
> started, restart `metron-web` afterwards so it reads the new manifest.

The container services start automatically on boot without needing
`systemctl enable` — the `WantedBy=default.target` line in each `.container`
file instructs the Quadlet generator to wire this up at startup.

---

## Pre-cutover testing

You can test the new droplet fully before switching any traffic. Public DNS
keeps pointing at the old droplet throughout; only your local machine sees the
new one.

### Copy the existing TLS certificates from the old droplet

Rather than issuing new certs before the DNS cutover (which requires Let's
Encrypt to reach the new droplet via public DNS), copy the existing valid certs
from the old droplet:

```bash
# Run on the old droplet — archive the letsencrypt directory
sudo tar -czf /tmp/letsencrypt.tar.gz -C /etc letsencrypt

# Transfer to the new droplet
scp /tmp/letsencrypt.tar.gz metron@<new-droplet-ip>:/tmp/

# Run on the new droplet — extract into the user cert directory
tar -xzf /tmp/letsencrypt.tar.gz -C ~/.local/share/metron/letsencrypt \
  --strip-components=1
rm /tmp/letsencrypt.tar.gz
```

### Override DNS on your local machine

Add a temporary entry to your local `/etc/hosts` so your browser resolves the
domain to the new droplet while everyone else still hits the old one:

```bash
# On your local machine
echo '<new-droplet-ip>  metron.cloud www.metron.cloud' | sudo tee -a /etc/hosts
```

Browse to `https://metron.cloud` and verify the site works end-to-end — login,
API, image loading from Spaces, etc. The TLS cert is valid because the domain
still matches.

When testing is complete, remove the hosts override:

```bash
# Remove the line added above
sudo sed -i '/<new-droplet-ip>/d' /etc/hosts
```

Then proceed with the cutover steps below.

---

## Cutover: switching traffic from the old droplet to the new one

The recommended approach is a **DigitalOcean Reserved IP**. Reassigning a
reserved IP between droplets takes effect in seconds with no DNS propagation
delay.

### Reserved IP (~zero downtime)

**Before the maintenance window** (do this days in advance):

1. In the DigitalOcean control panel, go to **Networking → Reserved IPs**.
2. If the old droplet does not already have a reserved IP assigned, create one
   and assign it. This gives you a stable IP that is separate from the
   droplet's own IP.
3. Update your DNS A records to point `metron.cloud` and `www.metron.cloud` at
   the reserved IP (if they don't already).
4. Lower the TTL on those records to 60 seconds so any remaining DNS cache
   clears quickly on cutover day.
5. Complete all setup steps on the new droplet up through section 10, but do
   **not** yet do the final data restore — that happens in the maintenance
   window.

**During the maintenance window:**

```bash
# 1. On the OLD droplet — stop the web service to prevent new writes
sudo systemctl stop gunicorn   # adjust unit name as needed

# 2. On the OLD droplet — take a final database dump
sudo -u postgres pg_dump -Fc metron -f /tmp/metron-final.dump

# 3. Transfer the dump to the new droplet
scp /tmp/metron-final.dump metron@<new-droplet-ip>:/tmp/metron.dump

# 4. On the NEW droplet — restore (postgres must already be running)
podman exec -i metron-postgres pg_restore \
  --username {db_username} \
  --dbname {db_name} \
  --no-owner \
  --role {db_username} \
  --verbose \
  < /tmp/metron.dump
rm /tmp/metron.dump

# 5. On the NEW droplet — start remaining services
systemctl --user start metron-redis metron-web metron-nginx
```

Then in the DigitalOcean control panel, reassign the reserved IP from the old
droplet to the new droplet. Traffic switches immediately.

**Verify** the site is working on the new droplet, then restore the DNS TTL
to a normal value (e.g. 3600) and power off or destroy the old droplet once
satisfied.

---

## Updating the application

```bash
sudo su - metron
cd ~/metron
git pull

# If any .quadlet/* files changed, copy them and reload the daemon
cp ~/metron/.quadlet/* ~/.config/containers/systemd/
systemctl --user daemon-reload

podman build -t localhost/metron:latest .

# Upload static files with the new image BEFORE restarting. Static file names
# carry a content hash, and the app looks them up in the manifest that
# collectstatic writes; a page that uses a file missing from it returns a 500.
podman run --rm --network=host --env-file ~/.config/containers/metron.env \
    localhost/metron:latest python manage.py collectstatic --no-input

systemctl --user restart metron-web metron-anubis

podman exec metron-web python manage.py migrate
```

---

## History cleanup

`django-simple-history` accumulates duplicate history entries over time.
Set up a systemd user timer to clean them up every 30 minutes.

Create the service unit at `~/.config/systemd/user/metron-history-cleanup.service`:

```ini
[Unit]
Description=Clean duplicate django-simple-history entries
After=metron-web.service
Requires=metron-web.service

[Service]
Type=oneshot
ExecStart=podman exec metron-web python manage.py clean_duplicate_history -m 40 --auto
```

Create the timer unit at `~/.config/systemd/user/metron-history-cleanup.timer`:

```ini
[Unit]
Description=Periodic django-simple-history duplicate cleanup

[Timer]
OnCalendar=*-*-* *:00,30:00
Persistent=true

[Install]
WantedBy=timers.target
```

Enable and start the timer:

```bash
systemctl --user daemon-reload
systemctl --user enable --now metron-history-cleanup.timer

# Verify it is scheduled
systemctl --user list-timers metron-history-cleanup.timer
```

---

## Upload cleanup

The image upload widget ([heggra](https://heggra.readthedocs.io/)) uploads a picked file
right away and holds it in private storage (`uploads/heggra/` in Spaces) until its form is
saved. A file from a form that was never saved stays behind. `heggra_cleanup` deletes the
ones older than a day plus an hour, so run it hourly: a daily run would leave files that just
missed the cutoff for close to two days.

Create the service unit at `~/.config/systemd/user/metron-upload-cleanup.service`:

```ini
[Unit]
Description=Delete expired temporary image uploads
After=metron-web.service
Requires=metron-web.service

[Service]
Type=oneshot
ExecStart=podman exec metron-web python manage.py heggra_cleanup
```

Create the timer unit at `~/.config/systemd/user/metron-upload-cleanup.timer`:

```ini
[Unit]
Description=Hourly cleanup of expired temporary image uploads

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
```

Enable and start the timer:

```bash
systemctl --user daemon-reload
systemctl --user enable --now metron-upload-cleanup.timer

# Verify it is scheduled
systemctl --user list-timers metron-upload-cleanup.timer
```

---

## Notification digests

Users can ask for a daily or weekly email listing their unread notifications
(**Notification emails** on their profile). `send_notification_digests` sends the ones that
are due: at most one email per user per day or week, and only when there is something new.
Each notification is emailed once. Run it once a day. A run up to 12 hours early still
counts as a day later, so after a late catch-up run (the timer's `Persistent=true`, after
downtime) the next on-time run still sends. Two runs within 12 hours of each other can't
both send a user's daily digest, and runs that overlap don't send it twice.

It runs whether or not `MODERATION_ENABLED` is on; while it is off, the review system
sends no notifications, so none of them are emailed. Links in the email start with
`SITE_URL` from the environment file (default `https://metron.cloud`); `--base-url`
overrides it for one run. `--dry-run` lists who would get a digest without sending
anything.

Create the service unit at `~/.config/systemd/user/metron-notification-digests.service`:

```ini
[Unit]
Description=Email notification digests
After=metron-web.service
Requires=metron-web.service

[Service]
Type=oneshot
ExecStart=podman exec metron-web python manage.py send_notification_digests
```

Create the timer unit at `~/.config/systemd/user/metron-notification-digests.timer`:

```ini
[Unit]
Description=Daily notification digests

[Timer]
OnCalendar=*-*-* 13:00:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
```

Enable and start the timer:

```bash
systemctl --user daemon-reload
systemctl --user enable --now metron-notification-digests.timer

# Verify it is scheduled
systemctl --user list-timers metron-notification-digests.timer

# Preview who would get a digest now
podman exec metron-web python manage.py send_notification_digests --dry-run
```

### Upgrading from the review digest timer

The command used to be `send_review_digests`, run by `metron-review-digests.timer`. The
old name still works, with a deprecation warning, so an existing timer keeps sending after
the upgrade. Switch to the new units above, then remove the old ones:

```bash
systemctl --user disable --now metron-review-digests.timer
rm ~/.config/systemd/user/metron-review-digests.{service,timer}
systemctl --user daemon-reload
```

`send_review_digests` will be removed in a later release.

---

## OpenCollective donor sync

Metron rewards OpenCollective donors with a temporary elevated API rate limit
(Friend/Backer/Sponsor/Mega Sponsor, based on donation amount). The
`sync_opencollective_donors` management command pulls recent contributions from
OpenCollective and matches donors to Metron accounts by **confirmed** email.
Set up a systemd user timer to run it hourly.

### Initial setup

Add an OpenCollective personal token and the collective's slug to the env file.
The token needs the `email`, `orders`, and `transactions` scopes. Without
`email`, OpenCollective silently returns no donor emails and no donations can be
matched (the command sends a Pushover alert when this happens). Leave the 2FA
bypass option unchecked, since the sync only reads data:

```bash
vi ~/.config/containers/metron.env
# Set OPENCOLLECTIVE_API_KEY and OPENCOLLECTIVE_SLUG
```

Run the command once manually with `--since` to set the initial import cutoff,
so historical donations before that date aren't retroactively processed:

```bash
podman exec metron-web python manage.py sync_opencollective_donors --since YYYY-MM-DD
```

Subsequent runs — including the hourly timer below — automatically resume from
the latest imported donation, so `--since` is only needed for this first run.
Use `--dry-run` alongside it to preview what would happen without writing
anything.

### Automated sync with a systemd timer

Create the service unit at
`~/.config/systemd/user/metron-opencollective-sync.service`:

```ini
[Unit]
Description=Sync OpenCollective donors and grant supporter rate limits
After=metron-web.service
Requires=metron-web.service

[Service]
Type=oneshot
ExecStart=podman exec metron-web python manage.py sync_opencollective_donors
```

Create the timer unit at
`~/.config/systemd/user/metron-opencollective-sync.timer`:

```ini
[Unit]
Description=Hourly OpenCollective donor sync

[Timer]
OnCalendar=hourly
RandomizedDelaySec=5m
Persistent=true

[Install]
WantedBy=timers.target
```

Enable and start the timer:

```bash
systemctl --user daemon-reload
systemctl --user enable --now metron-opencollective-sync.timer

# Verify it is scheduled
systemctl --user list-timers metron-opencollective-sync.timer
```

Test a manual run and check the output:

```bash
systemctl --user start metron-opencollective-sync
journalctl _SYSTEMD_USER_UNIT=metron-opencollective-sync.service -n 20
```

---

## Database backups

Backups are stored in two places: locally on the droplet (`~/backups/`) and in a
dedicated DigitalOcean Spaces bucket. Local copies are retained for 30 days;
Spaces copies are retained for 90 days via a bucket lifecycle rule.

### One-time setup

**1. Install awscli** (S3-compatible, works with DO Spaces):

```bash
pip3 install awscli
```

**2. Create a dedicated backup bucket** in the DigitalOcean control panel
(e.g. `metron-backups`) — keep it separate from the media/static bucket.
Then set a lifecycle expiry rule of 90 days on the bucket.

**3. Add the bucket name to the env file:**

```bash
vi ~/.config/containers/metron.env
# Set DO_BACKUP_BUCKET_NAME=metron-backups (or your chosen name)
```

### Manual backup

Start the backup service rather than running `scripts/backup.sh` directly. The
script needs the variables from `metron.env` (`POSTGRES_*`, `DO_*`), which the
service loads via `EnvironmentFile=` but a login shell does not. Run directly,
it exits with an "unbound variable" error. Starting the service works even when
its timer is stopped:

```bash
systemctl --user start metron-backup
journalctl --user -u metron-backup -n 20
```

### Automated backups with a systemd timer

The backup logic lives in `scripts/backup.sh` in the repo. The service unit
just calls it after loading the env file.

Create the service unit at `~/.config/systemd/user/metron-backup.service`:

```ini
[Unit]
Description=Metron PostgreSQL backup
After=metron-postgres.service

[Service]
Type=oneshot
EnvironmentFile=%h/.config/containers/metron.env
ExecStart=/bin/bash %h/metron/scripts/backup.sh
```

Create the timer unit at `~/.config/systemd/user/metron-backup.timer`:

```ini
[Unit]
Description=Daily Metron database backup

[Timer]
OnCalendar=*-*-* 02:00:00
RandomizedDelaySec=30m
Persistent=true

[Install]
WantedBy=timers.target
```

Enable and start the timer:

```bash
mkdir -p ~/backups
systemctl --user daemon-reload
systemctl --user enable --now metron-backup.timer

# Verify it is scheduled
systemctl --user list-timers metron-backup.timer
```

Test a manual run and verify both local and Spaces copies were created:

```bash
systemctl --user start metron-backup
journalctl _SYSTEMD_USER_UNIT=metron-backup.service -n 20

# Check local copy
ls -lh ~/backups/

# Check Spaces copy (substitute your endpoint and bucket)
AWS_ACCESS_KEY_ID=<key> AWS_SECRET_ACCESS_KEY=<secret> \
  aws s3 ls s3://<DO_BACKUP_BUCKET_NAME>/db/ \
  --endpoint-url <DO_S3_ENDPOINT_URL>
```

### Restoring from a backup

```bash
# Copy the dump into the container (from local or download from Spaces)
podman cp ~/backups/<dump-file> metron-postgres:/tmp/metron.dump

# Stop the web service to prevent writes during restore
systemctl --user stop metron-web

# Restore
podman exec metron-postgres pg_restore \
  --username {db_username} \
  --dbname {db_name} \
  --no-owner \
  --role {db_username} \
  --verbose \
  /tmp/metron.dump

# Clean up and restart
podman exec metron-postgres rm /tmp/metron.dump
systemctl --user start metron-web
```

---

## Upgrading PostgreSQL

### Minor version updates

Minor releases (e.g. 18.1 → 18.7) never change the on-disk format, so updating
is just a pull and restart:

```bash
podman pull docker.io/library/postgres:18
systemctl --user restart metron-postgres
podman exec metron-postgres postgres --version
```

### Major version upgrade (16 → 18)

A new major version uses a different data-directory format, and `postgres:18`
will not start on a volume initialized by 16, so changing the `Image=` tag alone
does not work. The procedure below dumps the database, starts 18 on a **new**
volume, and restores into it. The old volume is left in place as the rollback.
Restoring from a dump also rebuilds every index, which avoids the collation
problems that can come with a newer glibc in the new image.

Two things are different from a normal restore:

1. **The 18 image moved its data directory.** `PGDATA` is now
   `/var/lib/postgresql/18/docker`, and the volume must be mounted at
   `/var/lib/postgresql`, not `/var/lib/postgresql/data`.
2. **The `unaccent` change must be redone before restoring.** Migration
   `0050` runs `ALTER FUNCTION unaccent(text) IMMUTABLE`. `unaccent(text)`
   belongs to the `unaccent` extension, and `pg_dump` does not save changes
   made to extension members. A fresh database therefore gets the stock
   STABLE `unaccent()`, and the five `*_name_unaccent_trgm_idx` indexes fail
   with *"functions in index expression must be marked IMMUTABLE"*. `pg_restore`
   logs the error and keeps going, so the site comes up with slow name
   searches and nothing obviously broken. Step 6 below handles this.

Expect downtime from step 2 until step 9. Rehearse the restore locally against
a production dump first: it shows how long the restore takes and catches problems
before you're working on production. A local `postgres:18` container must also
mount its volume at `/var/lib/postgresql` (e.g. `-v metron-pg18data:/var/lib/postgresql`),
not `/var/lib/postgresql/data` as in the CLAUDE.md setup command, and needs the
step 6 `ALTER FUNCTION` before the restore.

Schedule the window away from the certbot renewal times (03:00 and 15:00, plus
up to an hour). The timer is stopped in step 2 regardless, because its
`ExecStartPost` restarts `metron-nginx`, which pulls in anubis, web and Postgres
through their `Requires=` dependencies.

**1. Record a baseline** to compare against after the restore:

```bash
podman exec metron-postgres psql -U {db_username} -d metron -Atc \
  "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public';"
podman exec metron-postgres psql -U {db_username} -d metron -Atc \
  "SELECT count(*) FROM comicsdb_issue;"
```

**2. Stop everything that writes to the database**, including the timers.
`certbot-renew.timer` doesn't touch the database, but a renewal restarts
`metron-nginx`, which would start the whole stack again mid-upgrade. Likewise,
`metron-upload-cleanup.service` requires `metron-web`, so its timer would start it:

```bash
systemctl --user stop metron-nginx metron-anubis metron-web
systemctl --user stop metron-backup.timer metron-history-cleanup.timer \
    metron-opencollective-sync.timer metron-upload-cleanup.timer certbot-renew.timer
```

**3. Take the final dump.** Run the backup service first so there is also an
off-site copy in Spaces. Use the service, not `bash scripts/backup.sh`: the
script needs the variables from `metron.env`, which only the service loads.

```bash
systemctl --user start metron-backup
journalctl --user -u metron-backup -n 20    # should end with "Backup complete"
podman exec metron-postgres pg_dump -U {db_username} -Fc metron -f /tmp/final.dump
podman cp metron-postgres:/tmp/final.dump ~/backups/metron-pg16-final.dump
```

**4. Stop Postgres 16.** Do not remove its volume (`systemd-metron-postgres`):
it is the rollback.

```bash
systemctl --user stop metron-postgres
```

**5. Point the quadlet at 18 and a new volume.** Create the volume unit:

```bash
printf '[Volume]\n' > ~/.config/containers/systemd/metron-postgres18.volume
```

Then edit `~/.config/containers/systemd/metron-postgres.container` and change
these two lines:

```ini
Image=docker.io/library/postgres:18
Volume=metron-postgres18.volume:/var/lib/postgresql
```

Make the same change in the repo: edit those two lines in
`.quadlet/metron-postgres.container` **and** add `.quadlet/metron-postgres18.volume`
(containing just `[Volume]`). Merge it only when you do the upgrade. Otherwise
the next routine deploy (`cp ~/metron/.quadlet/* ...`) would switch Postgres over
by accident.

```bash
systemctl --user daemon-reload
systemctl --user start metron-postgres     # initializes the empty volume
podman exec metron-postgres postgres --version
```

`systemctl start` returns before the first-start initialization finishes. During
init the entrypoint runs a temporary server on the Unix socket, so `pg_isready`
and the healthcheck report ready too early. Wait for init to complete before
step 6:

```bash
until podman logs metron-postgres 2>&1 | grep -q 'PostgreSQL init process complete'; do sleep 1; done
until podman exec metron-postgres pg_isready -U {db_username} -d metron; do sleep 1; done
```

**6. Prepare the empty database before restoring.** The dump uses
`CREATE EXTENSION IF NOT EXISTS`, so creating the extensions first doesn't
conflict with the restore:

```bash
podman exec metron-postgres psql -U {db_username} -d metron -c "
  CREATE EXTENSION IF NOT EXISTS unaccent;
  CREATE EXTENSION IF NOT EXISTS pg_trgm;
  ALTER FUNCTION unaccent(text) IMMUTABLE;"
```

**7. Restore, then rebuild planner statistics.** A dump does not carry
statistics, and queries will be slow until `ANALYZE` has run. `--jobs` restores
tables and builds indexes in parallel, which shortens the downtime; set it to
about the droplet's CPU count:

```bash
podman cp ~/backups/metron-pg16-final.dump metron-postgres:/tmp/final.dump
podman exec metron-postgres pg_restore \
  --username {db_username} \
  --dbname metron \
  --no-owner \
  --role {db_username} \
  --jobs 4 \
  /tmp/final.dump 2>&1 | tee ~/pg18-restore.log

grep -i error ~/pg18-restore.log            # should print nothing
podman exec metron-postgres vacuumdb -U {db_username} -d metron --analyze-in-stages
podman exec metron-postgres rm /tmp/final.dump
```

**8. Verify** that both counts match the baseline from step 1, and that the
`unaccent` indexes exist:

```bash
podman exec metron-postgres psql -U {db_username} -d metron -Atc \
  "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public';"
podman exec metron-postgres psql -U {db_username} -d metron -Atc \
  "SELECT count(*) FROM comicsdb_issue;"
podman exec metron-postgres psql -U {db_username} -d metron -Atc \
  "SELECT indexname FROM pg_indexes WHERE indexname LIKE '%unaccent_trgm_idx';"
```

**9. Bring the site back** and restart the timers:

```bash
systemctl --user start metron-web metron-anubis metron-nginx
systemctl --user start metron-backup.timer metron-history-cleanup.timer \
    metron-opencollective-sync.timer metron-upload-cleanup.timer certbot-renew.timer
```

Check that the site loads, that a name search with an accented name works
(e.g. "Pokémon"), and that `journalctl --user -u metron-web -n 50` is free of
database errors. Run the backup service once (`systemctl --user start
metron-backup`) to confirm backups work against 18.

**Rollback:** anything written after the cutover is lost, so decide early.
Put the old `Image=` and `Volume=` lines back in
`~/.config/containers/systemd/metron-postgres.container` (`postgres:16`,
`metron-postgres.volume:/var/lib/postgresql/data`), then:

```bash
systemctl --user stop metron-nginx metron-anubis metron-web metron-postgres
systemctl --user daemon-reload
systemctl --user start metron-postgres
systemctl --user start metron-web metron-anubis metron-nginx
systemctl --user start metron-backup.timer metron-history-cleanup.timer \
    metron-opencollective-sync.timer metron-upload-cleanup.timer certbot-renew.timer
```

If the repo `.quadlet/` change was already merged, revert it too. Otherwise the
next deploy switches back to 18.

**Cleanup:** after a week or two without problems, remove the old volume, its
quadlet unit (on the droplet and in the repo's `.quadlet/`, or every deploy
copies it back) and the old image:

```bash
rm ~/.config/containers/systemd/metron-postgres.volume
systemctl --user daemon-reload
podman volume rm systemd-metron-postgres
podman rmi docker.io/library/postgres:16
```

---

## Enable persistent journals

On CentOS, journal logs are not persisted across reboots by default. Run this
once as an admin to enable persistent journaling:

```bash
sudo mkdir -p /var/log/journal
sudo systemd-tmpfiles --create --prefix /var/log/journal
sudo systemctl restart systemd-journald
```

New log entries will be written to persistent storage immediately. Entries from
before this change will not be back-filled.

Note: because the container services run under a linger session, their logs go
to the **system** journal rather than a user-specific journal. Use
`_SYSTEMD_USER_UNIT=` to filter them (see Useful commands below) rather than
`journalctl --user`. The nginx container is an exception — its access and error
logs are written to files in `/var/log/metron-nginx/` (see [Fail2ban](#fail2ban)),
not to the journal.

### Journal size

journald's default cap is 10% of the filesystem, up to 4G. At Metron's log volume
(mostly gunicorn's per-request access log) that only holds about a week. Raise it
so roughly a month is kept:

```bash
sudo mkdir -p /etc/systemd/journald.conf.d
sudo tee /etc/systemd/journald.conf.d/size.conf <<'EOF'
[Journal]
SystemMaxUse=15G
MaxRetentionSec=30day
EOF
sudo systemctl restart systemd-journald
```

Check usage with `journalctl --disk-usage`.

---

## Fail2ban

fail2ban monitors the nginx access log (`/var/log/metron-nginx/access.log`) and
uses firewalld to ban IPs that generate excessive 401 (unauthorized) responses,
along with other abusive behavior.

### Install

```bash
sudo dnf install -y fail2ban conntrack-tools
sudo systemctl enable --now fail2ban
```

### Ban ipset setup

All jails ban through a single firewalld ipset, `f2b-metron`, which is bound to
the drop zone as one source. The drop zone matches before DNAT port
forwarding, so bans work even though 80/443 are forwarded to 8080/8443. Create
it once:

```bash
sudo firewall-cmd --permanent --new-ipset=f2b-metron --type=hash:ip
sudo firewall-cmd --permanent --zone=drop --add-source=ipset:f2b-metron
sudo firewall-cmd --reload
sudo firewall-cmd --zone=drop --list-sources   # should include ipset:f2b-metron
```

> **Warning:** Never ban IPs by adding them as individual drop-zone sources
> (`--zone=drop --add-source=<ip>`), and never ban with `--permanent`. Each zone
> source makes firewalld generate its own rules in several chains. With about
> 140 of them, firewalld 2.4 pegged a CPU core and grew to several GB of memory
> at startup, and every fail2ban "Restore Ban" took ~20 s, which left the site
> unreachable after a reboot. Permanent entries also pile up, because they are
> removed only if fail2ban is running when the ban expires. fail2ban restores
> active bans from its own database, so runtime ipset entries are enough.

Runtime ipset entries are cleared by `firewall-cmd --reload` or a firewalld
restart. Afterwards, run `sudo systemctl restart fail2ban` to re-apply active
bans (this now takes seconds).

**Migrating from the old per-IP action:** if `drop.xml` still has single-IP
sources from the previous action, stop fail2ban and firewalld, remove the
entries, then start firewalld, do the setup above, and start fail2ban:

```bash
sudo systemctl stop fail2ban
sudo systemctl stop firewalld        # if it hangs: sudo systemctl kill -s KILL firewalld
sudo cp -a /etc/firewalld/zones/drop.xml /root/drop.xml.bak.$(date +%F-%H%M)
sudo sed -i -E '/<source address="[0-9.]+"\/>/d' /etc/firewalld/zones/drop.xml
sudo systemctl start firewalld
```

### Deploy filters and jail config

The filter and jail files are stored in the repo under `fail2ban/`:

```bash
# Create the log directory (fail2ban reads from here; container writes here)
sudo mkdir -p /var/log/metron-nginx
sudo chown metron:metron /var/log/metron-nginx

# Rotate the nginx logs daily (keeps 14 days); without this access.log grows unbounded
sudo cp /home/metron/metron/logrotate/metron-nginx /etc/logrotate.d/
sudo logrotate -d /etc/logrotate.d/metron-nginx

# The logs must be owned by metron, or rotation fails (logrotate truncates as metron).
# If `ls -l` shows a numeric owner such as 655460, nginx was told to reopen its
# logs and changed their owner to its worker user. Fix it with:
sudo chown metron:metron /var/log/metron-nginx/*.log

sudo sh -c 'cp /home/metron/metron/fail2ban/action.d/* /etc/fail2ban/action.d/'
sudo sh -c 'cp /home/metron/metron/fail2ban/filter.d/* /etc/fail2ban/filter.d/'
sudo sh -c 'cp /home/metron/metron/fail2ban/jail.d/metron.conf /etc/fail2ban/jail.d/'
sudo systemctl restart fail2ban
```

### Thresholds

| Jail | Trigger | Window | Ban duration |
|---|---|---|---|
| `metron-nginx-499` | 20 client-closed connections | 60 s | 1 hour |
| `metron-nginx-404` | 20 not-found responses | 2 min | 1 hour |
| `metron-nginx-403` | 10 forbidden responses | 5 min | 24 hours |
| `metron-nginx-401` | 10 auth failures | 5 min | 24 hours |
| `metron-nginx-no-ua` | 5 no-user-agent requests | 60 s | 24 hours |
| `metron-nginx-comictagger` | 1 comictagger user-agent request | 60 s | 24 hours |
| `metron-nginx-id-walk` | 15 numeric issue requests answered 302 or 429 | 10 min | 7 days |
| `metron-nginx-detail-flood` | 5 detail-page requests rate-limited (429) by nginx's per-IP `detail` zone | 1 hour | 7 days |
| `metron-nginx-list-flood` | 15 browse-list requests rate-limited (429) by nginx's shared `deep_page` budget | 10 min | 7 days |
| `metron-nginx-anubis-resolve` | 8 successful Anubis challenge passes (scraper starting fresh browser sessions) | 2 hours | 7 days |
| `metron-nginx-h1-load-more` | 3 HTMX load-more requests over HTTP/1.x (refused 403 by nginx) | 1 hour | 7 days |

### Useful fail2ban commands

```bash
# Check status of all jails
sudo fail2ban-client status

# Check a specific jail
sudo fail2ban-client status metron-nginx-404
sudo fail2ban-client status metron-nginx-403
sudo fail2ban-client status metron-nginx-401
sudo fail2ban-client status metron-nginx-no-ua
sudo fail2ban-client status metron-nginx-comictagger
sudo fail2ban-client status metron-nginx-id-walk
sudo fail2ban-client status metron-nginx-detail-flood
sudo fail2ban-client status metron-nginx-h1-load-more
sudo fail2ban-client status metron-nginx-anubis-resolve
sudo fail2ban-client status metron-nginx-list-flood

# Manually ban an IP
sudo fail2ban-client set metron-nginx-401 banip <ip-address>

# Manually unban an IP
sudo fail2ban-client set metron-nginx-401 unbanip <ip-address>

# List every IP currently in the ban ipset (all jails)
sudo firewall-cmd --ipset=f2b-metron --get-entries

# Check firewalld's health (should be near 0% CPU, tens of MB of memory)
top -p $(pgrep -x firewalld)

# Test a filter against the log file
sudo fail2ban-regex /var/log/metron-nginx/access.log \
  /etc/fail2ban/filter.d/metron-nginx-no-ua.conf
sudo fail2ban-regex /var/log/metron-nginx/access.log \
  /etc/fail2ban/filter.d/metron-nginx-comictagger.conf
```

### Manually blocked IP ranges

Some abusive networks are blocked permanently in the firewalld drop zone rather
than relying on fail2ban, because they use rotating IPs that never accumulate
enough hits per address to trigger a jail. Keep this list to a handful of
CIDR ranges: every drop-zone source adds firewalld rules (see the warning in
[Ban ipset setup](#ban-ipset-setup)), so never add single IPs here.

| CIDR | Provider | Reason |
|------|----------|--------|
| `43.130.0.0/16` | Tencent Cloud Computing | Persistent API abuse via rotating IPs |
| `170.106.0.0/16` | Tencent Cloud Computing | Persistent API abuse via rotating IPs |
| `151.240.54.0/24` | GSL Networks | Persistent API abuse via rotating IPs (disabled user account: Cirsten) |

To add a new range:

```bash
firewall-cmd --zone=drop --add-source=<cidr> --permanent
firewall-cmd --reload
```

To list all permanently blocked sources:

```bash
firewall-cmd --zone=drop --list-sources --permanent
```

### Updating filters or jail config

After changing any file under `fail2ban/` in the repo:

```bash
sudo sh -c 'cp /home/metron/metron/fail2ban/action.d/* /etc/fail2ban/action.d/'
sudo sh -c 'cp /home/metron/metron/fail2ban/filter.d/* /etc/fail2ban/filter.d/'
sudo sh -c 'cp /home/metron/metron/fail2ban/jail.d/metron.conf /etc/fail2ban/jail.d/'
sudo systemctl restart fail2ban
```

---

## API observability

The API logs and counts (via Redis) two things per request: which authentication method was used, and which clients are hitting rate limits without backing off. See `api/authentication.py` and `api/client_health.py`.

### Logs

```bash
# Auth-method adoption (INFO) — which method (Basic/Session/Token) each request used
journalctl _SYSTEMD_USER_UNIT=metron-web.service | grep "authenticated via"

# Throttled requests (WARNING) — clients hitting a 429, with a running daily count
journalctl _SYSTEMD_USER_UNIT=metron-web.service | grep "Request throttled"

# Follow both live
journalctl _SYSTEMD_USER_UNIT=metron-web.service -f | grep --line-buffered "authenticated via\|Request throttled"
```

### Redis counters

Counters are keyed per day (`authmethod:<method>:<date>`, `throttled:<scope>:<identity>:<date>`), using the **UTC** date, and expire after ~35 days. Django's cache framework prefixes every key with `:1:` (version 1, empty key prefix) — don't forget it when querying directly, or `KEYS`/`GET` will silently find nothing.

```bash
# Open a redis-cli shell
podman exec -it metron-redis redis-cli

# See what's tracked today (substitute today's UTC date)
127.0.0.1:6379> KEYS *authmethod*
127.0.0.1:6379> KEYS *throttled*
127.0.0.1:6379> GET :1:authmethod:token:2026-07-27
127.0.0.1:6379> GET :1:throttled:burst:user:someuser:2026-07-27
```

Rolling total per auth method across whatever days are still alive:

```bash
podman exec metron-redis sh -c '
for method in basic session token other; do
  total=0
  for key in $(redis-cli --scan --pattern ":1:authmethod:${method}:*"); do
    val=$(redis-cli get "$key")
    total=$((total + val))
  done
  echo "$method: $total"
done
'
```

### Daily cache hit rate (from access logs)

Gunicorn's access log includes `cache=HIT`/`cache=MISS` (the `X-Cache` header
set by `mark_cache_status` in `api/v1_0/views/mixins.py`), so today's hit rate can be
read straight from the log without touching Redis:

```bash
journalctl _SYSTEMD_USER_UNIT=metron-web.service --since today \
  | grep -oP 'cache=\K(HIT|MISS)' \
  | awk '{c[$0]++; t++} END {for (k in c) printf "%s: %d (%.1f%%)\n", k, c[k], 100*c[k]/t}'
```

Swap `--since today` for e.g. `--since "2026-09-10" --until "2026-09-11"` to
check a specific past day. Note this only counts requests that hit a
cacheable endpoint (list/detail views using `mark_cache_status`) — other
requests have no `cache=` field and are excluded by the `grep -oP`.

List endpoints use a short 2-minute TTL (`LIST_CACHE_TTL`) and will almost
always show as MISS, which skews the overall rate. To look at detail-style
endpoints only (`retrieve`, `issue_list`, etc. — anything cached with the
24h `DETAIL_CACHE_TTL`), filter out list requests by path shape: a DRF list
endpoint is always exactly `/api/<resource>/` (2 path segments), while every
detail-ish endpoint has at least one more segment (an id, slug, or action
name):

```bash
journalctl _SYSTEMD_USER_UNIT=metron-web.service --since today \
  | awk -F'"' '
      $7 ~ /cache=(HIT|MISS)/ {
        split($2, req, " ")
        path = req[2]
        sub(/\?.*/, "", path)
        n = split(path, parts, "/")
        segs = 0
        for (i = 1; i <= n; i++) if (parts[i] != "") segs++
        if (segs < 3) next   # /api/<resource>/ -> skip (list endpoint)
        status = $7
        sub(/.*cache=/, "", status)
        c[status]++; t++
      }
      END { for (k in c) printf "%s: %d (%.1f%%)\n", k, c[k], 100*c[k]/t }'
```

(The `-F'"'` split relies on the quoted request/referrer/user-agent fields
in the access-logformat, so `$2` is always the request line and `$7` the
trailing `cache=` field regardless of spaces inside those quoted fields.)

### Response cache audit

The API's Redis-backed response cache (`api/cache.py`) uses two TTLs —
`DETAIL_CACHE_TTL` (24h, self-invalidating on write) and `LIST_CACHE_TTL`
(2min, version-counter based) — that may need tuning once there's real
production traffic to observe. `audit_response_cache` scans the Redis
keyspace and reports key counts and estimated memory per category
(`api:detail:<model>`, `api:list:<model>`, `cachever`, everything else),
plus global hit rate and eviction stats:

```bash
podman exec metron-web python manage.py audit_response_cache
```

Run it right after a deploy that changes the caching feature (the
`api:*`/`cachever:*` categories will be near-empty at that point, serving
as a baseline), then again ~24h later once the detail cache has had a full
TTL window to reach steady state, and optionally once more about a week
out to catch any slow-building trend. Watch `evicted_keys` in particular —
if it's climbing, Redis is evicting under memory pressure before the TTL
ever gets a chance to matter, which means lowering the TTL or adding
memory, not just adjusting based on the other numbers alone.

See `--help` for `--sample-size`/`--scan-count` tuning flags.

### Contacting repeat offenders

`notify_throttled_clients` scans the `throttled:*` counters above for
accounts hitting rate limits without backing off (50+ throttled requests on 3+ separate days
within the last 7, or 100+ in a single day on its own, by default - see `--help` for all
thresholds) and reports candidates
(stdout + a Pushover ping to `PUSHOVER_USER_KEY`, which can be a comma-separated list to
reach multiple admins). It never sends anything on its own:

```bash
# Report only - no emails sent, no state changed
podman exec metron-web python manage.py notify_throttled_clients

# Actually email eligible candidates (email_confirmed accounts only) and record a
# ThrottleNotice so the same account isn't re-emailed within --cooldown-days (default 7)
podman exec metron-web python manage.py notify_throttled_clients --send
```

Sent notices are visible (read-only) in Django admin under API > Throttle notices. There's
no timer wired up for this yet - run it by hand, or add a systemd timer in report-only mode
the same way as `metron-opencollective-sync.timer` above if periodic review is wanted.

The trigger only looks at the trailing `--lookback-days` window (default 7, and since the
cutoff is inclusive it's really an 8-day span), so a spike could otherwise still be inside
that window on a later run and get reported again for the same data. To prevent that, any
Redis day on or before a user's most recent `ThrottleNotice` date is excluded from every
later run for that user - only new throttling after that date can trigger a subsequent
notice. This is what makes it safe to eventually run on a daily (or any) timer without
double-reporting the same spike.

### Escalating to enforcement

Add `--enforce` to escalate instead of sending another plain warning once an account
already has `--enforce-after` prior notices (default 2, so its 3rd notice escalates, its
4th escalates again, and so on for as long as it keeps qualifying):

- If the account has any API tokens (`ApiToken`/knox), they're all revoked.
- Otherwise (no tokens left to revoke), the account is disabled (`is_active=False`) -
  this blocks Basic, Session, and Token auth all at once, so a disabled account drops
  out of future candidate lists on its own.

Like `--send`, `--enforce` gates the actual mutation - pass `--enforce` alone (without
`--send`) to preview what it *would* do for each candidate (revoke tokens vs. disable)
without changing anything:

```bash
# Preview who would be enforced vs. just warned, without sending anything
podman exec metron-web python manage.py notify_throttled_clients --enforce

# Actually warn first-and-second-time offenders, and enforce on the 3rd+
podman exec metron-web python manage.py notify_throttled_clients --send --enforce
```

There's no self-service or automatic re-enable - a disabled account has to be manually
flipped back to `is_active=True` in Django admin after review.

---

## Account observability

Signup and account-activation views log the username and client IP (see
`_client_ip` in `users/views.py`), in the same `(user=..., ip=...)` format used
by the `authenticated via` API auth logs (see `api/authentication.py`). Because
the format is shared, all three log lines can be mined together to spot one IP
behind multiple usernames.

### Finding duplicate accounts by IP

```bash
# IPs that signed up for more than one account
journalctl _SYSTEMD_USER_UNIT=metron-web.service | grep "signed up for an account" \
  | grep -oP 'ip=\K\S+' | sort | uniq -c | sort -rn | awk '$1 > 1'

# IPs seen under more than one username, across signups, activations, and
# authenticated API requests
journalctl _SYSTEMD_USER_UNIT=metron-web.service \
  | grep -E "signed up for an account|activated their account|authenticated via" \
  | grep -oP '\(user=[^,]+, ip=[^)]+\)' \
  | sed -E 's/\(user=([^,]+), ip=([^)]+)\)/\2 \1/' \
  | sort -u \
  | awk '{ users[$1] = users[$1]" "$2 } END { for (ip in users) if (split(users[ip], a, " ") > 1) print ip":"users[ip] }'

# All signup/activation/API-auth log lines for a specific IP
journalctl _SYSTEMD_USER_UNIT=metron-web.service \
  | grep -E "signed up for an account|activated their account|authenticated via" \
  | grep "ip=<ip-address>"
```

---

## Useful commands

```bash
# Check service status
systemctl --user status metron-web

# Follow logs for a service
# Note: on CentOS with linger, user unit logs go to the system journal.
# Use _SYSTEMD_USER_UNIT= rather than journalctl --user
journalctl _SYSTEMD_USER_UNIT=metron-web.service
journalctl _SYSTEMD_USER_UNIT=metron-web.service -f

# nginx access/error logs are files (rotated daily by logrotate), not journal entries
tail -f /var/log/metron-nginx/access.log
tail -f /var/log/metron-nginx/error.log

# Follow logs for all metron services at once
journalctl _SYSTEMD_USER_UNIT=metron-postgres.service \
           _SYSTEMD_USER_UNIT=metron-redis.service \
           _SYSTEMD_USER_UNIT=metron-web.service -f

# View container logs directly via podman
podman logs metron-web
podman logs -f metron-web

# Open a shell in the web container
podman exec -it metron-web bash

# Open a psql shell
podman exec -it metron-postgres psql -U metron -d metron

# Restart nginx to apply config or certificate changes
systemctl --user restart metron-nginx

# Restart Anubis (e.g. after editing anubis/policy.yaml — no hot-reload)
systemctl --user restart metron-anubis

# Restart all services
systemctl --user restart metron-postgres metron-redis metron-web metron-anubis metron-nginx
```

---

## File locations on the droplet

| Path | Purpose |
|---|---|
| `~/metron/` | Cloned repository |
| `~/.config/containers/metron.env` | Secrets / environment variables (mode 0600) |
| `~/.config/containers/systemd/` | Quadlet unit files |
| `~/.local/share/metron/letsencrypt/` | Let's Encrypt certificates |
| `~/.local/share/metron/certbot-webroot/` | ACME challenge webroot |
| `~/metron/anubis/policy.yaml` | Anubis bot-protection policy rules |
| Podman named volumes | Postgres and Redis data (managed by Podman) |
| `/etc/fail2ban/filter.d/` | fail2ban filter definitions |
| `/etc/fail2ban/jail.d/metron.conf` | fail2ban jail configuration |
