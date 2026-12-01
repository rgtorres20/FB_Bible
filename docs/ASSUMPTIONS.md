# Assumptions — Aug 22 2026

A review of everything built on Aug 21–22, looking for the places where a
number was **chosen rather than measured**, or a rule was **interpreted
rather than asked**. Owner request: *"show where things may have not been
thought out right, where you made assumptions I may want to know."*

[GAP_REVIEW.md](GAP_REVIEW.md) is the list of things known to be *wrong*.
This page is different: everything below currently *works*. Each entry is
a judgement call that nobody signed off on, written down so it can be
overruled instead of inherited.

Format: what was assumed, where it lives, why that value, and **what
changes if it is wrong**. The last part is the one that matters — an
assumption whose failure changes nothing is not worth your attention.

## Read this first — the one that already bit

**Three injections shipped keyed to the wrong spelling of a name.**
`live_adp` has always re-keyed its map onto the names the *page* uses,
and its docstring says why: the injected lookup is an exact string match
at runtime. The three injections added Aug 22 — league points, the injury
badge, and the reserve drop — each skipped that step and keyed by
Sleeper's spelling instead. Sleeper writes `Ja’Marr Chase` with a curly
apostrophe; the design document writes a straight one. `match_key` folds
them; `===` does not.

So for every such player: no `'25 P/G` number, no injury badge, and — the
bad one — **no drop**, a season-ending rule that silently did not apply to
him. Seven of the 205 board rows carry an apostrophe
(`Ja'Marr Chase`, `De'Von Achane`, `D'Andre Swift`, `De'Zhaun Stribling`,
`Tre'von Moehrig`, `Wan'Dale Robinson`, `Ka'imi Fairbairn`); how many
Sleeper spells differently could not be measured from the build container,
which has no route to either API. Fixed by `board._rekey_to_page`
(`app/feeds/board.py:255`).

The general lesson, and the reason it is at the top of this page rather
than buried in the gap review: **the mechanism was already solved and
documented in the module being edited, and three consecutive changes
walked past it.** Any future map injected into the page must be re-keyed
the same way.

Worse, the watchdog check that should have caught it was a set
intersection — "is anybody on a reserve list still on the board" — and a
badge keyed by a spelling the board does not use makes that check pass by
finding nothing. It was **green because it was broken**, the exact failure
mode `CLAUDE.md` warns about. `scripts/verify_live.py` now asserts that
every key in `FB_LEAGUE_PTS` and `FB_INJURIES` matches a row that exists,
which catches the class rather than the instance.

**It failed on its first run**, and on something the re-keying had not
fixed. Both decorations were being built *before* the board's membership
was settled: `drop_reserve` then removes rows (five scored players matched
no row) and `deepen` then appends them — and the appended rows are about a
third of the served board, none of which carried a points figure or an
injury badge. Silent in both directions, live, for a day. `board.decorate`
now owns the order — membership first, decoration second — and
`tests/test_board_decorate.py` pins it.

Both instances have the same shape: **a name-keyed map is only correct for
the rows that exist at the moment it is built.** That is the rule worth
carrying forward, not the two fixes.

## Rules interpreted, not asked

### "Out for season → drop; out a few weeks → leave"

Your rule, Aug 22. The constraint: **Sleeper publishes no season-ending
field.** `injury_status` says what a player is *designated* as, never for
how long. A player on IR may be done for the year or may be designated to
return, and nothing in the feed separates them.

So the line was drawn where the data draws one — a **reserve
designation**, which carries an NFL multi-week minimum, against a
**weekly game status**, which does not
(`app/feeds/players.py:55`):

| Drops off the board | Stays on it |
| --- | --- |
| IR, PUP, NA, DNR, **Sus** | Out, Doubtful, Questionable |

**The assumption you may want to overrule:** `Sus` (suspension) is in the
drop list. A suspension is not an injury — it is a known-length absence,
often four games, and the player is fine when it ends. Treating it like
IR is defensible in August (you cannot start him) and arguably wrong in a
keeper league or a deep bench format. It is one entry in one frozenset.

**Also assumed:** `Doubtful` counts as fully "out" for `/app/nextup`'s
pickup trigger (`app/feeds/depth.py:165`) but only as a weekly status for
the draft board. Those are different questions with different right
answers, so the split is deliberate — but it does mean a doubtful player
generates a "his backup is the pickup" row while still occupying his own
draft slot.

**And:** an injury flag Sleeper invents tomorrow that this code does not
recognise is classified **questionable**, not ignored
(`app/feeds/players.py:68`). Chosen because a flag we cannot classify is
still a flag, and silently dropping it is the more confident mistake. The
cost is that a future non-injury designation would wear a yellow badge.

### A player dropped from the draft board is *not* dropped from `/app/scoring`

Deliberate, and worth stating because the two boards now disagree on
purpose. `/app/scoring` ranks what a player **did** last season; being on
IR today does not un-score those points. It prints his flag beside the
row instead. The draft board is a forward-looking instrument and drops
him. If you would rather the scoring board hide reserve players too, that
is a one-line change — but it would mean the arithmetic board stops
reporting arithmetic.

He also still appears on `/app/nextup`, which is correct: a starter on IR
is precisely when the pickup question matters.

## Numbers picked out of the air

None of these came from a measurement. Each is followed by what it costs
if it is wrong.

| Value | Where | Why that number | If wrong |
| --- | --- | --- | --- |
| `PLAYER_RETENTION_SECONDS = 14 days` | `app/feeds/store.py:31` | Long enough that a multi-day feed outage cannot erase the index, short enough that a truly abandoned deploy expires. Replaced a TTL that was deleting the index during outages — the failure it was written to stop. | Too long: a dead deploy serves month-old names. Too short: a long outage empties every board at once. The 20-hour freshness stamp (`players.py:311`) is what actually decides "stale", so this is only the floor. |
| `SEASON_GAMES = 17` | `app/feeds/replacement.py:59` | The NFL regular season. | Fine for season totals; wrong the moment anything converts a *fantasy* season (14 weeks in most leagues) to per-game. Only `par()`'s draft-slot conversion uses it. |
| `POINTS_PER_ROUND = 3.0` | `app/leagues.py:48` | Pre-existing, and its own comment already calls it "the shakiest number here". Inherited by `replacement.par()`, so the QB verdicts are quoted in slots that rest on it. | The *direction* of every QB verdict (all three leagues say "wait") is independent of it. Only the magnitude in slots moves. |
| `TOP = 200`, `MIN_GAMES = 1` | `app/feeds/topscorers.py:65,69` | 200 covers a 12-team roster deep into the bench; one game keeps a real September performance visible instead of hiding it behind a threshold. | `MIN_GAMES = 1` means a single big game can top the per-game column. The season-total headline is the defence against that, which is why it is the headline. |
| `MAX_WATCHED = 60`, `thread(limit=40)` | `app/feeds/watchlist.py:36,86` | A sleepers list is a shortlist; 60 is past any reasonable one and stops a pasted cheat sheet turning the watchlist into a second ranking list. 40 posts is the same cut the Alerts overlay uses (`MAX_LIVE_ITEMS`), so the two threads read at the same depth. | Too low: a deep-league drafter silently cannot add a 61st name — the add is refused, not truncated, so nothing is lost invisibly. Too high: the tab becomes a ranking list nobody maintains. Neither number affects what the thread *contains*, only how much of it renders. |

