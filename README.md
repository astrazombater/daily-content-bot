# Daily content bot

Once a day: fetch real items, pick one unused topic, write posts with Gemini, publish,
and commit `history.json` so the topic is never repeated.

## What each platform really allows (checked December 2026)

| Platform | What the bot does | Cost and limits |
|---|---|---|
| Instagram | Publishes automatically | Free. Needs a Business or Creator account and a public repo |
| Pinterest | Publishes automatically | Free. Trial access Pins are visible only to you; public Pins need Standard access |
| Reddit | Publishes only with an already approved app | New public API requests closed 31 Oct 2026; public access ends March 2027 |
| X (Twitter) | Off unless you opt in | Paid: about $0.015 per post ($0.20 with a link). The bot posts no link |
| Quora | Draft in a GitHub Issue | No public posting API |
| Bluesky (added) | Publishes automatically | Free, five-minute setup |

Anything not configured arrives as a ready-to-paste draft in a GitHub Issue.

## Setup checklist

1. Create a **public** GitHub repository (default branch `main`) and upload every file,
   keeping the folders. `.github/workflows/daily_pipeline.yml` must be at exactly that path.
2. Repo **Settings > Actions > General > Workflow permissions**: choose *Read and write*.
   Check that **Issues** are enabled under Settings > General.
3. Get a Gemini key at https://aistudio.google.com/apikey (no card needed).
4. Add secrets under **Settings > Secrets and variables > Actions > Secrets**.

### Secrets

| Secret name | Where it comes from | Needed for |
|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio | Everything (required) |
| `BLUESKY_HANDLE` | e.g. `yourname.bsky.social` | Bluesky |
| `BLUESKY_APP_PASSWORD` | Bluesky Settings > Privacy and security > App passwords | Bluesky |
| `IG_USER_ID` | Meta app dashboard (account ID shown beside the token) | Instagram |
| `IG_ACCESS_TOKEN` | Meta app > Instagram API with Instagram Login > Generate token | Instagram |
| `PINTEREST_BOARD_ID` | ID of your board (`GET /v5/boards`) | Pinterest |
| `PINTEREST_APP_ID`, `PINTEREST_APP_SECRET`, `PINTEREST_REFRESH_TOKEN` | developers.pinterest.com, OAuth flow with `boards:read,pins:read,pins:write` | Pinterest (self-renewing) |
| `PINTEREST_ACCESS_TOKEN` | Same site; short-lived alternative to the three above | Pinterest (testing) |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USERNAME`, `REDDIT_PASSWORD` | Your existing approved "script" app | Reddit |
| `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET` | console.x.com, app with Read and write, paid credits | X |
| `GH_PAT` | Fine-grained token, this repo only, **Secrets: read and write** | Saving renewed Instagram/Pinterest tokens |

Do not create a secret named `GITHUB_TOKEN`; GitHub supplies it.

### Optional variables (same page, **Variables** tab)

| Variable | Example | Effect |
|---|---|---|
| `PLATFORMS` | `bluesky,instagram,quora` | Only these (default: all six) |
| `REDDIT_SUBREDDIT` | `mysubreddit` | Default is your own profile. Follow each community's bot rules |
| `X_ALLOW_PAID` | `true` | Allows paid X posting |
| `PINTEREST_API_BASE` | `https://api-sandbox.pinterest.com/v5` | Trial-access testing; token must come from the same host |
| `SOURCES` | `nasa,who,arxiv_ai` | Limit data sources (names are in `analyzer.py`) |
| `GEMINI_MODELS` | `gemini-3.5-flash-lite` | Replace models if Google retires one |
| `IG_API_VERSION` | `v26.0` | Meta API version |

### Platform notes
- **Instagram:** switch the account to Professional, create an app at
  developers.facebook.com, add yourself as a tester and accept the invite. Tokens last
  60 days; the bot refreshes them, and `GH_PAT` lets it save a changed token.
- **Reddit:** if you have an app created before the closure, register it at
  developers.reddit.com/app-registration **before 12 January 2027**. No app: leave the
  Reddit secrets empty and use the drafts. Password login fails with 2FA enabled.
- **GH_PAT** expires too. Note its expiry date.

## First test run
1. Add `GEMINI_API_KEY` only.
2. **Actions > Daily content pipeline > Run workflow**, leave *dry_run* ticked.
3. When it finishes, download the **preview** artifact: `content.json` and `card.jpg`.
   Compare the text with the source link.
4. Add one platform (Bluesky is easiest), set `PLATFORMS=bluesky`, run with *dry_run* unticked.
5. Confirm the post and the new `history.json` commit. Then add other platforms.

The schedule is 04:17 UTC (09:17 Pakistan time). GitHub may start scheduled runs late.

## Behaviour to know
- One topic per day. To post a second time, tick *force*.
- A write that times out is never retried, to avoid double posts. It is logged as
  `unknown: check account`.
- A failed platform marks the run red (GitHub emails you); the others still publish.
- "Anomaly" ranking uses earthquake magnitude, wildfire size, Hacker News points and
  WHO outbreak notices. Recently used niches are pushed down.
- The number check catches invented figures, not every possible AI mistake. Read your
  posts for the first couple of weeks.
- Gemini's free tier may use prompts to improve Google products. Only public data is sent.
- Follow each source's terms; every post credits its source.

## Run locally
    pip install -r requirements.txt
    python -m unittest discover -s tests
    GEMINI_API_KEY=... DRY_RUN=true python main.py
