# Mack Kirk Metals — public website

Customer-facing marketing site for MK Metals: catalog, guest estimate/order, account.

## Dev

Preferred (with hub + portal + API):

```powershell
.\scripts\dev-full.ps1 -Dev
```

Opens [http://localhost:5175/website/](http://localhost:5175/website/) (Vite proxies API to `:8000`).

Standalone:

```bash
cd website
npm install
npm run dev
```

Ensure website tables exist:

```bash
python scripts/run_create_metals_website_tables.py
python scripts/seed_metals_catalog.py
python scripts/seed_product_metals_permissions.py
```

Metals website accounts are **separate** from Hub customer portal (`portal_hub_users`).
On an existing DB that still shared identities, run once:

```bash
python scripts/separate_metals_portal_auth.py
```

That clears old Metals memberships (re-register on the website) and keeps Hub portal users intact.

### Password reset email (local)

Forgot-password emails link to the Metals website. Set in `.env` when using Vite `-Dev`:

```env
METALS_WEBSITE_PUBLIC_URL=http://localhost:5175/website
```

If unset, the API uses `{PUBLIC_BASE_URL}/website`. SMTP (`SMTP_HOST`, `MAIL_FROM`, etc.) must be configured for emails to send; the API still creates a reset token when SMTP is off.

## Build / serve from Hub API

```bash
cd website && npm run build
```

The FastAPI app serves the built SPA at `/website/` when `website/dist` exists.

### Render / Docker

The root `Dockerfile` builds Hub, portal, and website SPAs and copies `website/dist` into the image. After deploy, open:

`https://mkhub2.onrender.com/website/`

If the Metals auth tables are missing on the shared Postgres, run once against that DB:

```bash
python scripts/separate_metals_portal_auth.py
# or on a fresh DB:
python scripts/run_create_metals_website_tables.py
```

## Brand assets

- `public/assets/brand/mkm-logo.png` — primary logo (header)
- `public/assets/brand/globe.svg` / `globe.png` — favicon

### Home hero media

Served under the site base (`/website/` in production). Paths use `import.meta.env.BASE_URL`.

| File | Role |
|------|------|
| `public/assets/media/hero/MK-Metals-U-Channel.mp4` | Desktop scroll-scrubbed fabrication video (no autoplay/loop/controls) |
| `public/assets/media/hero/hero-poster.jpg` | First frame of the MP4 — loading poster (flat sheet) |
| `public/assets/media/hero/hero-static.jpg` | Folded U-channel still — mobile, reduced motion, or video failure |

Scroll progress is independent of media: first **65%** of the ~**200vh** desktop track maps the full video; the last **35%** holds the final frame. To swap a longer sequence later, replace the MP4 (and re-extract the poster) without changing the hero layout.