## A name two players share goes to the higher-ranked one

**Chosen Aug 26, after the owner reported the sleepers list "choses wrong
person".**

Josh Allen is a Buffalo quarterback and a Jacksonville linebacker. Lamar
Jackson is a Baltimore quarterback and a corner. `by_name` was a plain
dict assignment, so **Sleeper's dump order decided** which one owned the
name — and it gave "josh allen" to the linebacker. Anyone adding him to a
sleepers list got the wrong man's team and the wrong man's wire, and the
same key feeds news tagging and the handcuff join.

**The choice:** the lower `search_rank` wins — Sleeper's own measure of
fantasy relevance, so the quarterback (12) beats the linebacker (240). An
unranked player never takes a name from a ranked one. Two unranked
players fall back to the lower id: arbitrary, but *stable*, which dump
order was not.

**What this does not do:** make the name unambiguous. It makes the answer
defensible and repeatable. The surname map refuses ambiguity outright and
this cannot — dropping "josh allen" would cost the quarterback his own
name in order to spare the linebacker, which is worse for every user.

**If it is wrong:** somebody who genuinely wants the Jacksonville
linebacker on a sleepers list cannot have him by name. The row shows
position and team (`QB · BUF`), so they can *see* they got the wrong man,
but they cannot currently correct it — there is no "no, the other one"
control. `shared_names` on the index records every contested name, so the
size of the problem is measurable rather than assumed.

## Which of the page's own storage keys follow an account

**Chosen Aug 26, after the owner reported "back up running backs list
does not save for users" and "when i log into other devices i dont see my
changes".**

The design document keeps fourteen things in `localStorage`. Nine of them
are the reader's own work and now travel with the account
(`prefs.MANAGED`): the backup-RB order and cleared rows, the draft queue,
who is taken, my teams, the draft slot, dismissed scout cards, and the two
slider-weight keys.

**Five deliberately do not.** `ww_theme`, `ww_skin` and `fb_team` are
appearance — a phone in the dark and a desk monitor are different rooms,
and CLAUDE.md pins two of them as immutable storage keys. `ww_live` is a
cache and `ww_api_base` a developer override; neither is anybody's work.
`ww_my_sleepers` is excluded for a different reason: that list already has
its own route and store, and a second writer is how the two copies start
disagreeing.

**If it is wrong:** somebody who wants their theme to follow them will not
get it, and somebody who expects a per-device draft queue will be
surprised that it followed them. Both are one line in `prefs.MANAGED`.

## Caps on the saved-preferences blob

**Chosen Aug 26 with the mechanism above.** `MAX_VALUE = 64KB` per key,
`MAX_TOTAL = 256KB` per account. A 300-name `ww_taken` is roughly 6KB, so
one value is generous by an order of magnitude, and the total bounds what
one account can push into a blob that is loaded on **every page render**.

An oversized value is **dropped, never truncated**: half a JSON array is
not a smaller list, it is a corrupt one, and the page would read it back
as empty and lose the lot. Over the total, the *largest* values are
evicted first — nothing here is older or less wanted than anything else,
so dropping one big list loses fewer of the reader's lists than dropping
several small ones.

**If it is wrong:** the numbers are two constants in `app/feeds/prefs.py`,
and a reader who hits the cap loses their biggest list silently, which is
the part worth improving first if it ever happens.

## Measurements that lean on a model

### IDP opportunity counts an assist like a solo tackle

`app/feeds/depth.py:55` — a defender's "opportunity" is
`idp_tkl_solo + idp_tkl_ast`, weighted equally. But NDDPL pays **1.0 for a
solo and 0.5 for an assist** (`app/leagues.py:469-470`).

The defence: `depth` is measuring *involvement* — a proxy for snaps and
role — not fantasy value, and for that purpose a tackle is a tackle. The
honest objection: the page presents the number next to fantasy decisions,
and a high-assist linebacker reads better there than he scores. Two lines
to weight it per league if you would rather it match the scoring.

### The flex is filled greedily

`replacement.depths()` (`app/feeds/replacement.py:108`) decides how deep
each position gets drafted before "replacement" begins. Dedicated slots
are arithmetic — `teams x starters`, nothing assumed. The flex is not: each
flex slot is handed, one at a time, to whichever eligible position has the
highest next-available player by that league's scoring.

That assumes managers fill a flex with the best available player. Real
rooms do not always — they fill it positionally, or they hoard. The
alternative was splitting the flex by an invented ratio, which is worse
because it is an invention with no feedback loop. Greedy is at least
answerable to real scoring data. **It is still a model of behaviour, not
an observation of it.**

Same mechanism handles RED_EYE's generic `D` slot, with the same caveat.

## Wired to less than it looks like

### The board's `'25 P/G` column reads the *built-in* leagues only

`app/main.py:267` passes `leagues.defaults()`. So a league you describe
yourself at `/app/leagues` scores `/app/idp` and the mock room — and gets
**no column on the main draft board**. Not a decision, an omission: the
injection was written against the three verified leagues and never
threaded the per-user list through. Worth knowing before you build a
custom league and wonder why that column is blank.

### The per-league ADP column distinguishes nothing today

Probed live Aug 22 (probe runs 13 and 14). FantasyFootballCalculator
echoes the `teams` parameter back in its meta — `teams: 10` and
`teams: 12` — and then serves **the same pool for both**: 7,288 drafts,
266 players, the same Aug 15–22 window, at either size. So every player
reads the identical number in the 10-team and 12-team columns, which the
watchdog now reports rather than assumes.

The machinery is right and it stays: `League.adp_size_key` picks the
column, `blend()` keeps both, and the day FFC differentiates by size the
leagues will diverge with no code change. But **the board's per-league
ADP is currently a distinction without a difference**, and it is worth
knowing that before reading anything into two leagues showing the same
market number. It is also why the Aug 22 column swap — RED_EYE reading
the 10-team column — produced no visible wrong number: both columns
carried the same value. The bug was real and the fix is right; the
symptom was invisible.

One caveat on the measurement: `live_adp` falls back to the blend for a
size a player is missing from, so `a10`/`a12` are always populated and a
count of them proves nothing about coverage. The watchdog counts how
many players *differ* between the columns instead.

