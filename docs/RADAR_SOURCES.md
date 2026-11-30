# Radar sources — who actually posts (checked 2026-11-30)

Rule (owner, 2026-11-30): a source that hasn't posted for **more than 3 days**
isn't worth listening to. Re-check any time, at no cost (it reads the radar's
own DB, no requests):

    ENV_FILE=.env.radar .venv/bin/python -m modules.radar --activity      # 72 h
    ENV_FILE=.env.radar .venv/bin/python -m modules.radar --activity 48   # stricter

## Telegram — needs checking: are the channels really posting?

The listening account (@vicebax) was joined to all 22 channels and the radar
logged "listening to 22 channel(s)" on every start, yet **seven delivered not a
single post in 8.5 days**. Their public pages (`t.me/s/<handle>`) show why:
they stopped posting on Telegram long ago (the accounts moved to X etc.).
Removed from `modules/radar/channels.json`:

| Channel | Last public post on Telegram |
| --- | --- |
| BNONews | ~9 months ago |
| spectatorindex | ~4.7 years ago |
| OsintUpdates | ~16 months ago |
| OsintTv | ~6 months ago |
| AuroraIntel | ~18 months ago |
| TimesofIsrael | ~11 months ago |
| IranIntl_En | ~3 years ago |

The listening account is still a MEMBER of them (leaving is harmless but was
not done); the radar just doesn't listen any more.

Still to check by hand:

- **war_monitor** — last post 78 h ago (3.3 days), 14 posts in 4 days: it posts
  in bursts. Kept for now; drop it if `--activity` keeps flagging it.
- **MiddleEastNow_Breaking** — its public page shows a post 16 h ago, but the
  radar's newest from it is 47 h old. Either that post was something the
  listener doesn't receive (an edit, a re-post) or updates from this channel
  are being missed. Worth watching: if `--activity` keeps showing it silent
  while `t.me/s/MiddleEastNow_Breaking` shows new posts, the listener is
  missing its updates (restarting `radar` refreshes the channel list).
- Any channel that later shows "never" in `--activity`: open
  `https://t.me/s/<handle>` — no new posts there means drop it; new posts there
  means the listening account isn't receiving it (re-run `--join`, restart).

## Reddit — all 13 subs active, nothing removed

Latest post of any kind (Arctic Shift, 2026-11-30 06:50 Chisinau): every sub
within 25 h — PublicFreakout 0.4 h, CrazyFuckingVideos 0.8 h, TikTokCringe
1.9 h, nextfuckinglevel 2 h, instant_regret 2.1 h, Damnthatsinteresting 2.7 h,
Whatcouldgowrong 3.8 h, IdiotsInCars 3.9 h, WeatherGifs 5.5 h,
CatastrophicFailure 7.9 h, ActualPublicFreakouts 10.9 h,
iamatotalpieceofshit 16.9 h, PoliceChases 24.9 h.

`iamatotalpieceofshit` has **no** item in the radar DB in 7 days — the sub
posts, but none of its posts were videos that reached the radar. Since
2026-11-30 image / gallery / link posts count too (📰 stories), so it should
start showing; check `--activity` in a few days.

Side note: Arctic Shift answers `422 "Timeout. Maybe slow down a bit"` for a
few subs on most polls (seen all morning in the radar log). Those subs are
skipped for that poll and read on the next — not a source problem.

## X — not enough data yet, nothing removed

X has been watched only since 2026-11-27, only during shifts (17:00-05:00
Chisinau, ~12 h a day), and until today only for VIDEO tweets — 2.5 days of
half-days, under the 3-day rule. With no video tweet in that time:

- **disclosetv**, **TheRabbitHole84**, **PeterSweden7**, **WarMonitors**

Not removed: they may post text or photos (which the radar only collects since
2026-11-30, `filter:media`). A direct check wasn't possible — X's public
timeline embed refuses (429), and at 06:46 the spare accounts were off shift
(their search came back empty even for MarioNawfal). **Re-check on
2026-12-03** with `--activity`: an account still "never" / SILENT after 3+
days of `filter:media` is dropped from `modules/radar/x_accounts.json`.

Low but alive: RadioGenoa (62 h), LeftismForU (57 h, 1 post), BNONews (34 h, 1
post), nicksortor (32 h).

## News websites (new, 📰 stories)

15 RSS feeds in `modules/radar/news_sites.json`, each tested 2026-11-30
(parses, fresh articles): foxnews, cbsnews, nbcnews, abcnews, nypost, thehill,
politico, cnbc, guardian_us, bbc_world, tmz, pagesix, variety, techcrunch,
sciencedaily. Refused feed readers: apnews (403), people (404), usatoday
(402). NPR and Axios were too slow (nothing in the last 6 h) for "latest".
