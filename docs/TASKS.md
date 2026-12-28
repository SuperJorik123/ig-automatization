# Tasks

Open work for the project. Newest first. Each task carries enough context to be
picked up cold.

---

## Make the OSINT radar cheaper

**Status:** open. **The radar is STOPPED and `systemctl disable`d on the VPS
(2026-12-28, owner)**. Don't start, enable or restart it until the owner says
otherwise.

### Why

Measured on 2026-12-28. For 23 minutes after the restart the radar was the only
process calling OpenRouter. In that window it made 191 successful calls (6
triage calls, 45 story deep checks and about 140 video labels), and the key's
usage went from $0 to $0.52.

Applied to the call counts from the radar log, that puts a fully working day at
about **$1.70–2.20**, or about **$55–65 a month**. The model is
`google/gemini-3.5-flash-lite`: $0.30 per million tokens in, $2.50 per million
out, and $0.014 per web search.

| Call | How often | ≈ cost per call | ≈ per day |
|---|---|---|---|
| 📰 story deep check | 200/day (the cap is hit every working day) | $0.004, or $0.018 with `:online` search | **~$1.2–1.5** |
| 📰 story triage | every 10 min, ~144/day | $0.003 | ~$0.4 |
| 🎬 video label | 160–450/day | $0.001 | ~$0.2–0.45 |

Stories are about 70 % of the bill, and most of the deep checks are wasted:

- The triage kept **32 of 50** incidents in one round.
- Most kept incidents then scored 45–78 on the deep check, under the
  `RADAR_STORY_MIN` 80 gate.

The radar also burned its whole OpenRouter account twice:

- The old account ran out on 13 Dec; nothing alerted from 13 to 27 Dec.
- The new account was down to $0.05 within an hour of the restart on 28 Dec.

Every failed call was then retried with no backoff: 144 triage failures and
about 180 label failures a day.

### Tasks (rough order of value)

1. **Stop hammering on payment errors.**
   - On a 402 (insufficient credits / in-flight budget), pause every AI call
     for 1 h.
   - Tell the group once, instead of retrying every 10 min.
   - Today the failures can't cost money, but they flood the log and
     double-count the budgets (see 2).
2. **Count only calls that succeeded.**
   - `pipeline._label` and the story loop call `bump_ai` BEFORE the request, so
     failed calls use up the daily caps.
   - On 28 Dec, `story:` reached 198 while most of those calls were 402s.
   - Fix: bump after a successful reply.
3. **Record the real cost.**
   - OpenRouter returns `usage.cost` on every reply. Store it per day (a `cost`
     column next to `ai_calls`, or a key like `cost:<day>`).
   - Show it in `/status`, so the next estimate is a lookup instead of a
     reconstruction from logs.
4. **Make the triage stricter.**
   - Change `story.TRIAGE_PROMPT` to keep only the incidents likely to clear 80,
     not "could be a story".
   - Target: keep ≤ 10–15 % of the incidents it looks at.
   - Measure the hit rate on a replay of the DB before shipping.
5. **Lower the deep-check budget.**
   - `RADAR_STORY_AI_MAX_PER_DAY` 200 → 50 (env-only change, roughly −$1/day).
   - Also add a $ cap per day once task 3 exists.
6. **Cheaper deep checks.**
   - `RADAR_STORY_CHECK_PHOTOS` 3 → 1 (images are most of the input tokens).
   - Cut the source text from 15 × 900 chars to around 8 × 600.
   - Use web search (`:online`, +$0.014 a call) only for an incident that
     already scored ≥ `RADAR_STORY_MIN` without it, not for every
     politics/law/economy pick.
7. **Triage less often, and only when there is something new.**
   - `RADAR_STORY_TRIAGE_S` 600 → 1800.
   - Skip the round when no incident is new or has grown.
8. **No re-check burst on restart.**
   - After the 28 Dec restart, 45 deep checks ran in the first ~2 minutes.
   - Find out why the restart re-qualified so many incidents
     (`story_candidates` / `triage_sources` / `story_checked` after a start),
     and spread or skip those checks.
9. **Cheaper labels.**
   - Group first: `cluster.same_video` by file size before labelling, so a
     copy of a video already in an incident reuses that video's label.
   - Send the thumbnail only when the post text is too thin to judge.
10. **Give the radar its own OpenRouter key with a monthly limit**, so it can
    never drain the credits the news bots depend on (today they share one key
    through `.env.shared`). A side-only `OPENROUTER_API_KEY` in `.env.radar`
    wins over the shared one.

**Target:** under $0.50/day with stories on.

### Before turning it back on

- [ ] Owner's explicit OK.
- [ ] At least tasks 1, 2 and 5 done.
- [ ] Credits on the account, and a limit on the key it uses.
- [ ] `systemctl enable --now radar`.