### Password and throttle numbers, all chosen

None of these were measured; they are the conventional settings for a
small private app, and each is one constant.

| Value | Where | If wrong |
| --- | --- | --- |
| `PW_MIN_LENGTH = 10` | `app/authn.py` | Length is the only rule — no composition requirements, which push people toward `Passw0rd!` and buy nothing. Ten is short for a public app and ample among five friends. |
| scrypt `n = 2**14` | `app/authn.py` | ~50ms a check here. Higher is safer and eats the serverless budget; the parameters are stored per record, so raising it later does not lock anybody out. |
| `THROTTLE_MAX_FAILS = 5` | `app/authn.py` | Low enough to stop guessing, high enough to survive genuinely fumbling a password. |
| `THROTTLE_LOCK_SECONDS = 900` | `app/authn.py` | Deliberately short: a long lock turns "hammer their address" into a denial of service against the person you are protecting. |

The trade the whole feature makes, stated once: before this the app
stored nothing that could impersonate anyone even if the entire store
leaked. Password hashes are a target where there was none. scrypt is
what makes that an acceptable trade rather than a careless one — and
the owner's own credential deliberately stays out of the store.

### League points are a *column*, not a sort key — SETTLED Aug 26, do not rebuild

The board orders by ADP and the blended rank lists. Your scoring appears
on every row and changes nothing about where the row sits.

**This is now a decision, not an open question.** It was built the other
way on Aug 26 — a League fit slider blending each player's rank under the
selected league's scoring into `blendScore` — and the owner removed it
the same day: *"league status should just matter for PPR point totals no
influence, remove slider"*.

