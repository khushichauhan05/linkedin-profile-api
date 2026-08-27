# LinkedIn Profile API

A hosted HTTPS API that accepts a **LinkedIn profile URL** and returns most of
the information on the profile page as **structured JSON** — name, headline,
location, about, experience, education, skills, certifications, languages, and
profile/background images.

It works by talking to LinkedIn's own **private "Voyager" API** (the internal
JSON API that `linkedin.com` itself calls in the browser), authenticated with a
backend session cookie. No official/partner API is used.

> ⚠️ **Read the [Known limitations](#known-limitations) first.** Scraping
> LinkedIn is against LinkedIn's Terms of Service and can get the backing
> account restricted. Use a **secondary/throwaway account**, not your primary
> one, and use responsibly and at low volume.

---

## Table of contents
- [How it works (approach)](#how-it-works-approach)
- [Authentication design](#authentication-design)
- [API documentation](#api-documentation)
- [Response schema](#response-schema)
- [Local setup](#local-setup)
- [Getting your LinkedIn cookie](#getting-your-linkedin-cookie)
- [Deploy (public HTTPS)](#deploy-public-https)
- [Security / secrets](#security--secrets)
- [Known limitations](#known-limitations)

---

## How it works (approach)

1. **Input parsing** — The caller passes a profile URL like
   `https://www.linkedin.com/in/some-user/`. We extract the *public identifier*
   (`some-user`) — the vanity slug LinkedIn keys profiles on. (`app/urls.py`)

2. **Reverse-engineered Voyager auth** — LinkedIn's web client authenticates
   every internal request with two cookies:
   - `li_at` — the session token of a logged-in member.
   - `JSESSIONID` — echoed back in a `csrf-token` header; Voyager rejects
     requests where the header and cookie disagree.

   We install those cookies on a `requests.Session`, set
   `csrf-token: <JSESSIONID>` and `x-restli-protocol-version: 2.0.0`, and we can
   now call Voyager exactly like the website does. Where the session *comes
   from* is a small strategy layer with a self-healing fallback — see
   [Authentication design](#authentication-design) below. (`app/linkedin_client.py`)

3. **Data endpoints** — We call the endpoints the profile page itself uses:
   - `GET /voyager/api/identity/profiles/{public_id}/profileView`
     → the aggregate payload with nested `positionView`, `educationView`,
     `skillView`, `certificationView`, `languageView`, and the base profile
     (name, headline, summary, location, industry, profile picture, background).
   - `GET /voyager/api/identity/profiles/{public_id}/skills` → fuller skill list.
   - `GET /voyager/api/identity/profiles/{public_id}/profileContactInfo`
     → contact info when the account has access to it.

4. **Normalization** — The raw Voyager payloads are messy and account/locale
   dependent, so we map them into a clean, stable schema and reconstruct full
   image URLs from LinkedIn's `VectorImage` (`rootUrl` + largest artifact
   segment). Every field access is defensive. (`app/parser.py`, `app/schemas.py`)

5. **Serving** — A small **FastAPI** app exposes `GET /profile?url=...`,
   `/health`, and interactive docs at `/docs`. It's containerized and deploys to
   any HTTPS host. (`app/main.py`, `Dockerfile`)

**Why this approach over a headless browser?** Hitting the JSON API directly is
far faster, lighter, and more stable than driving Selenium/Playwright and
scraping the DOM — and it's what the challenge means by *"reverse engineer the
LinkedIn APIs."* The trade-off is that it depends on the private API shape,
which LinkedIn can change.

---

## Authentication design

The core requirement — *accept **any** profile URL and return that person's full
profile* — dictates the auth strategy, so this is worth making explicit.

### Why not "Sign in with LinkedIn" / the official API?

"Sign in with LinkedIn" is OAuth 2.0 / OpenID Connect — the *sanctioned* API.
It was considered and **rejected**, for two independent reasons:

1. **Scope.** An OAuth access token only grants the **logged-in user's own**
   basic fields (`/v2/userinfo` → name, picture, email, and only what the app is
   approved for). There is **no scope** that lets you pass an arbitrary profile
   URL and read a stranger's experience/education/skills. LinkedIn intentionally
   does not expose third-party profiles through OAuth.
2. **Mandate.** The challenge is explicitly *"reverse engineer LinkedIn APIs."*
   OAuth is the official API — using it would be the opposite of the task, and
   it structurally cannot return arbitrary profiles anyway.

The only credential that can view an arbitrary profile is a **logged-in member
session** — i.e. impersonating exactly what a normal logged-in human sees when
they open that URL. That is the private-Voyager path this project takes, and the
same approach every product in this space (Proxycurl, PhantomBuster) relies on.

### The only remaining choice: how to hold the member session

Fetching is decoupled from *where the session comes from*. Two auth sources are
supported, and providing both makes the deployment **self-healing**:

| Source | Config | Behaviour |
|--------|--------|-----------|
| **Cookie** | `LINKEDIN_LI_AT` | Installed directly. Fast, but expires (~months) and needs manual refresh. |
| **Login** | `LINKEDIN_EMAIL` + `LINKEDIN_PASSWORD` | Reverse-engineered credential POST to LinkedIn's own `/uas/authenticate` JSON endpoint (the same call the web login makes) to **mint a fresh `li_at`**. |

**Resolution / self-heal policy** (`app/linkedin_client.py`):

```
authenticate():
    if LINKEDIN_LI_AT      -> install cookie session      (fast path)
    elif email + password  -> login() -> fresh li_at      (login path)
    else                   -> AuthError (nothing configured)

_get(path):                # every Voyager call goes through here
    on HTTP 401/403 and credentials present:
        login() -> mint fresh li_at -> retry the call once   (self-heal)
```

So with `LINKEDIN_EMAIL`/`PASSWORD` set, an expired cookie **repairs itself** on
the next request instead of returning an error — which is what keeps the hosted
API working days later without manual intervention.

> **Caveat (documented, not hidden):** programmatic logins from datacenter IPs
> (Render, etc.) can trigger a security challenge (CAPTCHA / 2FA / email
> verification), in which case login returns a non-`PASS` result. The robust
> production setup is therefore **cookie + credentials together**: the cookie
> carries normal traffic, and login is the best-effort auto-refresh. See
> [Known limitations](#known-limitations).

### Hosting reality: datacenter IPs need a residential proxy

LinkedIn actively blocks **datacenter/cloud IP ranges** — from a host like
Render, both a replayed cookie and a fresh login commonly get a **403 challenge**
even when the same credentials work fine from a normal (residential) connection.
This is not a bug in the client; it's LinkedIn's anti-automation on server IPs,
and it's why every hosted scraper (PhantomBuster included) runs through
residential proxies.

Set **`PROXY_URL`** (`http://user:pass@host:port`, from a residential proxy
provider) and the client routes all LinkedIn traffic through it, so LinkedIn
sees a residential IP instead of the datacenter. Leave it blank to go direct
(fine for local runs from a normal connection). This is the piece that makes the
hosted deployment actually return data.

---

## API documentation

Base URL: your deployed host, e.g. `https://linkedin-profile-api.onrender.com`

### `GET /profile`
Fetch a profile as structured JSON.

| Query param | Required | Description |
|-------------|----------|-------------|
| `url`       | yes      | Full LinkedIn profile URL, or a bare public id. |

**Auth (optional):** if the server sets an `API_KEY`, send header
`X-API-Key: <key>`. If not set, the endpoint is open.

**Example**
```bash
curl "https://YOUR-HOST/profile?url=https://www.linkedin.com/in/some-user/" \
  -H "X-API-Key: your-key-if-configured"
```

**Status codes**

| Code | Meaning |
|------|---------|
| 200  | Success. |
| 401  | Missing/invalid `X-API-Key` (only when `API_KEY` is configured). |
| 404  | Profile not found. |
| 422  | The `url` is not a valid LinkedIn profile URL. |
| 429  | LinkedIn rate-limited the backend session. |
| 502  | LinkedIn auth failed (cookie expired/checkpoint) or upstream error. |

### `GET /health`
Returns service status and whether the backing LinkedIn session is currently
valid. Never returns secret values (config is masked).

### `GET /docs`
Interactive Swagger UI (auto-generated by FastAPI).

---

## Response schema

```jsonc
{
  "ok": true,
  "source": "linkedin-voyager",
  "input_url": "https://www.linkedin.com/in/some-user/",
  "profile": {
    "public_id": "some-user",
    "profile_url": "https://www.linkedin.com/in/some-user/",
    "first_name": "Some",
    "last_name": "User",
    "full_name": "Some User",
    "headline": "AI Engineer",
    "location": "Bengaluru, Karnataka, India",
    "country": "India",
    "industry": "Software Development",
    "about": "Short bio / summary text ...",
    "connections": null,
    "images": {
      "profile_picture": "https://media.licdn.com/dms/image/.../400/pic.jpg",
      "background_image": "https://media.licdn.com/dms/image/.../bg.jpg"
    },
    "experience": [
      {
        "title": "AI Engineer",
        "company": "Acme",
        "company_linkedin_url": "https://www.linkedin.com/company/12345",
        "employment_type": "Full-time",
        "location": "Remote",
        "description": "Built RAG systems.",
        "date_range": { "start": "2023-06", "end": null }
      }
    ],
    "education": [
      {
        "school": "IIT",
        "degree": "B.Tech",
        "field_of_study": "Computer Science",
        "description": null,
        "date_range": { "start": "2019", "end": "2023" }
      }
    ],
    "skills": ["Python", "PyTorch", "FastAPI"],
    "certifications": [
      { "name": "AWS ML", "authority": "Amazon", "license_number": null,
        "url": "https://...", "date_range": { "start": null, "end": null } }
    ],
    "languages": [ { "name": "English", "proficiency": "NATIVE_OR_BILINGUAL" } ]
  }
}
```

Any field that LinkedIn doesn't expose for a given profile comes back `null` or
as an empty list — the shape is always the same.

---

## Local setup

Requirements: Python 3.11+ (tested on 3.12).

```bash
git clone https://github.com/<you>/linkedin-profile-api.git
cd linkedin-profile-api

python -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate

pip install -r requirements.txt

cp .env.example .env         # then edit .env and paste your li_at cookie
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs and try `GET /profile`.

Run the offline tests (no network / no credentials needed):
```bash
pip install pytest
python -m pytest -q
```

### Docker
```bash
docker build -t linkedin-profile-api .
docker run -p 8000:8000 --env-file .env linkedin-profile-api
```

---

## Getting your LinkedIn credentials

You must configure **one** of the two auth sources (or both — see
[Authentication design](#authentication-design)). Use a **dedicated throwaway
account**, never your primary one.

### Option A — session cookie (`LINKEDIN_LI_AT`)

1. Log in to **linkedin.com** in Chrome (secondary account).
2. Open DevTools (**F12**) → **Application** tab → **Storage → Cookies →
   `https://www.linkedin.com`**.
3. Copy the **Value** of the cookie named **`li_at`** → this is `LINKEDIN_LI_AT`.
4. *(Optional, more reliable)* copy the **`JSESSIONID`** value (looks like
   `ajax:1234567890123456789`) → `LINKEDIN_JSESSIONID`. If skipped, the app
   fetches a fresh one automatically.

### Option B — account login (`LINKEDIN_EMAIL` + `LINKEDIN_PASSWORD`)

Set the account's email and password. The app logs in itself and refreshes the
session automatically when it expires (self-healing). No manual cookie handling.

### Recommended: both

Set the cookie **and** the login. Normal traffic uses the cookie; when it
expires, login mints a fresh one on the next request with zero downtime. This is
what keeps a hosted demo working days after deploy. (Caveat: logins from
datacenter IPs can hit a security challenge — see
[Known limitations](#known-limitations).)

Put these in `.env` locally, or in your host's secret env vars in production.
`/health` reports whether the backing session is currently valid.

---

## Deploy (public HTTPS)

This repo includes a `Dockerfile` (works anywhere) and a `render.yaml`
blueprint. **Render** is the quickest free HTTPS path:

1. Push this repo to a **public GitHub repo**.
2. On [Render](https://render.com): **New + → Blueprint** → select the repo.
   Render reads `render.yaml` and builds the Docker image.
3. In the service's **Environment** tab, add secret env vars (provide the
   cookie, the login, or both — see [Authentication design](#authentication-design)):
   - `LINKEDIN_LI_AT` = your cookie value
   - `LINKEDIN_JSESSIONID` = *(optional)*
   - `LINKEDIN_EMAIL` / `LINKEDIN_PASSWORD` = *(enables self-healing session)*
   - `PROXY_URL` = *(residential proxy — usually required so LinkedIn doesn't
     403 the datacenter IP; see [Authentication design](#authentication-design))*
   - `API_KEY` = *(optional, to lock down your endpoint)*
4. Deploy. You get `https://<name>.onrender.com`. Verify with
   `GET /health` then `GET /profile?url=...`.

The same image runs on **Railway**, **Fly.io**, **Google Cloud Run**, etc. —
just set the same env vars and expose `$PORT`.

---

## Security / secrets

- **No secrets in the repo.** `.env` is git-ignored; only `.env.example`
  (placeholders) is committed. Real cookies live only in host env vars.
- Optional `API_KEY` gates the `/profile` endpoint so your deployment isn't an
  open public scraper.
- `/health` masks all secret values (reports "set (N chars)", never the value).

---

## Known limitations

- **ToS / account risk.** Automated access violates LinkedIn's User Agreement.
  The backing account can be rate-limited, checkpointed, or banned. Use a
  disposable account and keep volume low. This project is for the take-home
  exercise / educational use.
- **Private API can change.** Voyager is undocumented and LinkedIn changes it
  without notice; endpoints or field names may shift and require updates.
- **Cookie lifecycle.** `li_at` expires (typically weeks–months, and on logout /
  password change). With `LINKEDIN_EMAIL`/`PASSWORD` configured the session
  self-heals on the next request; with only a cookie, refresh it manually.
- **Login challenges.** The username/password path posts to LinkedIn's
  `/uas/authenticate`. From datacenter IPs (cloud hosts) LinkedIn often responds
  with a security challenge (CAPTCHA / 2FA / email verification), so automatic
  login is best-effort, not guaranteed. A valid `li_at` cookie always works and
  is the recommended primary credential; login is the auto-refresh fallback.
  This is inherent to reverse-engineering LinkedIn — no auth-free path exists,
  because all profile data sits behind a member login (which is *why* the
  official "Sign in with LinkedIn"/OAuth API can't satisfy this challenge; see
  [Authentication design](#authentication-design)).
- **Visibility scope.** You only see what the backing account can see. Some
  fields (full contact info, some connections, out-of-network details) may be
  restricted or absent depending on the relationship and the target's privacy
  settings.
- **Rate limits.** LinkedIn throttles aggressively; expect 429s under load.
  There is no proxy rotation here by design (that's cat-and-mouse evasion and
  out of scope).
- **`connections` count** is not populated by the `profileView` endpoint in all
  cases and may be `null`.
- **Not affiliated with LinkedIn.** "LinkedIn" is a trademark of its owner.
```
