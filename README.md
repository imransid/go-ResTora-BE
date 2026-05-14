# GoRestora

A complete restaurant POS system. Two codebases working together as one product.

| Codebase                       | Stack                                     | Role                                                                                |
| ------------------------------ | ----------------------------------------- | ----------------------------------------------------------------------------------- |
| **POS** (Electron desktop app) | Next.js 16 + React 19 + Electron + SQLite | The cashier's app. Runs on Mac/Windows in each restaurant. **Fully offline-first.** |
| **Backend** (Django server)    | Django 5.2 + DRF 3.17 + Postgres 16       | Central server. Receives synced orders, issues API tokens, holds the kill switch.   |

The POS commits every order to local SQLite first, then mirrors to the backend in the background. **If the network is down, the cashier doesn't notice** — orders pile up locally and drain automatically when the network returns.

---

## Table of contents

1. [Architecture at a glance](#1-architecture-at-a-glance)
2. [Quick start](#2-quick-start)
3. [Day-to-day operations](#3-day-to-day-operations)
   - [3.1 Issue a token for a new merchant](#31-issue-a-token-for-a-new-merchant)
   - [3.2 Lock a terminal (kill switch)](#32-lock-a-terminal-kill-switch)
   - [3.3 Unlock a terminal](#33-unlock-a-terminal)
   - [3.4 View synced data](#34-view-synced-data)
4. [How sync works](#4-how-sync-works)
5. [How the lock works](#5-how-the-lock-works)
6. [Configuration](#6-configuration)
7. [Deployment to production](#7-deployment-to-production)
8. [Troubleshooting](#8-troubleshooting)
9. [Codebase tour](#9-codebase-tour)
10. [API reference](#10-api-reference)
11. [Default credentials & demo data](#11-default-credentials--demo-data)

---

## 1. Architecture at a glance

```
   ┌─────────────────────── RESTAURANT (offline-tolerant) ───────────────────────┐
   │                                                                              │
   │     ┌─ Electron app ──────────────────────────────────────────────────┐     │
   │     │                                                                  │     │
   │     │   Renderer (React)                Main process (Node)            │     │
   │     │   ─────────────────               ─────────────────              │     │
   │     │                                                                  │     │
   │     │   POS page  ──► IPC ──►  ┌─ better-sqlite3 ─────┐               │     │
   │     │   (cashier)              │  - orders             │               │     │
   │     │                          │  - order_items        │               │     │
   │     │   Sync badge ◄── IPC ◄── │  - order_payments     │               │     │
   │     │                          │  - sync_outbox  ─────┐│               │     │
   │     │                          └──────────────────────┘│               │     │
   │     │                                                  ▼               │     │
   │     │                                          ┌─ sync worker ────┐   │     │
   │     │                                          │  - debounce 1.5s │   │     │
   │     │                                          │  - heartbeat 60s │   │     │
   │     │                                          │  - backoff+jitter│   │     │
   │     │                                          │  - net.request   │   │     │
   │     │                                          └──────────────────┘   │     │
   │     │                                                  │               │     │
   │     └──────────────────────────────────────────────────┼──────────────┘     │
   └──────────────────────────────────────────────────────── │ ──────────────────┘
                                                             │
                                                  POST /api/sync/batch
                                                  Authorization: Bearer gor_…
                                                             │
                                                             ▼
   ┌────────────────────── CLOUD (always-on, single source) ─────────────────────┐
   │                                                                              │
   │     Django + DRF                                                             │
   │     ──────────────                                                           │
   │                                                                              │
   │     /api/sync/batch         ◄── orders, payments, refunds                   │
   │     /api/terminal/status/   ◄── boot-time lock check                        │
   │                                                                              │
   │     /staff/tokens/issue/    ──► admin issues API tokens                     │
   │     /staff/terminals/       ──► admin locks / unlocks terminals             │
   │                                                                              │
   │     /admin/                 ──► standard Django admin (orders, users, …)    │
   │     /api/docs/              ──► interactive Swagger UI                      │
   │                                                                              │
   │     Postgres                                                                 │
   │     ────────                                                                 │
   │     - companies / restaurants / terminals (3-level tenant tree)             │
   │     - orders / order_items / order_payments                                 │
   │     - sync_logs (append-only audit trail)                                   │
   │                                                                              │
   └──────────────────────────────────────────────────────────────────────────────┘
```

**Three independent lock-detection layers**, all triggering the same client-side wipe:

| Layer     | When it fires               | Catches                            |
| --------- | --------------------------- | ---------------------------------- |
| Boot ping | 3.5s after the POS launches | Lock applied while app was offline |
| Sync 403  | Every batch POST            | Lock applied during active use     |
| Auth 401  | Every authenticated request | Token revoked or terminal deleted  |

---

## 2. Quick start

### Prerequisites

- **Node.js** 22+ and Yarn (or npm)
- **Python** 3.12+ (we tested with 3.14)
- **Postgres** 16 (or use SQLite for local dev — change `DATABASES` in `settings.py`)

### 2.1 Start the backend

```bash
cd gorestora-backend

# Create a virtualenv
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Configure the database. Either:
#   - Edit gorestora/settings.py to use SQLite (uncomment the sqlite3 block), OR
#   - Create the postgres DB and set DATABASE_URL in .env
echo "DEBUG=True
SECRET_KEY=dev-only-change-me-in-prod
DATABASE_URL=postgres://postgres:postgres@localhost:5432/gorestora
ALLOWED_HOSTS=localhost,127.0.0.1" > .env

# Initialize the database
python manage.py migrate

# Create a superuser so you can log into /staff/* and /admin/
python manage.py createsuperuser

# Run the dev server
python manage.py runserver
```

You can now visit:

| URL                                         | What's there                                 |
| ------------------------------------------- | -------------------------------------------- |
| `http://127.0.0.1:8000/staff/tokens/issue/` | Issue an API token for a new merchant        |
| `http://127.0.0.1:8000/staff/terminals/`    | See all terminals, lock or unlock them       |
| `http://127.0.0.1:8000/admin/`              | Standard Django admin (orders, users, etc.)  |
| `http://127.0.0.1:8000/api/docs/`           | Interactive Swagger UI for all API endpoints |
| `http://127.0.0.1:8000/api/redoc/`          | Read-friendly version of the same docs       |

### 2.2 Start the POS

```bash
cd 'restaurant 2'      # or wherever you unzipped the POS

# Install dependencies
yarn install

# Rebuild the native SQLite binary for your platform
yarn electron:rebuild

# Run the desktop app in dev mode
yarn electron:dev
```

The app opens. Log in as `admin@demo.com` / `Pass@1234` (or any of the demo users from the login screen). At this point the POS is fully usable **offline** — no API token needed for that. Sync starts working once you paste a token.

### 2.3 Connect the POS to your backend

1. In the running POS, click **Settings** → **Sync** (cloud icon ☁️ in the sidebar).
2. The page shows one input field: **API key**.
3. To get a key: open `http://127.0.0.1:8000/staff/tokens/issue/` in your browser (see [§3.1](#31-issue-a-token-for-a-new-merchant)).
4. Paste the `gor_…` token into the API key field. **Don't click anywhere** — it auto-saves 600ms after you stop typing. A "Saved ✓" pulse confirms.
5. Within 2 seconds, the badge in the top bar goes amber ("Syncing…") then green ("Up to date").
6. Open `http://127.0.0.1:8000/admin/sync/order/` in your browser — your test orders are there.

That's the whole loop. Everything else in this README is operational detail.

---

## 3. Day-to-day operations

### 3.1 Issue a token for a new merchant

**One URL does this**: [`http://127.0.0.1:8000/staff/tokens/issue/`](http://127.0.0.1:8000/staff/tokens/issue/)

You need to be logged in as a Django superuser (the page is `@staff_member_required` — if you're not logged in, it redirects you to `/admin/login/`).

The form has three sections:

```
┌─ COMPANY ─────────────────────────────────────────────┐
│ Existing company:        [ ▾ — or create new — ]      │
│ … or new company name:   [                       ]    │
└───────────────────────────────────────────────────────┘
┌─ RESTAURANT ──────────────────────────────────────────┐
│ Existing restaurant:     [ ▾ — or create new — ]      │
│ … or new restaurant name:[                       ]    │
└───────────────────────────────────────────────────────┘
┌─ TERMINAL ────────────────────────────────────────────┐
│ Terminal name (required):[ Front counter         ]    │
└───────────────────────────────────────────────────────┘
                              [  Issue token  ]
```

Three usage patterns:

#### A. Brand new merchant (new company, new restaurant, new terminal)

| Field               | Value              |
| ------------------- | ------------------ |
| Existing company    | _(leave blank)_    |
| New company name    | `Marina Cafe Corp` |
| Existing restaurant | _(leave blank)_    |
| New restaurant name | `Marina Downtown`  |
| Terminal name       | `Front counter`    |

Click **Issue token**. The system atomically creates the Company → Restaurant → Terminal chain and shows you the success page.

#### B. New terminal at an existing restaurant

| Field               | Value                                         |
| ------------------- | --------------------------------------------- |
| Existing company    | `Marina Cafe Corp` _(pick from dropdown)_     |
| Existing restaurant | `Marina Cafe Corp · Marina Downtown` _(pick)_ |
| Terminal name       | `Bar terminal`                                |

Existing Company and Restaurant are reused; only a new Terminal is created.

#### C. New restaurant at an existing company

| Field               | Value                       |
| ------------------- | --------------------------- |
| Existing company    | `Marina Cafe Corp` _(pick)_ |
| New restaurant name | `Marina Airport`            |
| Terminal name       | `Kiosk 1`                   |

A new Restaurant is created under the existing Company.

#### The success page

After "Issue token", you land on `http://127.0.0.1:8000/staff/tokens/issued/`:

```
✓ Token issued

⚠ Copy this token NOW. You will not see it again — only the hash is stored.

Company:     Marina Cafe Corp
Restaurant:  Marina Downtown
Terminal:    Front counter
Terminal ID: 8f3a2b1c-...

API token
┌──────────────────────────────────────────────────────────────────────┐
│ gor_KdSx_pUfPgZ7b8ulh3Dx9RO-rSEktb93qCcVhgFIZ1E                      │
└──────────────────────────────────────────────────────────────────────┘
                            [ Copy to clipboard ]

← Issue another · View all terminals
```

**Click "Copy to clipboard" immediately.** The plaintext token is gone the moment you leave this page — the database only has a SHA-256 hash. If you lose the token, you have to issue a new one (the old terminal row is replaced).

Paste the token into the POS app: **Settings → Sync → API key**.

#### What "company / restaurant / terminal" mean

We use a 3-level tenant tree because real businesses look like this:

```
Company  ─ "Marina Cafe Corp"          ← who pays you
    │
    ├── Restaurant ─ "Marina Downtown"  ← physical location
    │       ├── Terminal ─ "Front counter"  ← one POS device
    │       └── Terminal ─ "Bar terminal"
    │
    └── Restaurant ─ "Marina Airport"
            └── Terminal ─ "Kiosk 1"
```

You bill the Company once. Each Restaurant is one branch. Each Terminal is one Mac/iPad running the POS. Tokens are per-terminal so a stolen iPad's token can be revoked without affecting the rest of the chain.

### 3.2 Lock a terminal (kill switch)

**One URL**: [`http://127.0.0.1:8000/staff/terminals/`](http://127.0.0.1:8000/staff/terminals/)

The page lists every terminal across every company:

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Terminals                                                                │
│ [+ Issue a new token]                                                    │
│                                                                          │
│ Company           Restaurant       Terminal      Status     Action       │
│ ────────────────────────────────────────────────────────────────────     │
│ Marina Cafe Corp  Marina Downtown  Front counter ● Active   Lock (wipe)  │
│ Marina Cafe Corp  Marina Downtown  Bar terminal  ● Active   Lock (wipe)  │
│ Marina Cafe Corp  Marina Airport   Kiosk 1       ● Active   Lock (wipe)  │
│ Demo Café Corp    The Demo Café    Front Counter ● Active   Lock (wipe)  │
└──────────────────────────────────────────────────────────────────────────┘
```

To kill a terminal:

1. **Click "Lock (wipe)"** on the row you want to disable.

2. **Confirmation page** asks for a reason:

   ```
   Lock terminal — are you sure?

   ⚠ This is destructive. The next time this POS tries to sync (or boots), it will:
     - Refuse to operate (login screen shows LOCKED)
     - Wipe its local SQLite database
     - Any orders queued but not yet synced will be lost

   Company:     Marina Cafe Corp
   Restaurant:  Marina Downtown
   Terminal:    Front counter

   Reason: [ Subscription expired                    ]
           [ Yes, lock this terminal ]   [ Cancel ]
   ```

   The reason is shown to the merchant on their LOCKED screen. **Make it informative** — "Subscription expired", "Unpaid invoice #4521", "Suspended pending fraud investigation". They'll see this and contact you.

3. **Click "Yes, lock this terminal"** → row updates to:

   ```
   Status: 🔒 LOCKED
           Subscription expired
   Action: Unlock
   ```

4. **On the merchant's Mac, within ~3.5 seconds**: the sync worker hits its next batch (or the 60s heartbeat fires), gets a `403 {locked: true, reason: "..."}` from the server, calls `applyLock()` internally. The Mac then:
   - Stops the sync worker
   - Writes `~/Library/Application Support/gorestora/LOCKED.json` (the lock marker)
   - Deletes `~/Library/Application Support/gorestora/gorestora.db` and WAL/SHM sidecars
   - Relaunches itself into the LOCKED screen (dark red gradient, italic serif "Terminal locked.", your reason in a bordered box)

   The merchant can quit the app, reopen it, even reinstall the DMG — **the lock marker survives** because it lives in userData, not application files. Only you (the admin) can let them back in.

#### Three equivalent ways to lock — pick whichever

| Where                 | URL                                                                  | When to use                                                          |
| --------------------- | -------------------------------------------------------------------- | -------------------------------------------------------------------- |
| **Staff page**        | `/staff/terminals/` → click "Lock (wipe)"                            | **Default**. Has the reason field and confirmation page.             |
| Django admin (single) | `/admin/tenants/terminal/<id>/change/` → check "Is locked" → Save    | When you're already editing the terminal record                      |
| Django admin (bulk)   | `/admin/tenants/terminal/` → select rows → "🔒 Lock selected" action | Locking many terminals at once (e.g. entire company at end of trial) |

All three flip `Terminal.is_locked = True` on the server. The POS doesn't care which path you used.

### 3.3 Unlock a terminal

Server side: trivial.

1. Open `http://127.0.0.1:8000/staff/terminals/`
2. Find the row, click **Unlock** — `is_locked` flips back to False.

Client side: requires manual intervention because we **fail closed**.

3. On the merchant's Mac, manually delete the marker file:

   **macOS:**

   ```bash
   rm "$HOME/Library/Application Support/gorestora/LOCKED.json"
   ```

   **Windows:**

   ```cmd
   del "%APPDATA%\gorestora\LOCKED.json"
   ```

   **Linux:**

   ```bash
   rm "$HOME/.config/gorestora/LOCKED.json"
   ```

4. Relaunch the GoRestora app. It boots into the normal login screen.

#### Why doesn't unlock auto-restore the app?

Fail-closed safety. If we auto-detected "I'm not locked anymore" the moment the server said so, a transient network success during a lock dispute could undo your lock. By requiring manual marker removal, we make undoing a lock an **explicit physical action** — exactly what you want for the difference between "merchant got back in legitimately" and "merchant exploited a network glitch."

The merchant's local data was wiped at lock time. After unlock + relaunch, they start with an empty SQLite. Orders that had already synced before the lock are still on the server (`/admin/sync/order/`).

### 3.4 View synced data

The standard Django admin shows everything that's reached the server:

| URL                          | Shows                                                                    |
| ---------------------------- | ------------------------------------------------------------------------ |
| `/admin/sync/order/`         | Every Order ever synced. Click into one to see line items + payments.    |
| `/admin/sync/synclog/`       | Append-only audit log: every sync attempt, success or fail               |
| `/admin/tenants/terminal/`   | Terminals with `is_locked` / `is_active` / `last_seen_at` fields visible |
| `/admin/tenants/company/`    | Companies — disabling one cascades-disables all its terminals            |
| `/admin/tenants/restaurant/` | Restaurants                                                              |

`last_seen_at` on Terminal is bumped on every successful sync. It's the easiest way to spot a dead terminal: anything >10 minutes old is offline.

---

## 4. How sync works

The cornerstone is the **outbox pattern**: every order mutation writes both the order row and a "send this to the server" row in the same SQLite transaction. The cashier's perceived latency is just the local INSERT (sub-millisecond). The HTTP POST happens later, in a separate code path, in the Electron main process.

```
  ┌── Cashier clicks "Pay & Close" ─────────────────────────┐
  │                                                          │
  │  Renderer  ──► IPC ──► main process                     │
  │                            │                             │
  │                            ▼                             │
  │                   BEGIN TRANSACTION                      │
  │                     INSERT INTO orders                   │
  │                     INSERT INTO order_items              │
  │                     INSERT INTO order_payments           │
  │                     INSERT INTO sync_outbox  ◄── the key │
  │                   COMMIT                                 │
  │                            │                             │
  │  Renderer ◄── IPC reply ◄──┘   ← cashier returns here    │
  │  (sub-millisecond)                                       │
  │                                                          │
  │  Asynchronously, ~1.5s later, in the sync worker:        │
  │     net.request POST /api/sync/batch                     │
  │       └─► server upserts by (terminal, entity_id)        │
  │       └─► returns syncedIds + rejected                   │
  │     UPDATE sync_outbox SET synced_at = NOW()             │
  │           WHERE id IN syncedIds                          │
  └──────────────────────────────────────────────────────────┘
```

### Properties the design guarantees

| Property                            | Mechanism                                                                                                            |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| **Cashier never blocks on network** | HTTP happens in the main process, not the renderer. IPC returns the moment SQLite commits.                           |
| **Coalesced bursts**                | 5 orders in 10s → 1 HTTP batch. Sync worker debounces 1.5s after each mutation.                                      |
| **Survives outages**                | Outbox piles up locally. When network returns, browser `online` event triggers immediate drain.                      |
| **Backoff under failure**           | Exponential with jitter: 1s, 2s, 4s, 8s, 16s, 32s, 64s, 128s, 256s, then capped at 5 min.                            |
| **No duplicates on retry**          | Server upserts by `entity_id`. Same `id` resyncing yields one Order row.                                             |
| **Per-item failure isolation**      | Each batch item is its own transaction server-side. One bad row doesn't fail the rest.                               |
| **No renderer polling**             | Status pushed main→renderer via `webContents.send`. Renderer subscribes once.                                        |
| **Old rows pruned**                 | Once per hour, acked rows >30 days old get DELETEd. Outbox stays small forever.                                      |
| **Web build = zero cost**           | If `window.gorestora.sync` is absent (web build), the SyncProvider sits in 'web' state and the badge renders `null`. |

### Failure modes

| What happens            | What the user sees                                                                              |
| ----------------------- | ----------------------------------------------------------------------------------------------- |
| Network drops mid-batch | Status badge goes red briefly, then amber, then green when reconnected. Orders pile up.         |
| Server is 500ing        | Worker backs off, eventually retries. Badge shows "Retrying in 64s · 5 attempts".               |
| One bad row in a batch  | Server returns `rejected: [{id, reason}]`. POS marks that one with 1hr backoff, syncs the rest. |
| Token wrong/missing     | Worker shows "Awaiting key" disabled state. No retries. No noise.                               |
| Terminal locked (403)   | Worker stops, app wipes and relaunches into LOCKED screen.                                      |

---

## 5. How the lock works

Three independent detection layers all converge on the same client-side wipe-and-relaunch.

### Layer 1 — Boot ping (catches "offline at lock time")

When the POS launches, after the renderer is alive (3.5 seconds), the sync worker calls `GET /api/terminal/status/`:

```
{
  "locked": false,
  "reason": "",
  "lockedAt": "",
  "company": "Marina Cafe Corp",
  "restaurant": "Marina Downtown",
  "terminal": "Front counter"
}
```

If `locked: true`, the kill switch fires.

This layer catches the case where the admin locked the terminal while the Mac was off or offline. As soon as the merchant launches the app and gets network, it self-destructs.

### Layer 2 — Sync response 403 (catches "locked during use")

Every batch POST to `/api/sync/batch` is checked. If the server responds:

```
HTTP/1.1 403 Forbidden
Content-Type: application/json

{
  "locked": true,
  "reason": "Subscription expired",
  "lockedAt": "2026-05-14T09:00:00Z"
}
```

The worker stops, calls the `onLocked` callback, kill switch fires.

This layer catches the case where the admin locked the terminal mid-Friday-night-rush. The next batch attempt (within seconds) triggers the wipe.

### Layer 3 — Auth 401 (catches "token revoked")

`find_by_token` in `tenants/models.py` excludes locked terminals. Any authenticated request from a locked terminal returns 401 instead of running the view body. The POS treats 401 identically to 403-locked.

This is the _third_ line of defense: even if layers 1 and 2 had a bug, the auth layer alone would kill the terminal.

### The wipe-and-relaunch sequence

```
applyLock({ reason, source })  // in electron/lock.cjs
  │
  ├─ 1. Write LOCKED.json marker to userData/
  │     { lockedAt, reason, source }
  │     ← survives DB wipes, reinstalls, crashes
  │
  ├─ 2. Delete gorestora.db (+ WAL/SHM sidecars)
  │     ← unsynced orders are gone forever (intentional)
  │
  ├─ 3. app.relaunch()
  │     ← Electron schedules a fresh launch after the current process exits
  │
  └─ 4. app.exit(0)
        ← current process terminates immediately, even mid-render
```

On the next boot, `electron/main.cjs` checks for the LOCKED.json marker **before opening any normal window**. If present, it loads `electron/locked.html` instead — a static page with the lock icon, reason, and instructions to contact the administrator. No DB init, no IPC registration, no sync worker. The app is a single page with no escape hatch.

### Why does the lock survive reinstall?

The marker file lives at:

- macOS: `~/Library/Application Support/gorestora/LOCKED.json`
- Windows: `%APPDATA%\gorestora\LOCKED.json`
- Linux: `~/.config/gorestora/LOCKED.json`

This is **outside the app bundle**, in `app.getPath('userData')`. A normal DMG reinstall replaces `/Applications/GoRestora.app` but leaves userData intact. Even if the merchant moves the app to a different Mac with the same user, the marker file moves with them (if they migrated).

### Recovery (unlock)

See [§3.3 Unlock a terminal](#33-unlock-a-terminal) — server unlock + manual marker deletion.

---

## 6. Configuration

### POS — `electron/sync-worker.cjs`

Open `electron/sync-worker.cjs` and the configurable values are at the top:

```js
// Line ~44 — CHANGE THIS for production
const SYNC_ENDPOINT = "http://127.0.0.1:8000/api/sync/batch";

// Lines ~50-58 — these are hard-coded knobs; users can't change them via UI
const FIXED_CONFIG = {
  enabled: true, // always on; only API key gates the worker
  endpoint: SYNC_ENDPOINT,
  batchSize: 50, // max rows per POST
  heartbeatMs: 60_000, // 60s safety-net cadence
  kickDebounceMs: 1500, // 1.5s coalesce window after a mutation
  timeoutMs: 20_000, // 20s per-request timeout
};
```

To deploy against a production server, change exactly one line — `SYNC_ENDPOINT` — then rebuild:

```bash
yarn electron:dist:mac      # produces release/*.dmg
yarn electron:dist:win      # produces release/*.exe
```

The `/api/terminal/status/` URL is derived from `SYNC_ENDPOINT` by replacing `/sync/batch` with `/terminal/status/`, so you don't need to set it separately.

### POS — user-editable settings

Only the **API key** is editable from inside the app (Settings → Sync). Everything else is locked in code for safety — a merchant can't break sync by fat-fingering a timeout or pointing the app at a different server.

### Backend — `gorestora-backend/.env`

```ini
DEBUG=True                                    # off in production
SECRET_KEY=long-random-string-keep-secret     # generate with: python -c "import secrets; print(secrets.token_urlsafe(50))"
DATABASE_URL=postgres://user:pass@host:5432/gorestora
ALLOWED_HOSTS=localhost,127.0.0.1,api.yourdomain.com
```

### Backend — `gorestora/settings.py`

There's a SQLite fallback block in `settings.py` that overrides the env-based DATABASES — search for the second `DATABASES = {` and remove it before deploying to production. For local dev SQLite is fine; for production use Postgres.

### Default service charge (2 BDT)

The 2 BDT default service charge is configured in `electron/db.cjs` (`SCHEMA` constant) and applied to every order created. In the POS Settings → Charges page, this charge is **locked**: the cashier sees a 🔒 icon instead of edit/delete buttons, and the "Default" toggle is disabled. This prevents accidental changes that would break pricing on every order.

To change the default amount, edit the seed data in `electron/seed-data.cjs` and ship a new version of the app.

---

## 7. Deployment to production

### Backend

The Django server can deploy to any standard Python host. We've tested Render and Fly.io. Minimum recipe:

```bash
# 1. Production .env on the server
DEBUG=False
SECRET_KEY=<a real long secret>
DATABASE_URL=<postgres url>
ALLOWED_HOSTS=api.yourdomain.com

# 2. Collect static files
python manage.py collectstatic --noinput

# 3. Run migrations
python manage.py migrate

# 4. Create your admin user
python manage.py createsuperuser

# 5. Serve via gunicorn or uvicorn (NOT manage.py runserver)
gunicorn gorestora.wsgi:application --bind 0.0.0.0:8000 --workers 4
```

Put nginx (or your platform's load balancer) in front with TLS. Then in the POS:

1. Edit `electron/sync-worker.cjs` line 44 → `https://api.yourdomain.com/api/sync/batch`
2. `yarn electron:dist:mac` → distribute the DMG
3. Merchants install → paste their token → sync starts working

### POS — code signing for Mac

By default we skip code signing for unsigned dev builds (see `mac.identity: null` in `package.json`'s `build` block). For production:

1. Get a Developer ID Application certificate from Apple
2. Set `mac.identity` to your cert's CN, or set the `CSC_LINK` / `CSC_KEY_PASSWORD` env vars
3. Rebuild

For Windows, set up an EV code signing certificate similarly.

### POS — GitHub Actions

There's a `.github/workflows/build.yml` that builds Mac, Windows, and Linux artifacts on push. Configure it with secrets for code signing and you've got CI/CD.

---

## 8. Troubleshooting

### "I locked the terminal but the merchant's POS is still working"

- Check `last_seen_at` on `/staff/terminals/`. If it's >5 minutes ago, the Mac is offline. The lock will apply the moment they reconnect (next batch attempt OR the next 60s heartbeat OR the next app boot — whichever happens first).
- If they're online and the lock isn't firing, check the merchant's Mac Console.app for `[lock]` log lines. Common cause: the POS hasn't been restarted since you deployed a build that pre-dates the lock feature. Push the new build.

### "Merchant reinstalled the app and got back in"

- The lock marker should survive in userData. If reinstalling unlocked them, the installer wiped that folder. On macOS this only happens if someone manually deleted `~/Library/Application Support/gorestora/` — the DMG installer doesn't touch it. Lock them again and tell them not to delete that folder.

### "Sync says 'Awaiting key' even though I pasted a key"

- Open the merchant's Mac → `~/Library/Application Support/gorestora/sync-config.json`. It should contain `{"apiKey": "gor_..."}`. If it's missing or empty, the auto-save didn't fire. Have them re-paste; the "Saved ✓" pulse must appear.
- Try `cat` on the file and confirm the token starts with `gor_` (40-ish chars). If it has whitespace or a "Bearer " prefix, that's the problem — re-issue a clean token.

### "Sync stuck at 'Retrying in 256s'"

- The worker hit several consecutive failures and is in backoff. To force a retry now: open Settings → Sync → click the **↻ Sync now** button. It bypasses the backoff timer.
- Check `/admin/tenants/terminal/` — what's `last_seen_at`? If it's recent, the POS is reaching the server; the issue is probably a 4xx server-side. Check server logs.

### "Server logs show 401 Unauthorized on every batch"

- The token has been revoked or the terminal deleted. Re-issue a token at `/staff/tokens/issue/` and paste the new one into the POS.
- Note: a 401 from `/api/terminal/status/` or `/api/sync/batch` is **also a lock signal** — the POS will wipe itself on the next boot ping. If you didn't mean to revoke the token, re-issue immediately.

### "Tests fail with `AttributeError: 'Terminal' object has no attribute 'is_authenticated'`"

This was a real bug we hit during development. `tenants/models.py` Terminal class must define:

```python
@property
def is_authenticated(self): return True

@property
def is_anonymous(self): return False
```

DRF's `IsAuthenticated` permission calls these properties. Django's User model has them by default; our custom Terminal model has to opt in.

### "Swagger UI shows TemplateDoesNotExist: drf_spectacular/swagger_ui.html"

Check `gorestora/settings.py` → `INSTALLED_APPS`. Both must be present:

```python
"drf_spectacular",          # ships the templates
"drf_spectacular_sidecar",  # ships the JS/CSS assets
```

Easy to add only the sidecar by accident.

### "How do I see what's pending sync from a terminal that's offline?"

You can't directly. The pending orders are in the merchant's local SQLite — until they reconnect, only they can see them. Once they reconnect, you'll see them appear in `/admin/sync/order/` in batches.

If you're worried about data loss on a locked terminal: yes, **anything unsynced at lock time is lost**. That's intentional. If you need to recover data from a delinquent merchant before locking them, sync everything first (they have to be online and cooperative), THEN lock.

---

## 9. Codebase tour

### POS — `restaurant 2/`

```
electron/
  main.cjs             ← Electron entry. Boot lock-check, IPC handlers, window creation.
  preload.cjs          ← contextBridge — exposes window.gorestora.{auth,food,orders,kv,sync}
  db.cjs               ← SQLite layer. SCHEMA, migrations, all CRUD, outbox helpers.
  sync-worker.cjs      ← The sync worker. Debounce, backoff, lock detection, status events.
  lock.cjs             ← The kill switch helper. Read marker, applyLock(), clearLock().
  locked.html          ← Static LOCKED screen — no JS framework, plain HTML/CSS.
  seed-data.cjs        ← Demo data inserted on first boot.

src/
  app/                 ← Next.js App Router pages
    login/             ← Editorial two-column login
    dashboard/         ← Dashboard layout + child routes
      pos/             ← The POS itself
      orders/          ← Order history
      kitchen/         ← Kitchen Display System
      reports/         ← 10+ business reports
      settings/        ← System settings
        sync/          ← Sync config page (one input: API key)
        charges/       ← Service charges, default 2 BDT is locked

  components/
    DashboardLayout.tsx        ← Sidebar + top bar + sync badge
    SyncStatusBadge.tsx        ← The small pill in the top bar
    ...

  lib/
    sync-context.tsx           ← React context + useSyncStatus() hook
    pos-context.tsx            ← POS state across pages
    api.ts                     ← All IPC calls, with web-build fallbacks
    ...

  types/
    electron.d.ts              ← TypeScript types for window.gorestora

next.config.ts          ← Per-target config (NEXT_BUILD_TARGET=desktop|web)
package.json            ← Scripts: electron:dev, electron:dist:mac, etc.
```

### Backend — `gorestora-backend/`

```
gorestora/
  settings.py          ← Django settings, DRF config, SPECTACULAR_SETTINGS
  urls.py              ← Root URL conf: /admin/, /api/sync/, /api/terminal/status/, /staff/*

tenants/
  models.py            ← Company, Restaurant, Terminal (3-level tree)
  admin.py             ← Django admin registrations + bulk lock action
  admin_views.py       ← Staff-only HTML pages (issue_token, lock_terminal, ...)
  api_views.py         ← /api/terminal/status/ endpoint
  urls.py              ← /staff/* and /api/terminal/* routes
  templates/tenants/   ← issue_token.html, terminals_list.html, ...
  management/commands/
    issue_terminal.py  ← CLI version of the token-issuance flow

sync/
  models.py            ← Order, OrderItem, OrderPayment, SyncLog
  serializers.py       ← OrderPayloadSerializer, SyncBatchSerializer
  views.py             ← SyncBatchView — the /api/sync/batch endpoint
  urls.py              ← Mounts batch on /api/sync/batch
  admin.py             ← Order admin with inline items + payments
  tests.py             ← 8 tests, full lock-flow coverage

accounts/
  authentication.py    ← TerminalTokenAuthentication (Bearer gor_...)
  schema.py            ← drf-spectacular extension for the auth scheme
  apps.py              ← Imports schema on app ready

manage.py
requirements.txt
.env                   ← DEBUG, SECRET_KEY, DATABASE_URL, ALLOWED_HOSTS
```

---

## 10. API reference

### Authentication

Every request to `/api/*` (except `/api/schema/` and `/api/docs/`) needs:

```
Authorization: Bearer gor_<token>
```

The token maps to one Terminal. The server returns 401 if the token is missing, invalid, or attached to a locked/inactive terminal.

### `POST /api/sync/batch`

Push a batch of mutations from a POS terminal. See [§10.2 Wire format](#102-wire-format) below.

### `GET /api/terminal/status/`

Boot-time lock check. The POS calls this 3.5s after launch.

**Response (200):**

```json
{
  "locked": false,
  "reason": "",
  "lockedAt": "",
  "company": "Marina Cafe Corp",
  "restaurant": "Marina Downtown",
  "terminal": "Front counter"
}
```

When locked:

```json
{
  "locked": true,
  "reason": "Subscription expired",
  "lockedAt": "2026-05-14T09:00:00Z",
  "company": "Marina Cafe Corp",
  "restaurant": "Marina Downtown",
  "terminal": "Front counter"
}
```

A **401** response is also a lock signal — token revoked is equivalent to locked.

### `GET /api/schema/`

Raw OpenAPI 3.0 schema (YAML by default; add `?format=json` for JSON). Feed into `openapi-generator` to generate client SDKs in any language.

### `GET /api/docs/`

Interactive Swagger UI rendering the same schema. Click **Authorize**, paste a `gor_…` token (no "Bearer " prefix — Swagger adds it), then "Try it out" on any endpoint.

### `GET /api/redoc/`

Read-friendly version of the same docs. Better for sharing with backend devs who want to scan the spec without trying it.

### 10.2 Wire format

The POS posts batches of mutations in this shape:

```http
POST /api/sync/batch HTTP/1.1
Authorization: Bearer gor_KdSx_pUfPgZ7b8ulh3Dx9RO-rSEktb93qCcVhgFIZ1E
Content-Type: application/json

{
  "items": [
    {
      "id": 42,
      "entity": "order",
      "entity_id": "ord_lqz9j1_a3f",
      "operation": "create",
      "payload": {
        "id": "ord_lqz9j1_a3f",
        "status": "PAID",
        "currency": "BDT",
        "orderType": "DINE_IN",
        "tableNumber": "5",
        "subtotal": "350.00",
        "totalAmount": "352.00",
        "appServiceCharge": "2",
        "appServiceChargeLabel": "Service Charge",
        "paidAmount": "352.00",
        "dueAmount": "0",
        "items": [
          { "foodId": "f1", "foodName": "Burger", "unitPrice": "150", "quantity": 1, "lineTotal": "150" },
          { "foodId": "f2", "foodName": "Mojito", "unitPrice": "100", "quantity": 2, "lineTotal": "200" }
        ],
        "payments": [
          { "method": "Cash", "amount": "352.00", "at": "2026-05-12T10:30:00Z" }
        ],
        "createdAt": "2026-05-12T10:25:00Z",
        "updatedAt": "2026-05-12T10:30:00Z"
      },
      "created_at": "2026-05-12T10:30:00Z"
    }
  ]
}
```

Server response (200):

```json
{
  "syncedIds": [42, 43, 44],
  "rejected": [
    { "id": 45, "reason": "invalid payload: items field is required." }
  ]
}
```

- `syncedIds` — outbox IDs accepted. The POS marks these as synced.
- `rejected` — outbox IDs the server refused. The POS uses a 1-hour backoff for these (long delay because bad data won't fix itself).

If the terminal is locked, the server returns 403 instead:

```json
{
  "locked": true,
  "reason": "Subscription expired",
  "lockedAt": "2026-05-14T09:00:00Z"
}
```

### Server-side guarantees

| Guarantee                      | Mechanism                                                                                      |
| ------------------------------ | ---------------------------------------------------------------------------------------------- |
| **Idempotent retries**         | `update_or_create(terminal=..., entity_id=...)` — same `entity_id` always upserts the same row |
| **Per-item failure isolation** | Each item is its own `transaction.atomic()`. Bad row → rejected; rest succeed.                 |
| **Append-only audit trail**    | `SyncLog` table is INSERT-only; never updated or deleted.                                      |
| **Cascade lock**               | If Company.is_active=False, all its Restaurants and Terminals also stop authenticating.        |
| **Active-chain check**         | `find_by_token` filters `is_active=True` and `is_locked=False` at all three tenant levels.     |

---

## 11. Default credentials & demo data

After fresh install of the POS, login screen accepts:

| Email               | Password    | Role                   |
| ------------------- | ----------- | ---------------------- |
| `admin@demo.com`    | `Pass@1234` | Admin (full access)    |
| `staff@demo.com`    | `Pass@1234` | Staff (POS only)       |
| `waiter@demo.com`   | `Pass@1234` | Waiter (table service) |
| `delivery@demo.com` | `Pass@1234` | Delivery driver        |

The Django backend creates no users automatically. Run `python manage.py createsuperuser` once after migration.

Demo data — food items, modifiers, payment methods, a default 2 BDT service charge — is seeded into SQLite the first time the Electron app launches (`electron/seed-data.cjs`).

---

## Need anything else?

- The Swagger UI at `/api/docs/` is the live source of truth for every API endpoint.
- The Django admin at `/admin/` shows every row of every table.
- The `/staff/tokens/issue/` and `/staff/terminals/` pages are designed to be the only URLs you need bookmarked for day-to-day merchant management.

Built with care. Don't break the cashier's flow.