So the entry that used to sit here ("if you expected the board to
re-sort, it does not") is answered: the owner does not. Scoring belongs
in the column, where it says what a player is worth without overruling
the consensus of the ranking lists. The averaged top-300 lists and live
ADP decide the order; your league decides what the number beside him
says.

**If it is wrong:** the reverted commit is `6412712` and its revert is
the one after it, so the whole mechanism — the rank cache, the blend
term, the slider, and the tests that ran the generated JavaScript under
node — is recoverable rather than rewritten. Do not rebuild it from
scratch, and do not treat this heading as an invitation.

### The mock room drafts injured players as though healthy

`app/feeds/mock.py:523` — `price()` reads position and ADP and the QB
boost. It never reads `p.inj`, which is carried all the way to the render
and then only displayed. So autopick will spend a second-round pick on a
player wearing an "Out" badge, for you and for the nine simulated rooms.

Left open rather than fixed quietly, because **how far an injured player
should fall is a judgement, not an arithmetic** — and it is yours. A
reserve designation and a weekly status clearly should not cost the same.
This is also in [GAP_REVIEW.md](GAP_REVIEW.md); it is repeated here
because it is the largest gap between what a surface shows and what it
acts on.

### Appended depth rows carry no live ADP

The third instance of the map-keyed-too-early class, and the one **not**
fixed. `board.inject` builds the live-ADP map before `deepen` appends its
rows, so every appended player shows a dash in the ADP column. It predates
Aug 22, and unlike the other two it is arguably fine — these are round-20+
depth rows carrying an explicit "no scouting read yet" note. Left alone
rather than swept into an unrelated commit; say the word and it moves.

### During an index outage the board shows no injury badges at all

`inject_injuries` replaces the committed name lists whether or not the
index answered, so a missing index means every badge is cleared — which
reads as "everybody is healthy". Deliberate, because the alternative is
asserting hand-typed statuses from weeks ago, which is the bug this
replaced. But "no badges" is still a claim, and the honest third option —
saying status is unavailable — does not exist. The index went down for
several hours on Aug 22, so this is not hypothetical.

### Nothing anywhere labels a carried-forward index as stale on the board itself

`/health` reports `players.age_hours` and the sync records `index_error`,
so the outage is *diagnosable*. But a board served from a 30-hour-old
index looks identical to a fresh one. The freshness constant exists
(`FRESH_SECONDS`, 20h) and nothing user-facing consumes it.

### `WEEKLY_FLAGS` is defined and never used

`app/feeds/players.py:60`. It exists to name the other half of the reserve
split, and nothing reads it — the code asks `is_reserve` instead. Harmless,
but it is documentation wearing a constant's clothes, and a reader may
reasonably assume something enforces it. Kept for now because it makes the
frozenset above it legible; delete it if the fence starts complaining.

## What was *not* assumed

Stated so the list above is not read as a blanket disclaimer. These were
verified rather than guessed:

- **Every scoring value** in `app/leagues.py` comes from your Yahoo
  settings pages ([LEAGUES.md](LEAGUES.md)), including the corrections
  that overrode earlier chat-era descriptions.
- **Replacement depth** is derived from each league's roster, never
  configured — a league that changes its slots changes its depth with no
  edit.
- **The QB verdicts** (as of Aug 22: NDDPL −110, RED_EYE −16,
  BALLAPALOSA −61 points of spread against the best rival position, all
  "wait") are computed from real stored stats and move as the stats do. An earlier prediction of RED_EYE at *+36* came from a
  synthetic pool and was wrong by 52 points; the real data corrected it.
- **The `qb_boost_override` values are kept deliberately.** They encode
  how those rooms actually draft, which is evidence — just not
  valuation-model evidence. That two leagues with near-identical spread
  premiums draft quarterbacks differently is a finding for you, not a bug
  to paper over.

## How to overrule any of this

Every entry above is a constant or a small function, named with its file
and line, and each has a test pinning current behaviour. Changing one
means changing the value and the test that asserts it — which is the point:
nothing here can drift silently, it can only be revised on purpose.

## A ranking list is "old" at 21 days

**Chosen Aug 25, with the draft-page list controls.**

The panel flags a list older than three weeks with "preseason has moved
since this". Twenty-one days is a judgement, not a measurement: preseason
is when depth charts and injuries redraw a board, so a top-300 sheet
written before the games describes a different league — but no source
publishes the day a ranking stops being useful.

**What it does and does not do.** It adds a line to the row and tints it.
Nothing is switched off automatically, and the blend is unchanged. The
owner asked for controls because "they olderones may get outdated based
on preseason"; deciding *for* them which lists are past it would be the
app forming an opinion it cannot support.

**If it is wrong:** the number lives in one place, `STALE_DAYS` in
`frontend/mobile.js`. Too low and every list wears the note by
mid-September, which trains people to ignore it; too high and it never
fires when it matters, in the last fortnight before a draft.

## Projected totals omit return yardage

**Chosen Aug 25, when '26 projections were added.**

Rotowire's projections (via Sleeper, probed live) carry no return
**yardage** for any group — not `kr_yd`/`pr_yd` for returners, not
`idp_int_ret_yd`/`idp_fum_ret_yd` for defenders, not `int_ret_yd`/
`fum_ret_yd` for team defenses. Return **TDs** are partly there
(`pr_td`, `def_kr_td`); the yards are not.

Both IDP leagues pay for those yards — NDDPL 20 yds/pt on kick and punt
returns and 20 on IDP turnover returns, RED_EYE 20 and 10
(docs/LEAGUES.md). So a projected total is short by whatever a player
earns returning, while the '25 measured column beside it includes it.

**The choice:** score the projection with the fields that exist and say
so, rather than modelling the missing ones. A return estimate would be
this app's invention sitting inside a column labelled as somebody else's
forecast, which is worse than a number that is honestly a little low.

**Size of it.** Negligible for most defenders — 60 interception-return
yards is 3 points at 20 yds/pt. Not negligible for a dedicated kick
returner, who can clear 1,000 return yards in a season and so be
understated by 50+ points in either IDP league. Read a projected total
for a return specialist as a floor.

**If it is wrong:** `tests/test_projections.py` pins the absence of all
four fields, so the day Sleeper starts carrying them the test fails and
the caveat comes off rather than outliving its reason.


## ESPN's preseason weeks are Sleeper's plus one

**Verified Aug 27, not chosen — recorded because it looks arbitrary.**

ESPN's scoreboard counts the Hall of Fame game as its own preseason
week; Sleeper's stats endpoint does not. Probed live the day this was
built (probe runs 18/20/21): with ESPN reporting "Preseason Week 4",
Sleeper's `pre/2026/3` was filling from that night's games, `pre/2026/2`
held the full previous week (3,071 entries, 781KB) and `pre/2026/4` was
a literal `{}`. So `weekrev.sleeper_week` maps a preseason label to
ESPN's number minus one, refuses ESPN's week 1 (it would be a Sleeper
week 0 that does not exist), and refuses playoffs outright — that
numbering has never been probed. Regular-season weeks map straight
across; the scorecard has graded on that equivalence since Aug 21.

**If it is wrong** — say a future preseason drops the HOF week — the
mapping breaks *empty*, not wrong-week: an unpublished Sleeper week is
`{}`, `build_stars` produces nothing, and the curated column stands. The
one failure it cannot catch is both numberings shifting together, which
is why the coverage label on every measured star names the game count
("through N of M games") a reader can check against the scores column
beside it.

## The Week review shows seven measured performers

**Chosen Aug 27.** `weekrev.TOP_STARS = 7` — the curated seed's own row
count, kept so the measured column occupies the same space the curated
one did. Ranked by Sleeper's `pts_ppr`, which is their arithmetic under
standard PPR, credited as such — not any of the owner's three leagues'
scoring. Running league scoring here would need a league picker on a tab
that has none; the honest cheap answer is one well-labelled market
number. **If it is wrong:** one constant, and the read on every row says
whose scoring it is.

## The weekly forecast follows the slate's week (was: pinned to Week 1)

**Chosen Aug 27, reversed Sep 22** (owner: *"i still see week 1 no
updates"*, then *"also is giving me people that are injured"*).
`projections.PRED_WEEK = 1` pinned the weekly fetch to Week 1 because the
Predictions rows were Week 1 props. From Week 2 on that joined Week 1
projections onto this week's games by team — the game stack, the weekly
stars, the IDP tracker and the per-game scenarios all read numbers about
games already played, and a man hurt since Week 1 still carried a healthy
Week 1 line, which is how injured players kept appearing as top scorers.

Now the sync fetches the week the Vegas slate shows (`vegas.slate_week`,
the one parse of ESPN's `week_label`); preseason keeps Week 1. A stored
forecast for any other week is stale whatever its age
(`projections.week_stale(..., week)`), and `gamestack.build` refuses to
join a forecast to a slate of a different week — an empty panel rather
than last week's numbers. `PRED_WEEK` now only names the owner's leans'
week. **If this is wrong** — the owner writes leans for later weeks —
the Predictions rows need a week of their own, not this constant.

## Past Week 1 the Predictions rows are the week's forecast picks (Sep 22)

The owner's Aug 14 leans are about Week 1. After it, the tab shows the
slate week's touchdown picks (`gamestack.td_picks`) under a caption that
says whose number it is. Chosen, not measured:

- **The line is the standard prop line** — 1.5 passing TDs, 0.5 rushing
  and receiving — not a posted book; no open source carries player prop
  lines. The caption says so.
- **Lean and confidence are the Poisson chance of clearing that line**
  from Rotowire's expected TDs (`clear_chance`). OVER at 50% or more, and
  confidence is the chance on the side of the lean. Same independence
  assumption as the per-game TD chance below.
- **Four picks per prop** (`PICKS_PER_PROP`), best chance first:
  quarterbacks for passing, RBs and QBs for rushing, WR/TE/RB for
  receiving. Teams not on the slate (byes) are skipped.
- **Anyone in `players.OUT_FLAGS` is left off** (Doubtful included).
  Questionable players stay — most of them play — and the Sleeper flag
  clause beside the row says so.
- **The prediction ledger records these picks for their week.** Until
  Sep 22 it re-recorded the Week 1 leans under every later week, grading
  Aug 14 calls against games they were never about. Those Week 2+ entries
  are already in the immutable ledger; removing them is the owner's call
  (docs/GAP_REVIEW.md).

The top-scorer lists (the game stack's `top`, the weekly stars) also
leave out anyone in `OUT_FLAGS`; the game card's "Out on" line still names
him and the teammate his work falls to.

## The community sleeper consensus is chosen numbers all the way down

**Chosen Aug 28**, in the handoff thread that designed
`scripts/fetch_sleepers.py`, and inherited here deliberately rather than
re-guessed. The nightly job reads the fantasy wire and ranks who writers
are recommending; almost every constant in it is a judgement call:

- **A stance under 0.4 confidence is dropped** (`MIN_CONFIDENCE`), and
  `"mentioned"` is dropped at any confidence — the model classifying a
  teammate reference as a recommendation is the false positive the whole
  pipeline is built to avoid. Lower it and the list fills with noise;
  raise it and quiet-but-real recommendations vanish.
- **The score is** `sources × recency × (1 + buzz) / (1 + roster% / 20)`
  with recency doubling calls made in the last 3 days and buzz reading
  Sleeper adds minus half the drops, per thousand — **clamped to
  [-0.5, +1.0]** (`BUZZ_CEILING` / `BUZZ_FLOOR`). The clamp is the one
  constant here that was *tuned against a live run* rather than
  inherited: the first night was roster-cut week, one player's 60,579
  adds multiplied a single article 61× past every two-source consensus,
  and the list read as Sleeper's trending page with citations. Owner
  call, Aug 29: consensus drives, buzz leans — the hottest spike can at
  most double a score and a drop-wave at most halve it, so a second
  writer always outweighs any amount of trending. The raw add count
  still renders on the row, so the spike stays visible. The remaining
  constants encode "breadth of agreement beats volume, recent beats
  stale, and a player everyone already holds is not a sleeper". Dissent
  (bust/fade calls) is **reported, never subtracted** — an average would
  hide both the love and the warning.
- **Windows and caps:** 10-day lookback, 40 articles a night, 15
  candidates per article, 40 rows stored
  (`watchlist.MAX_CONSENSUS_ROWS`), 12 rendered
  (`CONSENSUS_SHOWN` in mobile.js), Reddit threads under 25 net upvotes
  ignored, and **5 articles per model call** (`BATCH_SIZE`) with 6 s
  between batch calls. The batching was tuned against the first two
  live runs (Aug 29): at one call per article the free tier's throttle
  marched all 40 requests through the full backoff ladder and the runs
  took 38 and 58 minutes — the same calls-fight-for-one-quota failure
  the verdicts job measured on Aug 18. Eight requests instead of forty,
  each given a **240 s read window** (`BATCH_TIMEOUT` — the default
  120 s died mid-generation on the first batched run, Aug 29, and a
  five-article answer is long; network failures now ride
  `chat_with_retry`'s transient ladder instead of crashing the run);
  each article's stances are filtered against that article's own
  candidate list so a row the model files under the wrong article dies
  instead of crediting a source that never said it.
- **The live check calls the block broken at 3 days**
  (`verify_live.MAX_CONSENSUS_AGE`): the job is nightly, GitHub's
  scheduler delivers roughly a fifth of what is asked, so one slipped
  night is jitter and three is a dead job wearing a live heading.

**If any of it is wrong:** every constant is a one-line edit in the file
that owns it, and the panel's own as-of stamp plus the dissent column are
what keep a bad tuning visible instead of authoritative.

The sources, unlike the constants, are **measured**: neither build
sandbox could reach the publishers, so the check ran from the Actions
runner (probe runs 22-23, Aug 28). Ten candidates, five answering — PFF
25 entries, PlayerProfiler 100, Razzball 30, DynastyLeagueFootball 10,
RotoBaller 15 — and five dead, kept commented in `SOURCES` with their
failure modes (ESPN's feed URL 0 entries, FantasySP 0, Reddit 403s
datacenter IPs, both FantasyPros WordPress-shape guesses 0). Sleeper's
trending add/drop and the `research/regular/2026/1` ownership endpoint
(831 players) all answered with the shapes the script reads. The
workflow's check mode re-verifies all of it on demand; its OK/DEAD log
decides the list, not anybody's memory.


## The overlay re-pulls on wake, at most every five minutes

**Chosen Sep 1, when the frozen-instance bug was found.**

The served page and `mobile.js` each fetched `data/feeds.json` once, at
load, and never again. A browser tab gets reloaded; an installed app
does not — a phone keeps the instance alive in memory for weeks, and on
Sep 1 the owner's tabs (Alerts, NBC player news, Week review) were all
showing mid-August wire while the server, measured the same minute by
the watchdog against the production domain, was serving that
afternoon's. Both fetches now re-run when the document becomes visible
again (`visibilitychange`, plus `focus` for desktop window switches).

**The chosen number: five minutes** between re-pulls. Zero would re-fetch
on every app switch — a reader flipping between the app and a group chat
during games would hammer the endpoint for data that syncs every ~15
minutes anyway. An hour would leave a Sunday-afternoon reader a quarter
behind. Five minutes is well under the sync cadence, so a woken app is
never staler than the store plus five.

**What it deliberately does not do:** a failed re-pull keeps what is on
screen, silently — same contract as the startup fetch, and the dated
kickers (`page.dated_kickers_read_the_data`) are the surface that says
how old that state really is. And nothing polls in the background: the
re-pull fires on wake, not on a timer, because a hidden app asking every
five minutes is battery spent on rows nobody is looking at.

**If it is wrong:** the constant sits in two places on purpose —
`_FEEDS_FETCH_REPLACEMENT` in `app/feeds/page.py` (300000 ms) and
`wakeFeeds` in `frontend/mobile.js` (5 × 60 × 1000) — one per puller,
each beside the fetch it throttles. Change both or the two halves of the
overlay age apart.


## The game stack, the weekly stars and the Predictions clauses (Sep 3–5)

**The weekly blob carries a vocabulary stamp** (`projections.WEEK_REDUCE_VERSION`,
Sep 5). Found live an hour after the merge: the stored weekly forecast
had been reduced by the previous code, which kept the three TD fields
only, and its 24-hour budget had not run out — so the game stack ranked
the slate by touchdowns under a "projected fantasy points" heading
(Burrow 14.1 in every league, Ja'Marr Chase 4.4). A dict of numbers
cannot say which cut it is, so the reduce stamps its version, a blob
without the current stamp is stale whatever its age, and the ranking
surfaces (`gamestack.build`, `weekly_stars`, `projected_top_by_team`)
return nothing for an unstamped blob rather than score it. The TD-lean
forecast clause keeps reading the old cut, because touchdowns are all it
needs. Same mechanism as the player index's `INDEX_VERSION`.


**Chosen Sep 3–5, owner asks:** rank the slate by expected fantasy
points, a weekly stars list to drive who to play, an IDP tracker that
leads with tackles, and Predictions rows that read the wire, the line
and who is out. All of it is arithmetic over feeds already stored
(`app/feeds/gamestack.py`, `app/feeds/idpweek.py`); these are the
numbers that had to be picked rather than measured.

- **The ranking league is the visitor's first league** (the owner's
  NDDPL by default). Every league's figure ships in the payload and the
  chips re-sort client-side, so this decides only what leads on first
  paint — league scoring stays a column, not a hidden sort key.
- **`TOP_N = 6` projected scorers per game row.** Two skill lineups'
  worth of headline players: enough to see who carries a total, few
  enough to read on a phone.
- **A wire item is an "alert" for 7 days** (`WIRE_WINDOW`, and
  `injury.LEAN_WIRE_WINDOW`). Older is history, and history beside a
  lean reads as news.
- **A game total is QB/RB/WR/TE only.** Kickers and team defenses have
  no weekly line in the store, and are not what "best game for fantasy
  points" means. Return yards are not in the forecast either (see the
  projections entry above) — return specialists read a little low.
- **Projected team TDs = rushing + receiving.** A passing TD and the
  receiving TD it throws are one score; adding `pass_td` would count each
  twice.
- **WSH ↔ WAS.** ESPN's slate names Washington WSH, Sleeper's index (and
  every projection row, which joins by Sleeper id) says WAS — the one
  divergence between the two vocabularies, mapped in
  `gamestack.SLATE_TO_INDEX`. `vegas.implied_by_team` already refused to
  guess across it; without the map the Commanders were a game with nobody
  in it. If ESPN or Sleeper renames another club, that map is the place.
- **"Since open" is the oldest snapshot the store still holds** — 96
  pushes at ~4 an hour, about a day (`MAX_LINE_SNAPSHOTS`), not the
  book's true opener. A week-old opener is a different market, and the
  Data health row would then be describing a number nobody can bet.
- **The weather read is a rule, labelled "(rule)" wherever it renders**,
  in the owner's own words: snow → fewer points and a run-leaning script;
  rain/storms → passing volume falls, lean run and the short game; wind →
  deep passing and kicking get harder; anything else on a forecast →
  "fair: no weather penalty". Keyed on ESPN's forecast text
  (`gamestack._WEATHER_RULES`). **Absent forecast means absent line** — a
  dome game is never read as "fair" by default. Whether ESPN's scoreboard
  actually carries a forecast is measured every sync
  (`scripts/push_vegas.py` prints the census; the probe's plain urllib
  client gets a 403 from ESPN's edge that the app's httpx fetch does
  not).
- **The IDP tracker orders by projected tackles (solo + assisted), points
  beside.** Tackles are the volume that decides an IDP week and what the
  owner said they read; a sack-heavy league still shows its own points
  column, so the two orderings can disagree in the open.
- **The next man's number is Rotowire's own line for him**, never a
  redistributed share of the starter's. A multiplier would be this app's
  invention wearing the forecaster's name; the vacancy is the starter's
  measured '25 work, as `/app/nextup` reports it.
- **Sleeper's `depth_chart_order` leads the depth chart, measured '25
  opportunity breaks ties and orders anyone unslotted.** Verified live
  Sep 5 (probe run 31: on 12,194 of 12,226 players). The new index
  fields arrive with the next index refresh (≤20h); `INDEX_VERSION` was
  deliberately not bumped, because a bump empties every board until the
  next sync (the Aug 22 incident) and the ordering falls back cleanly
  without them.

**If any of it is wrong:** every constant is named above and lives beside
the code it governs; the watchdog prints the counts (games ranked, with
scorers, uncovered; movement and weather coverage; clauses per lean) so
a wrong number shows up as a wrong count in the log, not as silence.

## The FFBets per-game scenarios (Sep 22)

**Owner ask:** *"give the best scenarios per game each week not just
overall bets so we can look at each game individually."* Each ranked
game in `game_stack` now carries a `scenarios` block
(`gamestack.scenarios`) drawn on the FFBets Predictions view, one card
per game with a chip to look at a single game. It is the same weekly
forecast regrouped by bet; these are the numbers chosen rather than
measured:

- **Script read bands** (`LOPSIDED_SPREAD = 7`, `CLOSE_SPREAD = 3`,
  `HIGH_TOTAL = 48`, `LOW_TOTAL = 41`). A touchdown-plus spread is where
  a blowout script is the base case; three is a field goal, so a coin
  flip. The totals bracket roughly the top and bottom fifth of a typical
  NFL slate. Labelled "(rule)" wherever it renders. If the owner reads
  the market differently, move the constants; nothing else depends on
  them.
- **TD chance is Poisson on the forecast's expected TDs** —
  `1 − e^(−(rush_td + rec_td))`. It assumes touchdowns arrive
  independently, which slightly overstates the chance for a player whose
  expected count is inflated by one big-play role. It is a translation
  of the forecaster's number into the question a TD bet asks, not a
  second opinion, and the note under the panel says so. Quarterbacks
  appear there only for projected *rushing* TDs; their passing TDs are
  the "Passing" line.
- **`TD_CANDIDATES = 4` per game**, two passers, one rushing and one
  receiving yardage leader — enough to read the game on a phone.
- **The stack is built on the side Vegas implies scores more**, QB plus
  his top two projected pass-catchers (receiving work valued the way the
  1-per-catch, 20-yds/pt leagues value it), bring-back the opponent's
  top pass-catcher. No line posted: the away side leads, and the reason
  says it is just the QB and his top targets.
- **Yards and receptions get an over/under chance from a measured
  spread** (Sep 24, owner: *"i want to also know the confidence percent
  on over under"*). Earlier the same day these tabs printed no chance,
  because Rotowire publishes a mean and no spread and inventing one
  would be a false positive. The spread is now measured, not invented
  (`app/feeds/spreads.py`): every 2025 regular-season game in the game
  logs (`app/feeds/gamelogs.py`), per player, per stat, counting only
  games he played (`gp`).
  Chosen, and the owner's to overrule:
  - **The model is a normal curve** centred on Rotowire's projection
    with standard deviation = projection × the position's coefficient
    of variation. Yardage is roughly bell-shaped for a player with a
    role; it is not exact — big-play receivers have a longer right tail,
    so a line well above their projection reads slightly too unlikely.
    Receptions are counts, and every posted line is a half, so the
    continuous curve does not straddle a whole number.
  - **The spread is the median coefficient of variation at a position**,
    not each player's own: seventeen games is too few to measure one
    man's swing reliably, and a ratio travels between a 90-yard and a
    40-yard projection where a raw spread would not.
  - **A player counts toward a position's spread with ≥ 8 games and a
    real role** (`spreads.MARKETS`: QB 150 passing yds a game; RB 30 /
    QB 20 rushing; WR 30 / TE 25 / RB 15 receiving; WR 2.5 / TE 2 / RB
    1.5 catches). A position with fewer than 10 such players claims no
    spread, and its rows show no chance.
  - **Nothing is printed until all 18 weeks are final in the logs.**
  - **Chances are clamped to 1–99%.** The curve's tails are the least
    trustworthy part of it.
- **The stats behind each pick are counts of real games** (Sep 24, owner:
  "yes" to them; `app/feeds/gamelogs.py`, from Sleeper's per-week stats
  rows, whose `team`, `opponent`, `date` and `gp` fields were probed live
  before a line was written). Chosen:
  - **The log shows this season's last five games and last season's
    average**; the hit rate against a typed line counts every game of
    both seasons, each season separately with its game count ("2 of 3
    ('26) · 11 of 17 ('25)"). A strict "over": a game landing exactly on
    a whole-number line is not counted over, and posted lines are halves.
  - **A game counts only if he played it** (`gp`) — a bye or an inactive
    week is not a zero.
  - **The defense matchup is this season only**, per game, for the
    position of the players it faced, ranked among the defenses that have
    played. Last season's defense is a different roster. Early in the
    season that is two or three games, and the line says so.
  - **A week is final two days after its last game**, re-fetched each
    sync until then, because Sleeper corrects stats after Monday night.
  - **Three weeks are fetched per sync**, this season's played weeks
    first: one week for QB/RB/WR/TE is ~700KB, and the whole of last
    season in one serverless call would not fit. The logs live in their
    own store key, so no rebuild of the feeds blob can wipe them.
- **Touchdowns keep the Poisson read above**, which needs nothing but the
  mean.
- **The game strip opens on the next game to kick off**, not the
  top-ranked one — the pick'em app the owner uses opens the same way.
- **Anyone flagged in `players.OUT_FLAGS` is left off every scenario**
  (Doubtful included). A projection for a man who will not play is not a
  bet; the card's "Out on" line still names him and the teammate his
  work falls to.

## College FFBets is built from box scores, not projections (Sep 26)

Owner: *"another section that looks at college games too just like nfl
— let's keep to top 25 games"*. The NFL panel reads Rotowire's weekly
forecast via Sleeper; there is no free college equivalent, so the
College switch reads what can be measured — ESPN's FBS scoreboard and
every finished game's box score (`app/feeds/college.py`, probed live
first, probe runs 41–51). Chosen, and the owner's to overrule:

- **A player's number is his season average per game**, and the panel
  says so in the heading and under every tab. Averages lag real changes
  (a new starter, an injury) that a projection would absorb.
- **Top 25 means either team is ranked** by ESPN's `curatedRank`
  (the AP-style rank on the scoreboard). An unranked opponent's players
  are listed too — it is their game as much as the ranked team's.
- **The slate flips to next week** once every top-25 game on the current
  scoreboard has kicked off.
- **Roles are read from volume, not a roster**: a passer averages 10+
  attempts a game; anyone else is a rusher or a receiver by which he does
  more of. The box score publishes no position, so the panel says
  *Passer / Rusher / Receiver*, never QB/RB/WR.
- **A player is listed with 3+ carries or 1+ catch a game** (or as a
  passer), at most 10 per team by usage.
- **The over/under chance pools this season's college swings** — median
  game-to-game coefficient of variation among players with 3+ games, same
  role thresholds as the NFL table — and shows nothing until at least ten
  players qualify for a role.
- **No injury flags.** College box scores carry none and there is no free
  college injury feed the app polls; the panel says to check the book's
  status rather than implying everyone listed is healthy.
- **Lines are ESPN's, and absent often** — only about a quarter of games
  carried `odds` in the weeks probed. A game with no line is shown without
  one; nothing is estimated.
- **60 box scores per runner push** (`MAX_BOXES_PER_RUN`): one summary is
  ~500KB, and the first push of a season has every ranked team's played
  games to catch up on. Each game is fetched once — the deployment tells
  the runner which it already holds.

## FFBets expanded; the draft tools fold away (Oct 8)

Owner: *"expand FFBets and hide drafting items"*, then *"give me more
details on the team they are facing and if any injuries could impact
someone's performance"*. Chosen, and the owner's to overrule:

- **Who counts as a starter** for the injury report
  (`gamestack.STARTERS`): the top 1 QB, 1 RB, 3 WR, 1 TE, 4 DB, 3 LB and
  4 DL on each team's depth chart (`depth.chart` — Sleeper's published
  order, then '25 opportunity). A typical base set; a team in a 2-TE
  look or a 3-4 front has a starter this misses or a backup it lists.
  Any non-empty Sleeper flag is reported, Questionable included.
- **Which flags touch whom is a written rule, not a measurement.**
  `SHARES`: a player hears about his own room and the quarterback (a
  QB hears about his WRs and TEs). `FACES`: QBs and WRs face the
  opposing DBs, TEs the LBs and DBs, RBs the DL and LBs. Out flags are
  listed before Questionable ones, and at most **four** clauses a row
  (`MAX_IMPACT`). Nothing is redistributed — a clause names the man,
  his flag and his '25 work, never a projected bump.
- **Best bets** (`gamestack.best_bets`): the week's top **8** touchdown
  chances by the forecast's Poisson figure, and the top **8** soft
  matchups — a player clearing the role thresholds `spreads.MARKETS`
  already uses, against a defense ranked **top 5** for allowing that
  stat to his position (`SOFT_RANK`) over at least **3** games
  (`MIN_DEF_GAMES`). Ordered by that rank, then by projection. No
  combined "edge" score is invented.
- **The slip multiplies its legs as if they were independent.** They are
  not when two legs share a game, and the slip says so whenever they do.
  A yardage leg can only be added once a typed line has a measured
  over/under chance behind it; fair odds are the break-even American
  price for that chance. Memory only — it is gone on reload.
- **Completions, attempts and interceptions** were not in the game logs
  before Oct 8. A game folded since carries `k`; only those games count
  toward a hit rate on those three markets, and `gamelogs.pending`
  re-fetches the older final weeks a few per sync, after every week
  never fetched (`KEEP_LATER`, `KEEP_VERSION`).
- **Which tabs fold.** Only the Draft analyzer, Scout finds and the
  sidebar's League buttons (they only ever opened the draft board).
  Sleepers, Backup RBs, Position analysis (it carries the weekly stars)
  and Team intel stay, moved into the Season group. The open/closed
  choice is per device (`fb_draft_open`), like the theme. A device whose
  saved tab is a folded draft screen — or that has no saved tab — opens
  on FFBets; any other saved tab is still restored (Aug 26).

## Travel and rest are measured; the edge is a written rule (Oct 10)

Owner: *"if we look at travel of team it becomes a factor in play the next
game — this week the Cowboys had traveled [a lot] in 3 games when the
opponent had 3 home games and no travel"*. Measured: the schedule (ESPN,
a week at a time, `app/feeds/travel.py`), kickoff times, and great-circle
miles between stadiums. Chosen, and the owner's to overrule:

- **Stadium coordinates** (`STADIUMS`) are fixed facts keyed by ESPN's
  codes; SoFi and MetLife are each shared. A team playing a "home" game
  somewhere other than its stadium, without ESPN marking it neutral,
  would be measured from its usual stadium.
- **A game is away from both homes** when ESPN marks it `neutralSite` or
  its venue is outside the USA. Its location is the city's centre from
  `NEUTRAL_CITIES`; a city not in that table reads "distance not mapped"
  and the three-game total is withheld rather than undercounted.
- **A road game is a round trip** (out and back); this week's game counts
  the outbound leg only. Teams that stay on the road between two away
  games are over-counted by this model.
- **The window is three games**: this one and the two before it.
- **Rest** is calendar days between kickoffs in Central time; **13+
  days is a bye**.
- **Time zones** are the venue's UTC offset minus the home stadium's at
  kickoff, so Arizona's missing daylight saving shows up as it should.
- **The edge rules** (any one clears): rest wider by **3+ days**; the
  opponent on its **3rd+ straight road game** while this team is home;
  **2,500+ more miles** over the window; the opponent **2+ zones east**
  kicking off before **2 PM local** (its "body clock" time is printed).
  When the rules favour both sides the line says so instead of picking
  one. No edge moves a projection or a chance anywhere in the app.
- **Fetching**: the runner refreshes the slate's week and the next on
  every run (kickoffs flex) and backfills up to **6** never-fetched
  weeks per run. An empty week is ignored, never stored over a good one.

## The NFL slate rolls forward when its week is all final (Oct 13)

ESPN's unpinned scoreboard keeps a finished week until it rolls over
midweek. On Tuesday Oct 13 it still served Week 5, every game final, so
FFBets opened on the previous Thursday's game with no line and the
watchdog's "TD rows track live lines" check failed from Oct 12 on.
`vegas.fetch` now asks for week + 1 once **every** game on the board is
`post`, and uses it only if ESPN returns games for it.

- **The trigger is "all final", not a day of the week.** Monday night with
  the late game still on keeps the week; the moment it ends, the slate is
  next week. A weekday rule would be wrong in any week with a Tuesday or
  Wednesday game, and ESPN's own rollover day is not published.
- **Past the last regular-season week ESPN has no week + 1**, so the
  finished board stands rather than a blank one. Same rule as
  `college.needs_next_week`, which uses "every game started" because a
  college slate is read for its upcoming Saturday.
- If this is wrong, the visible symptom is the strip opening on next
  week's Thursday game while this week's Monday game is still being played
  — which "all final" rules out by construction.

## NBA FFBets is real games, not projections (Oct 23)

Owner: *"add a nba section focus on points assist and rebounds"*. There is
no free NBA projection, so `app/feeds/nba.py` shows two **measured**
averages side by side — this season's from ESPN box scores, last season's
from each player's ESPN game log (regular season only; ESPN lists the
postseason first and it is skipped) — and a typed line is answered with a
**count of real games** over it per season, never a modelled chance. Every
shape was probed from the Actions runner on Oct 23 (ESPN 403s the sandbox
and Vercel). The numbers chosen:

| Constant | Value | What changes if it is wrong |
|---|---|---|
| `MIN_MINUTES` | 15 min/game this season | Lower lets bench players with noisy lines onto the markets; higher hides real sixth men. |
| `PER_TEAM` | 8 players | The 9th man on a deep team is not shown. |
| `RECENT` | 5 games | Only the "last N" line; counts use every game. |
| `LOOKBACK_DAYS` | 14 | First run only: how far back to look for finished games. The season opened Oct 20, inside it. |
| `LOOKAHEAD_DAYS` | 7 | Once today is all final, how far ahead to find the next game day (All-Star break, off nights). |
| `MAX_DAYS/BOXES/LOGS_PER_RUN` | 10 / 60 / 60 | A backlog spreads over a few runs instead of one long step. |
| `OUT` | ESPN status "Out" | Off every market but on the game's injury report; "Day-To-Day" stays on, flagged, with ESPN's note. |

- **A player who has not played this season is not on a market.** The
  rotation is read from this season's box scores, so a star back from a
  long injury appears after his first game. He still shows on the game's
  injury report while listed.
- **Hit rates count a game exactly on the line as neither**, and the
  count says how many games it is out of — early in a season "2 of 2" is
  two games, and the panel prints that number rather than a percentage.
- **What a defense allows** is team totals given up per game this season,
  ranked among teams that have played (competition ranking), with the game
  count beside it — no position split, because the box score's position
  ("G", "F", "C") is too coarse to rank against.
- The runner marks a day scanned only once every game on it is final and
  stored, so a late game or a capped run is picked up next time.
- **Preseason games never count.** ESPN marks the season on each
  **event** (`season.type`, 1 = preseason) — a board fetched for a date
  carries no top-level season at all (probed Oct 23). Preseason games are
  skipped, and a day of nothing else is marked scanned with nothing stored:
  exhibition minutes are not the sample a line is set against. The first
  version checked the board instead, found nothing, and its first live run
  stored 50 preseason box scores (Oct 9–17); the store's `VERSION` was
  bumped to discard them and the runner rebuilt the season.

## Best 2: high-probability legs, two different games (Nov 23)

Owner: *"go more in depth on my picks — we want to look for high
probability"*, then *"we always have to pick 2 from different games for
each sport"*. Built client-side in `mobile.js` (`pairCard`) for NFL,
College and NBA. Measured: each player's real games this season. Chosen,
and the owner's to overrule:

- **A leg's line is the highest .5 line the player went over in at least
  80% of this season's games** (`PAIR_TARGET`). Lines end in .5 so no game
  sits on the line. "80%" is a past rate, not a forecast; a role change
  (new starter, injury return) makes it stale, which is why the football
  model's chance is shown beside it as a second opinion.
- **Minimum games this season**: 5 for NFL and College, 8 for the NBA
  (`PAIR_MIN_GAMES`). Fewer and the rate is noise.
- **Markets**: football passing yds/TDs/completions/attempts, receiving
  yds, receptions, rushing yds/attempts, rush + rec yds; NBA points,
  rebounds, assists, PRA. Interceptions and TD scorers are left out.
  Completions and attempts only count games logged since Oct 8
  (`gamelogs.KEEP_LATER`).
- **Ranking**: hit rate first, then the model's chance (football only),
  then more games. The pair is the top leg plus the best leg from a
  **different game**.
- **"Both hit"** multiplies the two hit rates. That is fair for two
  different games, which do not move together; it would not be for two
  legs from the same game.
- **A typed line replaces the safe line** for that player and market, on
  whichever side (More/Less) his games favour, so the app's real line is
  what gets ranked. It re-ranks when the box loses focus.
- **Left off**: any player carrying an injury flag (football) or an ESPN
  status (NBA), and any game that has already started.

## Player history: a hit-rate chart against a line (Dec 1)

Owner, with a prop-research site's player screen: *"incorporate into our
picking tools to help me see what I should choose based on previous
games"*. Built from the app's own game logs (`mobile.js rsCard`); nothing
is taken from that site. Measured: every bar is one real game. Chosen:

- **The opening line** is the one typed on the player's row; otherwise
  the 80% line Best 2 uses; it steps by 0.5 and the steps are saved as
  his typed line, so Best 2 re-ranks on it.
- **The opening side** is whichever his games this season favour at that
  line.
- **Last 5 / Last 10 run across both seasons**, newest last. Early in a
  season that leans on last year's role; the season chips split it.
- **"vs opp"** is every logged game against this week's opponent, both
  seasons — usually one to three games, so read the count, not the %.
- **Green/red are fixed colours**, not theme tokens, so a hit looks the
  same in all 34 themes; each bar also prints its number and the log
  carries a ✓/✗, so colour is never the only signal.
- **Second column** in the log: targets for catches and receiving yards,
  carries for rushing, pass attempts for passing (only games logged since
  Oct 8), minutes for the NBA.
- The NBA payload gained `gm` (day, opponent, minutes per game) so the
  chart can label its bars; home/away is not in any log, so no home/away
  split is offered.
