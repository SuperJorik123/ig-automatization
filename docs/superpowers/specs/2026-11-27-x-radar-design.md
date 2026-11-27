# X (Twitter) radar source — design

Date: 2026-11-27 · Status: built; owner approved the plan (option B, 12 min per account, keep all accounts); running live awaits the owner's OK

## Why
Reddit and Telegram often carry clips that are hours or days old. Some sources exist only on
X. The official API costs about 1¢ a request, so the radar reads X the way the website does,
using spare accounts.

## How it reads
- **One search per look:** `(from:a OR from:b …) filter:native_video`, Latest.
  - It's x.com's own GraphQL search (`postListQuery`, persisted id `Za9-aiSxqqLDXUNFg6XuGA`).
  - It runs as one spare account: cookies + the public web bearer + curl_cffi as Chrome.
  - It returns only video tweets, from all watched accounts at once.
  - No X List is needed, so there's nothing to set up on the accounts.
  - X's limit is 50 per 15 minutes; we use about one every 6 minutes in total.
- **Media lookup:** the public embed service gives the thumbnail and duration, with no account.
  - The media id is a snowflake, so it carries the upload date.
  - A video uploaded more than 24 h before the tweet shows **📼 old clip** on the alert.
- **The rest is the existing pipeline:** the AI label gate (`label.py` + `score.passes`), clustering,
  and **📤 Send to bot**, which sends the tweet link so the news bot downloads it logged out.

## When: shifts + a human rhythm per account
- `modules/radar/x_shifts.json`, in Chisinau time:
  - 17:00–05:00: accounts 1 and 2.
  - 05:00–17:00: empty for now. Two more accounts go here: add their names and drop in
    `data/x_cookies_N.txt`.
- **Both accounts on a shift run independently** (owner: option B).
  - **Gaps:** log-normal, averaging 12 minutes (`RADAR_X_MEAN_GAP_M`), clamped 2–40 minutes, never a fixed beat.
  - **Pace:** each account has its own (±15 %), and each shift varies again (±10 %).
  - **Breaks:** 1–2 per shift, 30–60 minutes, at random times.
  - **Shift edges:** start and end ±15 minutes.
  - **Bursts:** a look that finds 3+ new videos means checking every ~3 minutes for 20–40 minutes.
  - **Scrolling:** one extra page, only when everything on the first page was new.
- **Refusal** (401/403/429, locked):
  - That account stops until its shift ends, with no retries, and the group is told.
  - The other account carries on.
  - A re-exported cookie file revives it.

## Approaches considered
1. **A private List per account, read with `ListLatestTweetsTimeline`** — dropped. X's new web app
   no longer exposes that query to logged-out code, and the Lists would have to be built on
   each account by hand.
2. **Search (chosen)** — one request, video-only by filter, nothing to maintain on the accounts.
3. **Turns between accounts (option A)** — the owner chose B, because independent rhythms look
   less mechanical.

## Risks
- X's web app changes the persisted query id now and then. The group gets
  "X has failed 3× …", and the fix is `RADAR_X_SEARCH_ID` in `.env.radar`.
- Both accounts share the VPS's IP. That's acceptable for throwaway accounts; a proxy per
  account is the fix if X links them.
- Volume: about 10 video tweets an hour from 18 accounts means about 120 more AI labels a day.
  `RADAR_AI_MAX_PER_DAY` is 400, so check `/status` after the first day.
