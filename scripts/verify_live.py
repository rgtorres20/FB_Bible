"""Live-production verification: everything fixed must stay fixed.

CI proves the code; this proves the deployment. It runs on a schedule from
GitHub Actions and asserts against the real site, so a regression emails the
owner instead of waiting to be noticed in the app -- the failure mode this
project exists to kill is exactly "looked fine, was stale".

stdlib only: the job should never fail because of its own dependencies.
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import re
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

CENTRAL = ZoneInfo("America/Chicago")

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _skin_literal(name: str):
    """A module-level literal out of `app/feeds/skin.py`, read with `ast`.

    Read rather than imported, and that is not fussiness. This script runs
    on a bare runner with nothing pip-installed, so `from app.feeds import
    skin` pulls in `app/feeds/__init__.py`, which imports the poller,
    which imports httpx, which is not there -- it crashed the entire
    watchdog on the first run after the page list was centralised, one
    second in, before a single check.

    Being stdlib-only is what lets this check a deployment without
    building an environment first, so the single source of truth has to be
    reached without importing the package. `scripts/lint_docs.py` reads
    the same file the same way for the same reason.
    """
    tree = ast.parse((REPO_ROOT / "app" / "feeds" / "skin.py").read_text(encoding="utf-8"))
    for node in tree.body:
        target = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target = node.target.id
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            first = node.targets[0]
            target = first.id if isinstance(first, ast.Name) else None
        if target == name and getattr(node, "value", None) is not None:
            return ast.literal_eval(node.value)
    raise SystemExit(f"skin.{name} not found -- it moved or was renamed")


SERVED_PAGES = tuple(str(p) for p in _skin_literal("SERVED_PAGES"))
OWNER_ONLY = frozenset(str(p) for p in _skin_literal("OWNER_ONLY"))

# Overridable so the same 35 checks can be pointed at a preview deployment.
# `or` rather than a get() default: an unset workflow input arrives as an
# empty string, which must not silently blank the URL.
BASE = os.environ.get("FBBIBLE_BASE") or "https://fb-bible-torro2.vercel.app"

# The cron is configured every 15 minutes but GitHub delivers roughly hourly
# on free public repos; three hours means "genuinely broken", not "jittery".
MAX_FEED_AGE = timedelta(hours=3)

# The community consensus is pushed nightly, and GitHub's shared scheduler
# delivers roughly a fifth of what is asked (measured in sync-feeds.yml) --
# so one slipped night is jitter and three days is "genuinely broken".
# Chosen, not measured: docs/ASSUMPTIONS.md.
MAX_CONSENSUS_AGE = timedelta(days=3)

failures: list[str] = []
passes: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    (passes if ok else failures).append(f"{label}{': ' + detail if detail else ''}")
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{': ' + detail if detail else ''}")


# Passes the /app login gate once the owner enables it; blank means the
# watchdog checks the open app exactly as before. Never printed.
_SYNC_TOKEN = os.environ.get("FBBIBLE_SYNC_TOKEN", "")


def get(path: str) -> bytes:
    headers = {"User-Agent": "FBBible-verify/1.0"}
    if _SYNC_TOKEN:
        headers["X-Sync-Token"] = _SYNC_TOKEN
    req = urllib.request.Request(BASE + path, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def get_json(path: str) -> dict | list:
    return json.loads(get(path))


def post_json(path: str) -> tuple[int, dict]:
    """(status, body) for an anonymous POST. Used to prove an endpoint is
    actually wired -- a missing dependency in the deployed bundle shows up
    here as a 500 rather than as a button that fails in someone's hand."""
    req = urllib.request.Request(
        BASE + path,
        data=b"",
        headers={"User-Agent": "FBBible-verify/1.0", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except Exception:  # noqa: BLE001 - a malformed body is still "not wired"
        return 0, {}


def anon_status(path: str) -> int:
    """Status code for a request carrying NO sync token, redirects not
    followed -- the only way to prove the login gate actually closes for
    a stranger rather than merely reporting that it is on."""

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # noqa: D102
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "FBBible-verify/1.0"})
    try:
        with opener.open(req, timeout=60) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def main() -> int:
    print(f"verifying {BASE} at {datetime.now(UTC).isoformat()}\n")

    # --- server configuration ---------------------------------------------
    health = get_json("/health")
    check("health.status", health.get("status") == "ok")
    check("health.token_store is redis", health.get("token_store") == "redis")
    check("health.encryption configured", health.get("encryption_configured") is True)
    # The access list (password hashes) and each person's own layer
    # (documents, ranking lists, league settings) are both encrypted at
    # rest since Aug 24. Checked live because the fallback is silent from
    # the outside: with no key the store writes plaintext and every page
    # behaves identically. This field is the only external evidence.
    check(
        "the access list and personal data are encrypted at rest",
        health.get("stored_data_at_rest") == "encrypted",
        f"stored_data_at_rest={health.get('stored_data_at_rest')!r}",
    )
    check("health.frontend ready", health.get("frontend_ready") is True)
    # Reported, not asserted -- the same run has to serve both stages. What
    # matters is that a preview says "preview": that is what raises the BETA
    # badge, and a preprod indistinguishable from prod is how you edit the
    # wrong one during a draft.
    stage = health.get("stage", "?")
    print(f"  INFO  stage: {stage}  branch: {health.get('branch') or '(none reported)'}")
    if stage == "preview":
        served_early = get("/app/").decode("utf-8", errors="replace")
        check("preview wears the BETA badge", 'id="fb-stage-badge"' in served_early)

    # --- the news pipeline actually updates -------------------------------
    feeds = get_json("/api/feeds?limit=1")
    check("feed has items", feeds.get("total", 0) > 50, f"total={feeds.get('total')}")

    polled = feeds.get("polled_at")
    age = None
    if polled:
        age = datetime.now(UTC) - datetime.fromisoformat(polled)
    check(
        "feed polled recently",
        age is not None and age < MAX_FEED_AGE,
        f"age={age}" if age else "no polled_at",
    )

    sources = feeds.get("sources", {})
    check("all sources present", len(sources) >= 6, f"got {len(sources)}")
    for key, status in sorted(sources.items()):
        if status.get("state") != "FAILED":
            check(f"source {key} healthy", True, status.get("state", "?"))
            continue
        # One missed poll is jitter — publishers refuse a request now and
        # then, and the sync overwrites status wholesale, so the old
        # check turned every transient refusal into a red watchdog
        # (GAP_REVIEW). Fatal only when the source has ALSO not answered
        # within its own freshness budget: failed now AND silent past
        # budget is a dead feed, not a bad minute.
        budget = timedelta(hours=status.get("budget_hours") or 24)
        try:
            ok_age = datetime.now(UTC) - datetime.fromisoformat(str(status.get("last_ok_at")))
        except ValueError:
            ok_age = None
        check(
            f"source {key} healthy",
            ok_age is not None and ok_age <= budget,
            f"failed this poll, last answered {ok_age} ago (budget {budget})"
            if ok_age is not None
            else "failed this poll, and no recorded success to fall back on",
        )

    # --- what the page actually receives ----------------------------------
    page_data = get_json("/app/data/feeds.json")
    check("page news is the live overlay", len(page_data.get("news", [])) > 25)
    # Newest first (owner request Aug 20): the wire entries' rendered times
    # must be non-increasing. Times carry no year, so pairs that cross a
    # month boundary are skipped rather than misjudged.
    wire_times = []
    for entry in page_data.get("news", []):
        if entry.get("kind") == "Wire" and entry.get("link") and entry.get("time"):
            try:
                wire_times.append(datetime.strptime(entry["time"], "%a %b %d · %I:%M %p"))
            except ValueError:
                pass
    in_order = all(
        a >= b for a, b in zip(wire_times, wire_times[1:], strict=False) if a.month == b.month
    )
    check("news reads newest first", bool(wire_times) and in_order, f"{len(wire_times)} stamps")
    check(
        "NBC tab carries live rows",
        any(
            str(entry.get("lean", "")).startswith("Auto:") or entry.get("link")
            for entry in page_data.get("rotowire", [])
        ),
    )
    # The game stack and the weekly stars (owner, Sep 3): both ride the
    # overlay and both are arithmetic over stored feeds, so their absence
    # once the weekly forecast is stored is a real failure -- and their
    # ranking must actually be a ranking.
    stack = page_data.get("game_stack")
    if stack:
        totals = [g["points"][stack["default_league"]]["total"] for g in stack.get("games") or []]
        check(
            "game stack ranks the slate highest first",
            totals == sorted(totals, reverse=True),
            f"{len(totals)} games",
        )
        check(
            "game stack names its forecaster and week",
            bool(stack.get("source")) and bool(stack.get("week")),
        )
        with_top = sum(1 for g in stack.get("games") or [] if g.get("top"))
        print(
            f"  INFO  game stack: {len(totals)} ranked, {with_top} with projected scorers, "
            f"{len(stack.get('uncovered') or [])} uncovered; "
            f"default league {stack['default_league']}"
        )
        moved = sum(1 for g in stack.get("games") or [] if g.get("movement"))
        weather = sum(1 for g in stack.get("games") or [] if g.get("weather"))
        print(f"  INFO  line movement on {moved} games; weather forecast on {weather}")
        # Per-game scenarios on FFBets (owner, Sep 22): every ranked game has
        # projected players, so every one must carry its scenarios block --
        # and nobody flagged out may be offered as a touchdown bet.
        games = stack.get("games") or []
        check(
            "every ranked game carries its FFBets scenarios",
            all(isinstance(g.get("scenarios"), dict) for g in games),
            f"{sum(1 for g in games if g.get('scenarios'))} of {len(games)}",
        )
        out_flags = {"Out", "IR", "PUP", "Sus", "NA", "Doubtful", "DNR"}
        offered_out = [
            p["name"]
            for g in games
            for p in (g.get("scenarios") or {}).get("touchdowns") or []
            if p.get("injury") in out_flags
        ]
        check("no flagged-out player is offered as a TD bet", not offered_out, str(offered_out))
        # Sep 24: the per-game market tabs read each player's prop line.
        with_props = sum(1 for g in games if (g.get("scenarios") or {}).get("props"))
        check(
            "every ranked game lists its players' prop lines",
            with_props == len(games),
            f"{with_props} of {len(games)}",
        )
        check(
            "every ranked game carries a kickoff the game strip can order by",
            all(g.get("kickoff_iso") for g in games),
        )
        # Sep 24: the over/under chance reads a spread measured from last
        # season's box scores, built a few weeks per sync. Absent is honest
        # for the first few hours; once present, every coefficient must be
        # a plausible game-to-game swing -- a field-name mismatch would
        # measure zeros and claim nothing, or measure nonsense.
        measured = (stack.get("spreads") or {}).get("markets") or {}
        if measured:
            cvs = {
                f"{stat}/{pos}": cell["cv"]
                for stat, by_pos in measured.items()
                for pos, cell in by_pos.items()
            }
            check(
                "over/under spreads are plausible game-to-game swings",
                all(0.1 < cv < 1.5 for cv in cvs.values()),
                ", ".join(f"{k} {v}" for k, v in sorted(cvs.items())),
            )
            check(
                "over/under spreads cover the markets the panel offers",
                {"pass_yd", "rush_yd", "rec_yd", "rec"} <= set(measured),
                ", ".join(sorted(measured)),
            )
        else:
            print("  INFO  over/under spreads not measured yet (built a few weeks per sync)")
        # Sep 24: the stats behind each pick -- real game logs and what each
        # defense allowed. Built a few weeks per sync, so absent is honest
        # for the first hours; present, a log must be a list of real weeks.
        logged = [
            p for g in games for p in (g.get("scenarios") or {}).get("props") or [] if p.get("log")
        ]
        props_total = sum(len((g.get("scenarios") or {}).get("props") or []) for g in games)
        print(f"  INFO  prop rows with a game log: {len(logged)} of {props_total}")
        if logged:
            check(
                "game logs are real weeks, not placeholders",
                all(
                    1 <= gm.get("w", 0) <= 18
                    for p in logged
                    for season in p["log"].values()
                    for gm in season
                ),
            )
        # Oct 8 ("expand FFBets"): the week's best bets and each game's
        # injury report. Both are read off the same payload, so both must
        # be present whenever the stack is -- and the best bets, like the
        # TD list, may never offer a man flagged out.
        best = stack.get("best")
        check("FFBets carries the week's best bets", isinstance(best, dict))
        best_out = [
            r["name"]
            for r in (best or {}).get("td", []) + (best or {}).get("matchups", [])
            if r.get("injury") in out_flags
        ]
        check("no flagged-out player is offered as a best bet", not best_out, str(best_out))
        check(
            "every ranked game carries its injury report",
            all(isinstance((g.get("scenarios") or {}).get("injuries"), dict) for g in games),
        )
        hurt = sum(
            len(v) for g in games for v in (g.get("scenarios") or {}).get("injuries", {}).values()
        )
        touched = sum(
            1
            for g in games
            for p in (g.get("scenarios") or {}).get("props") or []
            if p.get("impact")
        )
        print(
            f"  INFO  flagged starters across the slate: {hurt}; "
            f"prop rows with an injury note: {touched}"
        )
        with_matchup = sum(1 for g in games if (g.get("scenarios") or {}).get("allowed"))
        print(f"  INFO  games carrying a defense matchup: {with_matchup} of {len(games)}")
        stacks = sum(1 for g in games if (g.get("scenarios") or {}).get("stack"))
        print(f"  INFO  FFBets scenarios: {stacks} of {len(games)} games carry a stack")
    else:
        print("  INFO  game stack absent (no weekly forecast stored yet, or no slate)")
    # Travel and rest (Oct 10): the schedule the runner pushes a week at a
    # time. Absent is honest until the first push; present, every read must
    # point at a real opponent, and a mapped trip must be a plausible
    # distance -- a coordinate typo reads as a 9,000-mile trip to Detroit.
    trips = page_data.get("travel")
    if trips:
        teams_read = trips.get("teams") or {}
        check(
            "travel reads cover the league",
            len(teams_read) >= 28,
            f"{len(teams_read)} teams with a game ahead",
        )
        miles = [r["trip_miles"] for r in teams_read.values() if r.get("trip_miles") is not None]
        check(
            "every mapped trip is a plausible distance",
            all(0 <= m <= 10000 for m in miles),
            f"max {max(miles) if miles else 0}",
        )
        edges = sum(1 for e in (trips.get("games") or {}).values() if e)
        print(
            f"  INFO  travel: {len(trips.get('games') or {})} games read, {edges} with a rule edge"
        )
    else:
        # Not INFO any more (Oct 13): the runner pushes a schedule on every
        # sync, so an absent block means something deleted it. It read as
        # INFO for three days while every sync wiped the pushed weeks.
        check("travel is served (the runner pushes a schedule every sync)", False, "absent")
    # College FFBets (Sep 26): the top-25 slate the runner pushes, with the
    # season's box scores behind it. Absent is honest until the first push;
    # present, every game must involve a ranked team and every player row
    # must be a season average with the games it rests on.
    cfb = page_data.get("cfb_stack")
    if cfb:
        cfb_games = cfb.get("games") or []
        check(
            "college slate is top-25 games only",
            bool(cfb_games) and all(g.get("ranks") for g in cfb_games),
            f"{len(cfb_games)} games",
        )
        cfb_rows = [p for g in cfb_games for p in (g.get("scenarios") or {}).get("props") or []]
        check(
            "college rows rest on real games",
            all(p.get("log", {}).get("26") for p in cfb_rows),
            f"{len(cfb_rows)} player rows",
        )
        check(
            "college numbers say they are averages, not projections",
            "not projections" in (cfb.get("source") or ""),
        )
        print(
            f"  INFO  college: Wk {cfb.get('week')} · {len(cfb_games)} top-25 games · "
            f"{cfb.get('games_logged')} box scores stored · "
            f"{len(cfb.get('uncovered') or [])} games with no boxes yet"
        )
    else:
        print("  INFO  college slate absent (no push yet)")
    # NBA FFBets (Oct 23): points, rebounds and assists from real games.
    # The runner pushes every sync, so absent is a failure, not INFO -- the
    # travel schedule read as INFO for three days while a sync wiped it.
    nba_stack = page_data.get("nba_stack")
    if nba_stack:
        nba_games = nba_stack.get("games") or []
        nba_rows = [
            p for g in nba_games for side in (g.get("players") or {}).values() for p in side
        ]
        today = datetime.now(ZoneInfo("America/Chicago")).date().isoformat()
        # A finished slate is honest when nothing is scheduled ahead (the
        # All-Star break, the offseason) -- so long as the runner is alive.
        try:
            nba_age = datetime.now(UTC) - datetime.fromisoformat(nba_stack.get("fetched_at") or "")
        except ValueError:
            nba_age = timedelta(days=99)
        nothing_ahead = all(g.get("state") == "post" for g in nba_games) and nba_age < timedelta(
            hours=6
        )
        check(
            "the NBA slate is today's or ahead, not a stale day",
            bool(nba_games) and ((nba_stack.get("day") or "") >= today or nothing_ahead),
            f"{nba_stack.get('day')} · {len(nba_games)} games · fetched {nba_age} ago",
        )
        check(
            "every NBA row rests on real games",
            all(
                (p.get("this") or p.get("last"))
                and len((p.get("g") or {}).get("this") or [])
                == ((p.get("this") or {}).get("n") or 0)
                for p in nba_rows
            ),
            f"{len(nba_rows)} player rows",
        )
        check(
            "no player ESPN lists Out is offered on an NBA market",
            not [p["name"] for p in nba_rows if p.get("status") == "Out"],
        )
        check(
            "NBA numbers say they are averages, not projections",
            "not projections" in (nba_stack.get("source") or ""),
        )
        with_last = sum(1 for p in nba_rows if p.get("last"))
        print(
            f"  INFO  nba: {nba_stack.get('day')} · {len(nba_games)} games · "
            f"{nba_stack.get('boxes')} box scores stored · {with_last} of {len(nba_rows)} rows "
            f"carry last season's log · injuries {nba_stack.get('injuries_as_of') or 'none'}"
        )
    else:
        check("the NBA slate is served (the runner pushes one every sync)", False, "absent")
    stars = page_data.get("weekly_stars")
    if stars:
        check(
            "weekly stars cover the started positions",
            bool(stars.get("positions")),
            ", ".join(stars["positions"]),
        )
        idp = [p for p in stars["positions"] if p in ("LB", "DB", "DL")]
        print(
            f"  INFO  weekly stars: {len(stars['positions'])} positions, "
            f"IDP groups: {', '.join(idp) or 'none yet'}"
        )
    else:
        print("  INFO  weekly stars absent (no weekly forecast stored yet)")

    meta = {m.get("feed"): m for m in page_data.get("meta", [])}
    news_as_of = meta.get("News & posts", {}).get("asOf", "")
    # asOf is naive Central ("2026-08-15T02:27"); yesterday's date means the
    # overlay stopped stamping. Central is UTC-5/6, so compare against a
    # generously-lagged UTC date rather than converting.
    lagged = f"{datetime.now(UTC) - timedelta(hours=30):%Y-%m-%d}"
    check("Data health stamp updates", news_as_of[:10] >= lagged, news_as_of)

    # Reported, not asserted. Verdicts are best-effort: the job exits 0 on a
    # rate limit or a missing key, so a zero hour is legitimate and failing
    # here would cry wolf. But a permanent break used to be invisible -- and
    # a sync bug silently deleted every verdict for a day before anyone
    # noticed -- so the count belongs in the log either way.
    drafted = sum(1 for e in page_data.get("news", []) if str(e.get("impact", "")).startswith("AI"))
    print(f"  INFO  AI-drafted verdicts on the news tab: {drafted}")

    # --- live draft-prep surfaces (Aug 15) ---------------------------------
    scout = page_data.get("scout", [])
    check(
        "Scout finds are live-generated",
        bool(scout)
        and any("FFC" in e.get("src", "") or "Sleeper rank" in e.get("src", "") for e in scout),
        f"{len(scout)} cards",
    )
    vegas_rows = page_data.get("vegas", [])
    check("Vegas slate present", len(vegas_rows) >= 8, f"{len(vegas_rows)} games")
    wk = page_data.get("weekrev") or {}
    check(
        "Week review carries live scores",
        len(wk.get("games") or []) >= 4 and bool(wk.get("stars")),
        wk.get("week_label") or wk.get("week") or "absent",
    )
    # The high-performer column, measured (Aug 27): once the shown week has
    # finished games, the stars must be Sleeper's box scores rather than
    # the Aug-14 curated seed. A week with no finals keeps the seed
    # honestly, and the two labels Sleeper cannot number (the HOF week,
    # playoffs) are exempt rather than failed -- the mapping refuses them
    # on purpose (app/feeds/weekrev.py).
    wk_label = str(wk.get("week") or "")
    wk_mappable = wk_label.startswith("Week ") or (
        wk_label.startswith("Preseason Week ") and wk_label != "Preseason Week 1"
    )
    wk_finals = sum(
        1 for g in wk.get("games") or [] if str(g.get("status", "")).startswith("FINAL")
    )
    wk_stars = wk.get("stars") or []
    wk_measured = bool(wk_stars) and all("Sleeper box scores" in s.get("src", "") for s in wk_stars)
    if wk_mappable and wk_finals:
        star_src = wk_stars[0].get("src", "none") if wk_stars else "no stars"
        check(
            "week review performers are measured once games finish",
            wk_measured,
            f"{wk_finals} finals · src {star_src}",
        )
    else:
        print(
            f"  INFO  week review performers: {'measured' if wk_measured else 'curated'}"
            f" · {wk_finals} finals · {wk_label or 'no live week'}"
        )
    check(
        "Vegas slate marked live in Data health",
        "live" in meta.get("Vegas lines", {}).get("source", ""),
    )
    # The push died on import for a day in August and every check here
    # still passed: the slate count is served from storage, and the
    # "marked live" check reads a string the code wrote unconditionally.
    # Nothing looked at the AGE. Data health now carries the slate's real
    # fetched_at, so out here it is one subtraction.
    vegas_as_of = meta.get("Vegas lines", {}).get("asOf") or ""
    slate_age_h = None
    if vegas_as_of:
        try:
            stamped = datetime.strptime(vegas_as_of, "%Y-%m-%dT%H:%M").replace(tzinfo=CENTRAL)
            slate_age_h = round((datetime.now(CENTRAL) - stamped).total_seconds() / 3600, 1)
        except ValueError:
            slate_age_h = None
    check(
        "Vegas slate is actually fresh, not just present",
        slate_age_h is not None and slate_age_h < 6,
        f"{slate_age_h}h old" if slate_age_h is not None else f"unreadable stamp {vegas_as_of!r}",
    )
    # Aug 24: vegas.py pinned week=1 on every fetch, so from Week 2 on ESPN
    # would keep answering with Week 1 and the slate would carry a current
    # stamp over games already played -- fresh timestamp, wrong games, which
    # the age check above cannot see because the FETCH really was recent.
    #
    # First written as a second call to ESPN's scoreboard, comparing its week
    # number to the served one. That was wrong twice over: ESPN 403s the
    # GitHub runner (so the check skipped, and a skipped check reads as
    # green), and asking the same API the app asks proves only that two
    # calls agree, not that the games are current.
    #
    # The slate's own kickoff timestamps are the better oracle. They are the
    # thing that would be stale, they need no third party, and they fail the
    # way the bug fails: a Week 1 slate served in October is a list of games
    # whose kickoffs are all weeks in the past.
    kicks = []
    for row in vegas_rows:
        raw = (row.get("kickoff") or "").replace("Z", "+00:00")
        try:
            kicks.append(datetime.fromisoformat(raw))
        except ValueError:
            continue
    if kicks:
        newest = max(kicks)
        if newest.tzinfo is None:
            newest = newest.replace(tzinfo=UTC)
        days = (datetime.now(UTC) - newest).total_seconds() / 86400
        # A slate is a whole week, so its LAST game is normally ahead of us.
        # The window allows for the hours between a Monday night finish and
        # ESPN rolling over to the next week -- but not for a slate that has
        # been over for a week, which is the bug.
        check(
            "the Vegas slate is games still ahead, not a pinned Week 1",
            days < 3,
            f"newest kickoff on the slate was {days:.1f} days ago ({newest:%Y-%m-%d})",
        )
        print(f"  INFO  slate: {len(kicks)} kickoffs, newest {newest:%Y-%m-%d %H:%MZ}")
    else:
        # Not a pass. The odds table ignores `kickoff`, so it could go empty
        # without any other check noticing, and this one would then be
        # quietly unable to run -- the skipped-check failure again.
        check(
            "the Vegas slate carries kickoff times to check",
            False,
            f"{len(vegas_rows)} games, none with a readable kickoff",
        )

    cheat = get("/app/cheatsheet").decode("utf-8", errors="replace")
    check(
        "cheat sheet serves the live board",
        "QBs above this market" in cheat and "Blend" in cheat,
    )

    # The top-300 alert board: one row per ranked player, wire-checked, with
    # machine lines labelled by author. Population needs the player index,
    # which the hourly sync keeps warm -- fewer than 250 rows means the
    # surface has degraded to its honest empty state.
    top300 = get("/app/alerts300").decode("utf-8", errors="replace")
    check("top-300 alert board serves", "Top-300 alert board" in top300)
    check(
        "top-300 board is populated",
        top300.count("<tr>") >= 250,
        f"{top300.count('<tr>')} rows",
    )
    check("top-300 board credits Sleeper", "data: Sleeper" in top300)
    drafted300 = top300.count("AI draft:")
    print(f"  INFO  AI-drafted lines on the top-300 board: {drafted300}")
    # Same best-effort rule as verdicts: the capsule and mover-read jobs
    # exit 0 on a rate limit or missing key, so zero is a legitimate hour --
    # but a silent wipe or a permanently dead job shows up as a count stuck
    # at zero, which is why the numbers belong in the log.
    angles = top300.count("AI angle:")
    print(f"  INFO  AI player capsules on the top-300 board: {angles}")

    # The IDP draft board: serving is asserted; population is reported --
    # it needs the index and stats refetches that follow a deploy, and its
    # empty states are honest about which piece is still missing.
    idp_page = get("/app/idp").decode("utf-8", errors="replace")
    check("IDP draft board serves", "IDP draft board" in idp_page)
    idp_rows = max(idp_page.count("<tr>") - 1, 0)
    print(f"  INFO  IDP board rows: {idp_rows}")
    reads = sum(1 for e in scout if "AI read:" in str(e.get("text", "")))
    print(f"  INFO  AI reads on the ADP mover cards: {reads}")

    # The scoring board (owner, Aug 21: "who would score the most points in
    # each league"). It is arithmetic over stored stats, so the failure
    # that matters is a table of zeroes -- which happens when the stored
    # blob predates the offensive fields and reads as a finding rather than
    # a gap. The page refuses to render one; this checks it did not have to.
    scoring_page = get("/app/scoring").decode("utf-8", errors="replace")
    check("scoring board serves", "Scoring board" in scoring_page)
    # Aug 22: an index outage showed up as four unrelated empty boards and
    # nothing naming the cause. It is one store key, so say so once.
    # Reported unconditionally. The first version of this guarded on
    # `age_hours is not None`, which is None precisely when the index is
    # missing -- so the check skipped itself during the outage it was
    # written for and printed nothing at all.
    health_players = (get_json("/health") or {}).get("players") or {}
    count = health_players.get("count") if isinstance(health_players, dict) else None
    age_h = health_players.get("age_hours") if isinstance(health_players, dict) else None
    check(
        "player index is present",
        bool(count),
        f"{count} players" + (f", {age_h}h old" if age_h is not None else ", age unknown"),
    )
    if age_h is not None:
        check(
            "player index is not being carried forward indefinitely",
            age_h < 48,
            f"{age_h}h since Sleeper last answered",
        )
    # Owner, Aug 26: the sleepers list "choses wrong person". Two active
    # players really do share a name -- Josh Allen is a Buffalo QB and a
    # Jacksonville LB -- and `by_name` was a plain overwrite, so Sleeper's
    # dump order picked the winner. It is a rank tie-break now. Checked
    # live because the fix only reaches a reader once the stored index is
    # rebuilt (INDEX_VERSION 5 forces that on the next sync).
    shared = health_players.get("shared_names") if isinstance(health_players, dict) else None
    check(
        "the index resolves a shared name by rank, not by dump order",
        isinstance(shared, int),
        f"{shared} names contested"
        if isinstance(shared, int)
        else "index predates the Aug 26 tie-break; rebuilds on the next sync",
    )
    if isinstance(health_players, dict) and health_players.get("last_error"):
        # Why it is empty, not just that it is. Reported rather than
        # checked: the failure is upstream and this is the message that
        # says which upstream.
        print(f"  INFO  last index fetch failure: {health_players['last_error']}")
    # `detail` prints on PASS as well as FAIL, so it has to describe what
    # was OBSERVED, never what failure would mean. A green line reading
    # "stored stats predate pass_cmp" is unreadable, and this log is the
    # thing CLAUDE.md says to read instead of the badge.
    stale_fields = "predate the scoring fields" in scoring_page
    check(
        "scoring board is not sitting on stale stat fields",
        not stale_fields,
        "stored stats predate pass_cmp -- the sync has not refetched" if stale_fields else "",
    )
    scoring_rows = max(scoring_page.count("<tr>") - 1, 0)
    check("scoring board is populated", scoring_rows > 0, f"{scoring_rows} rows")
    # The v5 reducer stored every kicker VALUE and no kicker -- the gate
    # required a usage field kickers never hold -- so this board scored a
    # position that did not exist in the data. Six are on the committed
    # draft board and every league starts one.
    check(
        "scoring board lists kickers",
        "<td>K</td>" in scoring_page,
    )
    check(
        "scoring board says the numbers are not a projection",
        "not a projection" in scoring_page,
    )
    # The whole claim of the page: the columns differ because the leagues
    # do. Identical columns would mean the per-league scoring is not being
    # applied -- which would look completely normal on screen.
    #
    # Deduped, and GP excluded: the D/ST table repeats both, so the raw
    # match list read "GP, NDDPL, RED_EYE, BALLAPALOSA, GP, BALLAPALOSA"
    # and a reader cannot tell a repeated column from a duplicated league.
    per_league = sorted(
        {th for th in re.findall(r"<th>([A-Z_]+)</th>", scoring_page) if th != "GP"}
    )
    check(
        "scoring board carries a column per league",
        len(per_league) >= 2,
        ", ".join(per_league) or "none",
    )

    # The edge-over-replacement panel, and the reason it exists: the owner
    # asked whether RED_EYE's quarterbacks deserve their eight-slot head
    # start over NDDPL's. The answer is per-league and comes off real
    # stored production, so the log prints it -- this is the one place the
    # real numbers are visible without a sign-in.
    # The quarterback verdict, trimmed to one line per league on Aug 22
    # after the owner could not follow the fuller panel. The log is still
    # where the real numbers are visible without a sign-in, so it prints
    # what the page decided.
    check("quarterback verdict is on the board", "Quarterback: reach, or wait?" in scoring_page)
    check(
        "the board refuses to call a total an edge",
        "A big total is not an edge" in scoring_page,
    )
    calls = re.findall(
        r"<li><b>([A-Z_]+):</b>\s*(?:a quarterback is your <b>widest edge</b> — worth "
        r"([\d.]+) more than the best (\w+)|<b>don't reach for a quarterback</b> — the "
        r"best (\w+) is worth ([\d.]+) more)",
        scoring_page,
    )
    for name, reach_pts, reach_rival, wait_rival, wait_pts in calls:
        if reach_pts:
            print(f"  INFO  {name}: TAKE a QB early — {reach_pts} clear of the best {reach_rival}")
        else:
            print(f"  INFO  {name}: WAIT on a QB — the best {wait_rival} is worth {wait_pts} more")
    check("every league gets a verdict", len(calls) >= 2, f"{len(calls)} read off the board")

    # The mock draft room: the page must serve with its embedded pool and
    # its honesty framing -- simulated picks are labelled, never sold as a
    # prediction of the real room.
    mock_page = get("/app/mock").decode("utf-8", errors="replace")
    check("mock draft room serves", "Mock draft room" in mock_page)
    check("mock room carries the live pool", "FB_MOCK" in mock_page)
    check("mock room labels its simulation", "Simulated picks are labelled" in mock_page)

    # The login gate: the page must serve, and /health must name the gate's
    # state -- "off" until the owner enables it, then "on"; a lingering
    # "misconfigured" is a half-enable worth seeing in the log.
    login_page = get("/login").decode("utf-8", errors="replace")
    served_login_probe = get("/app/").decode("utf-8", errors="replace")
    # Structural, not cosmetic: this asserted the heading "Owner sign-in"
    # until Aug 24, when the form stopped being the owner's alone and the
    # heading went with it -- and the watchdog failed, correctly, on a
    # stale assertion of its own. A form that posts somewhere and a field
    # to type a secret into is what "the login page serves" actually
    # means; the wording above it is the design's business.
    check(
        "login page serves",
        "action='/login'" in login_page and "name='code'" in login_page,
    )
    check(
        "sign-in asks for a password, not an owner-only code",
        "<label>Password</label>" in login_page and "Owner code" not in login_page,
    )
    check("login offers passkey sign-in", "Sign in with Face ID" in login_page)
    # Proves the WebAuthn dependency survived the deploy: this endpoint
    # imports it, so a bundle that dropped it answers 500 here instead of
    # failing later in someone's hand. The challenge must be real, too.
    code, opts = post_json("/passkey/login/options")
    check(
        "passkey challenge issues",
        code == 200 and len(str(opts.get("challenge", ""))) > 20,
        f"HTTP {code}",
    )
    gate = health.get("app_auth", "?")
    print(f"  INFO  app login gate: {gate}")
    # "http" works on Vercel; "smtp" is configured but will hang there.
    mail = health.get("invite_email", "?")
    print(f"  INFO  invite email transport: {mail}")
    if mail == "smtp" and stage != "local":
        print("  INFO  (SMTP cannot send from Vercel -- set RESEND_API_KEY)")
    if gate == "on":
        # Closed means closed: a stranger with no session and no sync
        # token must be turned away from the app itself, not merely told
        # the gate is on. 303 to /login (HTML) or 401 both count.
        code = anon_status("/app/")
        check("gate turns strangers away", code in (303, 401, 307), f"HTTP {code}")
    elif gate == "misconfigured":
        # Half-set enable: the app stays open by design, but the owner
        # meant to close it -- surface it rather than passing quietly.
        check("app_auth not half-configured", False, "APP_AUTH set without its companions")
    # The personal layer: anonymous (the watchdog has no session) must get
    # the honest ask-to-sign-in page, never someone's data.
    mine_page = get("/app/mine").decode("utf-8", errors="replace")
    check("my-stuff page serves", "My stuff" in mine_page)

    # The pickup board. It renders whatever the live injury flags say, so
    # an empty board is a legitimate answer -- what must never happen is
    # the page failing to serve, or serving without saying which half of
    # it is measured rather than live.
    nextup_page = get("/app/nextup").decode("utf-8", errors="replace")
    # Aug 24: six boards stamped themselves with the time the request was
    # served, which dates the render and not the data -- a board reading
    # from a player index six hours stale still printed "as of now". Each
    # now appends players.age_note(). One board is enough to prove the
    # helper is wired; all six share it.
    check(
        "boards date their data, not the moment they were rendered",
        "player index" in nextup_page and "h old" in nextup_page,
        "stamp carries no player-index age",
    )
    check("next-man-up board serves", "Next man up" in nextup_page)
    check(
        "next-man-up says which half is live",
        "Nothing here is projected" in nextup_page
        or "No starter is currently flagged out" in nextup_page,
    )
    flagged = nextup_page.count("class='row'")
    print(f"  INFO  starters flagged out right now: {flagged}")
    # Owner, Aug 22: "IDPs should be — all draft should be monitored for
    # injuries." Both verified leagues start eight defenders and this
    # board watched none of them. Whether one is hurt today is luck;
    # whether the board can SEE them is what to check.
    covers_idp = "offence and defenders alike" in nextup_page
    check(
        "pickup board covers defenders, not just offence",
        covers_idp or "No starter is currently flagged out" in nextup_page,
        "" if covers_idp else "no rows today, so the copy is not on the page",
    )
    idp_rows = nextup_page.count("assisted tackles") // 2
    print(f"  INFO  defensive rows on the pickup board: {idp_rows}")

    # The scorecard. Its whole value is that it refuses to show a number
    # it cannot back, so the check is that it never prints a rate before
    # there are graded games behind it.
    score_page = get("/app/scorecard").decode("utf-8", errors="replace")
    check("scorecard serves", "Scorecard" in score_page)
    ungraded = "Nothing recorded yet" in score_page or "Nothing graded yet" in score_page
    shows_rate = "hit rate" in score_page.lower()
    # The detail is neutral in both directions on purpose. Written as a
    # failure sentence it printed "printed a rate with nothing graded"
    # next to a PASS -- a green line that reads like a broken one, which
    # is the exact failure mode this whole watchdog exists to avoid.
    check(
        "scorecard shows a rate only when games are behind it",
        shows_rate != ungraded,
        f"rate shown: {shows_rate}; nothing graded: {ungraded}",
    )
    print(f"  INFO  prediction ledger graded yet: {'no' if ungraded else 'yes'}")

    # League settings: same rule as /app/mine -- the watchdog has no
    # session, so it must get the honest ask-to-sign-in page rather than
    # anybody's league. And the built-ins must still be described as the
    # owner's verified settings, not silently editable.
    # The mark. A favicon that 404s is invisible until someone bookmarks
    # the app, and the sign-in page is the one surface that has to
    # introduce the app to a stranger (docs/BRAND.md).
    check("sign-in page leads with the mark", "/app/assets/fsb-logo.svg" in login_page)
    check("sign-in page says what the app is", "What this is" in login_page)
    # Owner, Aug 25: the app is more than draft prep, and the sign-in
    # page said "a draft-prep desk". Checked live because it is the first
    # sentence anyone invited ever reads.
    check(
        "sign-in page is not still selling draft prep alone",
        "all your fantasy needs" in login_page and "A draft-prep desk" not in login_page,
    )
    # The invite email's mark. It loads from /app/icons/, one of the four
    # paths the gate leaves open -- a recipient is not signed in, so a
    # gated path renders a broken image in every inbox. 200 here, not 401.
    code = anon_status("/app/icons/email-mark.png")
    check("the invite email's mark loads without a sign-in", code == 200, f"HTTP {code}")
    # Club themes. The stylesheet is linked by every page, so a 404 here
    # is 33 broken themes and a light-mode app (docs/BRAND.md).
    team_css = get("/app/teams.css").decode("utf-8", errors="replace")
    club_blocks = team_css.count('[data-theme="team"][data-team=')
    check("team themes serve", club_blocks >= 32, f"{club_blocks} palettes")
    check("no club picked still has a palette", ":not([data-team])" in team_css)
    check("app opens on the club theme", "'ww_theme')||'team'" in served_login_probe)

    icon = get("/app/assets/fsb-icon.svg").decode("utf-8", errors="replace")
    check("app icon serves", "</svg>" in icon)

    # Anonymously, which is the only way this means anything. Every check
    # above sends the sync token and therefore walks through the login
    # gate -- so they proved these files EXIST while a signed-out visitor
    # got 401 for the mark, the favicon and the theme stylesheet, and the
    # sign-in page rendered unstyled and logo-less for exactly the people
    # it is for. Existing is not the property that matters here; being
    # fetchable by someone who has not signed in is.
    for label, asset in (
        ("mark", "/app/assets/fsb-logo.svg"),
        ("favicon", "/app/assets/fsb-icon.svg"),
        ("theme stylesheet", "/app/teams.css"),
        ("home-screen icon", "/app/icons/icon-192.png"),
    ):
        code = anon_status(asset)
        check(f"sign-in page can load its {label}", code == 200, f"HTTP {code}")
    # And the allowlist must not have opened anything else.
    for guarded in (
        "/app/",
        "/app/mine",
        "/app/mobile.js",
        "/app/data/feeds.json",
        "/app/data/ranksources.json",
        "/app/data/sleepers.json",
    ):
        code = anon_status(guarded)
        check(f"still gated: {guarded}", code in (303, 401, 307), f"HTTP {code}")
    check("app page carries the icon", "/app/assets/fsb-icon.svg" in served_login_probe)
    # Owner, Aug 22: the logo has to be visible on the app itself, not
    # only in the tab. The lockup is injected into the page's header by
    # `page.header_mark`, and it is white-and-gold artwork, so the check
    # is both halves: the mark is there AND it is on its own navy ground
    # (docs/BRAND.md). A missed anchor drops both silently.
    check("app page shows the mark", "/app/assets/fsb-logo.svg" in served_login_probe)

    # Owner, Aug 25: "put a link on main page for MINE". /app/mine had no
    # route from the app page -- which is also why its trailing-slash 404
    # went unnoticed, since nobody could reach it the easy way to try.
    check("app page links to My stuff", 'href="/app/mine"' in served_login_probe)
    navy = served_login_probe.find("background:#0B1A36")
    lockup = served_login_probe.find('<img src="/app/assets/fsb-logo.svg"')
    check(
        "the app page's mark sits on navy",
        # No tag opens between the navy ground and the image, so the
        # navy is the mark's own wrapper rather than something further up.
        0 <= navy < lockup and "<" not in served_login_probe[navy:lockup],
    )

    lg_page = get("/app/leagues").decode("utf-8", errors="replace")
    check("league settings page serves", "League settings" in lg_page)
    check(
        "league settings ask for a sign-in rather than guessing",
        "Sign in" in lg_page and "Add a league" not in lg_page,
    )
    # The boards fall back to the owner's verified two for a visitor with
    # no leagues of their own -- which is exactly what the watchdog is.
    check("IDP board keeps its verified columns", "NDDPL '25" in idp_page)
    check("mock room offers the verified leagues", '"NDDPL"' in mock_page)

    # Every board must offer a way back. In the installed PWA there is no
    # address bar, so a page whose only exit is a buried text link is a
    # dead end -- the owner hit exactly that after picking a club theme
    # (Aug 21). The unit test covers what the app RENDERS; this covers
    # what it actually SERVES, which is a different claim: a page can
    # render its bar and still be broken by a route or a gate.
    # The list lives in app/feeds/skin.py, which owns the home bar itself.
    # It used to be duplicated here, and on Aug 21 it drifted exactly as
    # you would expect: /app/scoring was added to the unit test's copy and
    # not to this one, so the new page rendered its way home and nothing
    # checked that it served one.
    for path in SERVED_PAGES:
        # An owner-only page bounces this script to /login, because a
        # watchdog is not the owner. Asserting a home bar there would fail
        # a page that is working exactly as designed -- and it did, the
        # first run after the page list was centralised. What is checkable
        # from out here is that it bounces at all, which is the claim that
        # matters; the rendered bar is covered signed in and signed out by
        # tests/test_navigation.py.
        # A trailing slash 404'd on all eleven (owner, Aug 25). The
        # StaticFiles mount matches the /app prefix, so Starlette's
        # slash-redirect never fires and StaticFiles answers 404 instead.
        # Checked live and per page: /app/ IS a real page, so the app
        # teaches the slash, and a PWA or an autocomplete adds one unasked.
        code = anon_status(path + "/")
        check(f"a trailing slash still reaches {path}", code != 404, f"HTTP {code}")

        if path in OWNER_ONLY:
            code = anon_status(path)
            check(f"owner-only, turns others away: {path}", code in (303, 307, 401), f"HTTP {code}")
            # Owner, Aug 25: delete a user outright, not just revoke.
            # Remove left their documents, ranking lists and league
            # settings in the store forever, so re-adding an address
            # handed the next holder everything the last one wrote.
            # Probed as a POST: a GET on a POST-only route answers 405
            # whether the route is guarded or not.
            if path == "/app/access":
                code_del, _ = post_json("/app/access/delete")
                check(
                    "the delete control refuses a stranger",
                    code_del in (303, 401),
                    f"HTTP {code_del}",
                )
            continue
        page = get(path).decode("utf-8", errors="replace")
        check(
            f"way back to the app from {path}",
            "class='fsb-home' href='/app/'" in page,
        )
        # Owner, Aug 21: "my fab logo should be on all pages." Two
        # separate things -- the tab icon in the head and the mark the
        # home bar shows -- and the heads had drifted apart before they
        # were generated from one place.
        check(
            f"mark on {path}",
            "/app/assets/fsb-icon.svg" in page and "/app/assets/fsb-mark.svg" in page,
        )
        # Found while fixing the logo: three pages never read ww_theme,
        # so they ignored the club the user picked.
        check(f"{path} wears the picked theme", "ww_theme" in page)

    # Team defenses. The D/ST board only renders for a signed-in user
    # whose league starts a DEF slot, which the watchdog can never be --
    # so what it checks is the thing underneath: that the weekly stats
    # refetch actually stored the 32 team-defense lines, and that every
    # one of them carries a points-allowed ladder accounting for all its
    # games. Ranking from a partial ladder is the failure this guards.
    dst = json.loads(get("/api/defenses"))
    total, complete = dst.get("total", 0), dst.get("complete", 0)
    check("team defenses stored", total >= 32, f"{total} stored")
    check(
        "every defense has a full points-allowed ladder",
        total > 0 and complete == total,
        f"{complete} of {total}",
    )

    # --- the served page carries tonight's fixes --------------------------
    served = get("/app/").decode("utf-8", errors="replace")
    check("mobile stylesheet injected", 'href="mobile.css"' in served)
    # The mode picker is My team / Dark / Light now (owner, Aug 21). The
    # hand-written Cowboys and Titans options are gone on purpose -- they
    # were the first two of the 32 clubs and stopped being special.
    check(
        "mode picker offers My team, Dark and Light",
        '<option value="team">' in served
        and '<option value="dark">' in served
        and '<option value="light">' in served,
    )
    check("menu script injected", 'src="mobile.js"' in served)
    check("FFBets lands on Predictions", 'gdMode: "predict",' in served)
    # The TD leans' forecast clause (Aug 27): Rotowire's Wk 1 number via
    # Sleeper, appended beside the owner's lean. Hard checks, per the rule
    # that a gone-live surface must not quietly revert: the store keeps
    # the last good forecast on a failed refetch, so absence means the
    # pipeline broke, not that Sleeper had a slow hour.
    # Past Week 1 the rows are the week's forecast picks (Sep 22), which
    # carry the forecast in their own "why" -- so the check follows the
    # week the tab shows rather than insisting on Week 1's clause.
    picks_week = re.search(r"Week (\d+) touchdown picks", served)
    check(
        "TD rows carry the week's forecast",
        "Wk 1 forecast:" in served
        or bool(picks_week and f"in Wk {picks_week.group(1)} " in served),
        f"picks for Week {picks_week.group(1)}" if picks_week else "Week 1 leans",
    )
    check(
        "FFBets forecasts marked live in Data health",
        "TD-prop forecasts" in meta.get("FFBets salaries/projections", {}).get("source", ""),
        meta.get("FFBets salaries/projections", {}).get("source", "row missing"),
    )
    # Owner, Aug 25: the Yahoo sign-in card comes off until Yahoo's
    # fantasy-access approval lands. Checked live because a control that
    # cannot succeed costs somebody a session of trying, and the panel
    # returning is a design-resync away.
    check(
        "Yahoo sign-in controls are off the UI",
        "Connect Yahoo" not in served and "{{ yahooConnect }}" not in served,
    )
    check("the missing Yahoo panel explains itself", "fantasy-access approval" in served)
    # Strict on purpose: once the live board has shipped, a revert to the
    # curated openers means the odds pipeline is stale -- a true failure.
    check("vegas table rebound to live data", "vegas: (F.vegas || VEGAS)," in served)
    check("Vegas lines are live", "Live via ESPN" in served)
    # Week 1's leans track the line by adjusting their confidence; the
    # later weeks' picks put the line beside the forecast instead
    # ("Vegas implies ...", from gamestack.lean_clauses).
    #
    # Oct 6-7: failed twice right after Monday night, when the slate had
    # rolled to a week ESPN had posted no odds for yet. The clause said
    # "no line posted", which is the truth -- so it passes only when the
    # stored slate really carries no implied total, never as a blanket
    # alternative to the line.
    lines_posted = any((g.get("implied") or {}) for g in (stack or {}).get("games") or [])
    check(
        "TD rows track live lines",
        "confidence adjusted" in served
        or (
            picks_week is not None
            and ("Vegas implies" in served or (not lines_posted and "no line posted" in served))
        ),
        "slate has lines" if lines_posted else "no lines posted on the slate yet",
    )
    check("Week 1 schedule is live", "live kickoff times" in served)
    # Best-effort like every AI count: zero is a legitimate hour, a count
    # stuck at zero is the signal worth having in the log.
    game_previews = served.count("AI preview:")
    print(f"  INFO  AI matchup previews on the schedule tab: {game_previews}")
    # The draft board's ADP column: real numbers, and no consumer left
    # reading the old derived round.pick string.
    check("draft board carries live ADP", "const FB_LIVE_ADP = " in served)
    check("no consumer reads the derived ADP", "parseFloat(b.adp)" not in served)
    # What the two market columns actually say.
    #
    # Probed live 2026-08-22 (probe runs 13/14): FFC echoes the `teams`
    # parameter in its meta and then serves the SAME pool for both sizes
    # -- 7,288 drafts, 266 players, identical window, at teams=10 and
    # teams=12 alike. So the per-league column is real code over an
    # undifferentiated source, and every player reads the same in both
    # leagues today. That is the source's business, not a bug here, and
    # the machinery is right the day FFC does differentiate.
    #
    # Reported, never asserted, and deliberately phrased as "columns"
    # rather than "markets": `live_adp` falls back to the blend for a
    # size a player is missing from, so a10/a12 are always populated and
    # a count of them proves nothing about coverage.
    live_adp = re.search(r"const FB_LIVE_ADP = (\{.*?\});\n", served, re.S)
    if live_adp:
        rows = json.loads(live_adp.group(1))
        pairs = [
            (n, v["a10"], v["a12"])
            for n, v in rows.items()
            if isinstance(v.get("a10"), int | float) and isinstance(v.get("a12"), int | float)
        ]
        differ = [r for r in pairs if r[1] != r[2]]
        print(f"  INFO  live ADP: {len(rows)} board players carry a market number")
        if pairs:
            mean10 = sum(a for _, a, _ in pairs) / len(pairs)
            mean12 = sum(b for _, _, b in pairs) / len(pairs)
            print(
                f"  INFO  10-team column mean {mean10:.1f} vs 12-team {mean12:.1f}; "
                f"{len(differ)} of {len(pairs)} players differ between the two"
            )
            if differ:
                widest = sorted(differ, key=lambda r: abs(r[2] - r[1]), reverse=True)[:3]
                print(
                    "  INFO  widest league disagreement: "
                    + ", ".join(f"{n} {a:.1f}/{b:.1f}" for n, a, b in widest)
                )
            else:
                print(
                    "  INFO  the two columns are identical -- FFC pools one draft "
                    "set across sizes (probed Aug 22), so no league sees a "
                    "different number today"
                )
    check("Team intel usage reads are live", "FB live usage: Sleeper '25 season" in served)
    check("red-zone run share is labelled", "% run share ('25)" in served)
    # A player listed twice appears twice mid-draft, and marking one row
    # taken leaves the other looking available.
    rows = re.search(r"const RAW_BOARD = \[(.*?)\n\];", served, re.S)
    board_names = re.findall(r'^\s*\[\d+,"([^"]+)"', rows.group(1), re.M) if rows else []
    check(
        "board has no duplicate players",
        bool(board_names) and len(board_names) == len(set(board_names)),
        f"{len(board_names)} rows, {len(set(board_names))} distinct",
    )
    # Owner, Aug 25: "i still dont see updates to adp when i move
    # sliders". ADP never moves -- it is the market -- but the Blend
    # column beside it was b.base, which srcWeight never touches, while
    # the board sorted by blendScore, the only place the slider lands.
    # Sorted by one number, displaying another. Checked live because
    # deepen() rewrites these same lines for live ADP, so the deployed
    # shape is not the committed one a unit test sees.
    check(
        "the Blend column is the number the board sorts by",
        "const v = blendScore(b);" in served,
        "still displaying b.base" if "let v = b.base;" in served else "anchor gone",
    )
    check(
        "the board-order slider reaches the displayed value",
        "(1 - w) * b.rank + w * mkt" in served,
    )
    # The board the owner drafts from finally answers to their scoring
    # (owner, Aug 22: "how does my leagues scores influence rankings").
    # Its numeric column was a fabricated slope with no league in it.
    check(
        "board's points column is not a fabricated slope",
        "bases = { QB: 24.5" not in served,
    )
    check(
        "board's points column reads the selected league",
        "byLeague[s.draftLeague]" in served,
    )
    # The column can be fed by two different things and the header has to
    # name which. Matched on the EXACT header cell, not a fragment: Team
    # intel's win projections already say "'26 proj" in unrelated prose,
    # and a bare substring check would pass on that text while the column
    # sat on last season. (Same trap that cost the handcuff check on
    # Aug 25 -- docs/GAP_REVIEW.md.)
    measured_head = "<div>Blend</div><div>'25 P/G \u00b7 total</div>"
    proj_head = re.search(r"<div>Blend</div><div>'26 proj \u00b7 ([^<]+)</div>", served)
    check(
        "board's points column names its season, and only one of them",
        (measured_head in served) != bool(proj_head),
        "'26 projections" if proj_head else "'25 measured (no projection stored yet)",
    )
    if proj_head:
        # Owner, Aug 25: "yes lets add real projections". These are
        # somebody else's forecasts and the column says whose -- read off
        # the payload, so it follows the data if Sleeper switches house.
        print(f"  INFO  points column credits: {proj_head.group(1)}")
        check(
            "the projection credits its forecaster",
            proj_head.group(1).strip() not in ("", "Sleeper"),
            proj_head.group(1),
        )
    # Owner ask, Aug 25: the season total beside the per-game rate. Both
    # come out of the one scoring pass, so they cannot disagree.
    check(
        "the board carries the season total beside the per-game rate",
        "projTotal: totalFor(b)" in served and "total</div>" in served,
    )
    check(
        "the fabricated 'Proj' header is gone either way",
        "<div>Proj</div>" not in served.split("Latest read")[0],
    )
    scored = re.search(r"const FB_LEAGUE_PTS = (\{.*?\});\n", served, re.S)
    n_scored = len(json.loads(scored.group(1))) if scored else 0
    check(
        "board carries league-scored points per game",
        n_scored > 0,
        f"{n_scored} players",
    )
    # Aug 22: three injections shipped keyed by Sleeper's spelling of each
    # name while the page looks them up by the design document's -- and
    # the two disagree on the apostrophe in names like Ja'Marr Chase. Every
    # such lookup missed in silence. A map key that matches no row on the
    # board is exactly that failure, and it is visible from out here
    # without knowing which spelling is right.
    stray_pts = sorted(set(json.loads(scored.group(1))) - set(board_names)) if scored else []
    check(
        "every scored player is a row the board can look up",
        not stray_pts,
        f"{len(stray_pts)} keys match no row" + (f": {stray_pts[:3]}" if stray_pts else ""),
    )
    # The badge on the board's rows was two hand-typed name lists, frozen
    # (owner, Aug 22: "what happens when a player is put on IR" -- on this
    # board, nothing). A revert would not error; it would just start
    # asserting weeks-old statuses again.
    # The ADP reader was wired BACKWARDS until Aug 22 -- 12-team RED_EYE
    # got the 10-team column -- and nothing out here would have noticed,
    # because every earlier check asserts the helper exists, not which
    # way it points.
    check(
        "RED_EYE reads the 12-team ADP column",
        's.draftLeague === "RED_EYE" ? b.adp12' in served,
    )
    # The analyzer's league picker (owner, Aug 25). The page shipped the
    # design document's two leagues hardcoded, so the third verified one
    # was invisible here and anything defined at /app/leagues never
    # appeared. Checked live per league, and the count with it: a picker
    # naming three beside a tile still reading "2 connected" is exactly
    # the half-applied edit this repo keeps finding.
    for _name in ("NDDPL", "RED_EYE", "BALLAPALOSA"):
        check(f"{_name} is in the analyzer's league picker", f'id: "{_name}"' in served)
    check(
        "the league count matches the leagues offered",
        'meta: "3 connected"' in served,
        "still claiming 2 connected" if '"2 connected"' in served else "",
    )
    # A league in the picker with no slot in the state maps renders a
    # league that silently drops every pick made in it.
    check(
        "per-league state covers every league offered",
        all(f'"{n}": []' in served for n in ("NDDPL", "RED_EYE", "BALLAPALOSA")),
    )
    # The page keeps SEVEN separate lists of its leagues. Fixing one and
    # shipping was the Aug 25 miss -- the sidebar picker was right while
    # the analyzer's own chips still named two. Checked by shape, per
    # list, so a failure says which one drifted.
    for _label, _needle in (
        ("sidebar picker", "const leagueDefs = ["),
        ("analyzer chips", "draftLeagues: ["),
        ("queue pills", "queueLeaguePills: ["),
        ("seat counts", "const leagueTeams = {"),
        ("yahoo ids", "const QID = {"),
        ("settings cards", "leagueSettings: ["),
    ):
        _at = served.find(_needle)
        _chunk = served[_at : _at + 900] if _at >= 0 else ""
        _missing = [n for n in ("NDDPL", "RED_EYE", "BALLAPALOSA") if n not in _chunk]
        check(
            f"the {_label} names every league",
            _at >= 0 and not _missing,
            "anchor gone" if _at < 0 else f"missing {_missing}",
        )
    # The design document's names must not survive anywhere -- they are
    # how a hardcoded list announces itself.
    for _doc in ("Sunday Gravy", "The Trenches"):
        check(f"no surface still says {_doc!r}", _doc not in served)
    check("injury badge is not a frozen name list", "const OUT_RED" not in served)
    check("injury badge reads live status", "FB_INJURIES[name]" in served)
    hurt = re.search(r"const FB_INJURIES = (\{.*?\});\n", served, re.S)
    flags = json.loads(hurt.group(1)) if hurt else {}
    out_now = sum(1 for v in flags.values() if v.get("out"))
    print(f"  INFO  board injury flags: {len(flags)} carrying one, {out_now} out")
    # Out & returning rows carry Sleeper's CURRENT flag beside the
    # curated status (Aug 29). The overlay writes the map only when an
    # index exists, and the index check above already requires one -- so
    # here an absent or empty map means the join broke, not that Sleeper
    # is quiet: every watched name is a real player the index carries.
    live_flags = page_data.get("injury_status") or {}
    unflagged = sum(1 for v in live_flags.values() if not v)
    check(
        "Out & returning rows carry Sleeper's current flag",
        len(live_flags) >= 5,
        f"{len(live_flags)} rows measured · {unflagged} listed men Sleeper no longer flags",
    )

    # Owner's rule, Aug 22: a reserve designation takes a player off the
    # board; a weekly status leaves him on it. Reported rather than
    # asserted at a count -- how many are on IR today is the league's
    # business, not a property of the code.
    benched = [n for n, v in flags.items() if v.get("flag") in ("IR", "PUP", "NA", "DNR", "Sus")]
    check(
        "nobody on a reserve list is still on the board",
        not (set(benched) & set(board_names)),
        f"{len(benched)} on a reserve list",
    )
    # The check above is a set intersection, so a badge keyed by a spelling
    # the board does not use makes it pass by finding nothing -- which is
    # how the keying bug stayed green. Assert the keys land first.
    stray_inj = sorted(set(flags) - set(board_names))
    check(
        "every injury flag is keyed to a row that exists",
        not stray_inj,
        f"{len(stray_inj)} keys match no row" + (f": {stray_inj[:3]}" if stray_inj else ""),
    )

    # Owner ask, Aug 22: a way onward at the FOOT of the two long feeds.
    # Alerts paged already but only from above, and News never paged at
    # all. Both halves are checked because they fail differently: a foot
    # pager with no handler renders dead buttons, and a sliced list with
    # no pager hides posts with no way to reach them.
    # Aug 24: the alerts feed froze at "Today" / "2h ago" -- labels written
    # once into the curated seed and never re-rendered, so the page grew
    # more wrong the longer it ran, and the client's ts() read them as 0 and
    # sorted the freshest rows last. render.absolute_alert_times promotes the
    # absolute stamp already carried in each row's source. Checked as a count
    # of survivors, not a set intersection: intersection-style checks pass by
    # finding nothing (the Aug 22 keying lesson).
    # Owner, Aug 26: "news and post and alerts are same thing stay with
    # alerts". Checked live because the fix is a serve-time transform and
    # a missed anchor would put the duplicate tab straight back.
    # Owner, Aug 26: "NBC player news is stale why not live". It IS wired
    # to the wire -- player-tagged items, newest first, curated blurbs
    # kept below -- so the question is answerable with a number rather
    # than an opinion. Curated seed rows carry no `link`; every live row
    # does (to_nbc_entry always sets it), which is what separates them.
    nbc = (page_data.get("rotowire") or []) if isinstance(page_data, dict) else []
    nbc_live = [row for row in nbc if isinstance(row, dict) and row.get("link")]
    print(
        f"  INFO  NBC player news: {len(nbc_live)} live of {len(nbc)} rows"
        + (f", newest {nbc_live[0].get('time')}" if nbc_live else "")
    )
    check(
        "NBC player news carries live wire, not just the curated seed",
        bool(nbc_live),
        f"{len(nbc_live)} live rows" if nbc_live else "every row is the Aug 14 hand-read seed",
    )
    # And the heading has to agree with those rows. It said "synced Fri
    # Aug 14" regardless -- which is why the tab read as stale while
    # carrying 40 live items. Same typed date sat on the Week review.
    check(
        "no kicker still claims a typed sync date",
        "synced Fri Aug 14" not in served,
    )
    check(
        "the NBC heading reports what it is actually showing",
        "ROTOWIRE[0] && ROTOWIRE[0].link" in served,
    )
    week = (page_data.get("weekrev") or {}) if isinstance(page_data, dict) else {}
    print(
        f"  INFO  week review: {week.get('week') or '(seed)'}"
        f" · {week.get('stamp') or 'no pull stamp -- page is on its frozen seed'}"
    )
    check(
        "the week review says when its scores were pulled",
        "WEEKREV.stamp ||" in served,
        week.get("stamp") or "live object carries no stamp yet (pre-deploy blob)",
    )

    # Owner, Aug 26: "i should go back to the previous page im at right
    # now i go bak to main alerts page that doesnt help". Checked live in
    # both halves -- the action and the label -- because a label naming a
    # destination the click does not go to is the failure this replaced.
    check(
        "the way back returns to the tab you came from",
        'screen: this.state.lastNav || "alerts"' in served
        and 'screen: "alerts", player: null' not in served,
    )
    check(
        "the back button names where it is really going",
        ">{{ backLabel }}</button>" in served and ">Back to alerts</button>" not in served,
    )
    check(
        "the app reopens on the tab you were last using",
        'localStorage.getItem("ww_screen")' in served,
    )
    # And it re-asks for the wire when it does. Checked live because the
    # transform is a serve-time edit: a missed anchor here means every
    # installed instance is back to fetching the overlay exactly once.
    check(
        "the page re-pulls the overlay when the app wakes",
        "__fbPullFeeds" in served
        and 'document.addEventListener("visibilitychange", __fbFeedsWake)' in served,
    )
    check("one door into the wire, not two", 'label: "News & posts"' not in served)
    check(
        "the alerts badge counts the live feed, not six curated rows",
        "String(ALERTS.length + NEWS.length)" in served and 'badge: "6"' not in served,
    )
    check("the sidebar heading says alerts", "News & status" not in served)
    # The two doors for the Sep 3 panels: a missed anchor here means the
    # ranked games and the weekly stars are wired to nothing live.
    check("the schedule tab carries the game-stack anchor", "data-fb-gamestack" in served)
    check("position analysis carries the weekly-stars anchor", "data-fb-weeklystars" in served)
    check("FFBets carries the per-game scenarios anchor", "data-fb-gamebets" in served)
    check("Team intel carries the travel column", "data-fb-travel" in served)
    # Oct 8: FFBets leads and the draft tools fold behind one row.
    check(
        "the app opens on FFBets with the draft tools folded",
        'screen: "gameday"' in served and 'id: "__draft"' in served,
    )
    # The typed "Week 1" (owner, Sep 22: "i still see week 1 no updates").
    # The Vegas heading now reads the slate's week; past Week 1 the
    # Predictions rows must be that week's picks, not the Aug 14 leans, and
    # the game panels must read a forecast for the same week as the slate.
    heading = re.search(r"Vegas lines \u00b7 Week (\d+)</div>", served)
    slate_wk = int(heading.group(1)) if heading else None
    print(f"  INFO  FFBets heading week: {slate_wk}")
    if slate_wk and slate_wk > 1:
        check(
            "past Week 1, Predictions are the week's picks, not the Week 1 leans",
            f"Week {slate_wk} touchdown picks" in served
            and "Week 1 touchdown predictions" not in served,
        )
        if stack:
            check(
                "the game panels read the slate's week of forecast",
                stack.get("week") == slate_wk,
                f"forecast Wk {stack.get('week')} vs slate Wk {slate_wk}",
            )
    # The Predictions clauses (owner, Sep 3). Counted, not asserted: a lean
    # with no wire this week or no line posted legitimately carries none.
    for label, needle in (
        ("line-vs-projection", "Vegas implies "),
        ("wire", "Wire: "),
        ("Sleeper flag", "Sleeper flag: "),
        ("out-impact", "Out on "),
        ("weather", "Weather: "),
    ):
        print(f"  INFO  TD leans carrying a {label} clause: {served.count(needle)}")

    frozen = re.findall(r'"time":\s*"((?:Today|Yesterday)[^"]*|[^"]*\bago\b[^"]*)"', served)
    check(
        "no alert wears a frozen relative timestamp",
        not frozen,
        f"{len(frozen)} relative labels survive: {frozen[:3]}" if frozen else "",
    )

    check("alerts has a pager at the foot of the list", "{{ alertNextFoot }}" in served)
    check("news pages rather than running forever", "{{ newsNext }}" in served)
    news_pages = re.search(r"Page \d+ of (\d+) \u00b7 (\d+) posts", served)
    if news_pages:
        print(f"  INFO  news feed: {news_pages.group(2)} posts across {news_pages.group(1)} pages")

    # Aug 24: the Feeds-watched panel named eight publishers, five of
    # which nothing polls ("Team beat writers - 18 accounts", "Practice
    # reports - Wed-Fri"). A panel that invents its own sources is the
    # false-positive rule broken on the surface that claims coverage, so
    # both halves are checked: the fictions are gone AND the real list is
    # there. Checking only for the absence would pass on an empty panel.
    invented = [
        "Team beat writers",
        "Practice reports",
        "National takes",
        "Official transactions",
        "Yahoo league activity",
    ]
    still = [n for n in invented if n in served]
    check(
        "feeds panel names no publisher the app does not poll",
        not still,
        f"{len(still)} invented rows survive: {still}" if still else "",
    )
    polled = served.count('count: "polled"')
    check(
        "feeds panel names the publishers really polled",
        polled >= 7,
        f"{polled} polled rows",
    )
    check(
        "sources tile counts what is watched, not a made-up nine",
        '"Sources live", value: "9"' not in served and "Sources watched" in served,
    )

    # Owner, Aug 25: "we need to add dates so i know if this is latest or
    # preseason". The Sleepers and Backup RB tabs are hand-read constants
    # no feed touches, and neither said anything about its own age.
    # Checked live per tab -- one stamp landing and the other missing is
    # the half-applied edit this file keeps finding.
    check(
        "both hand-read tabs carry an as-of date",
        served.count("Read by hand") == 2,
        f"{served.count('Read by hand')} of 2 stamped",
    )
    # Owner, Aug 25: the handcuff table's usage is measured now, not
    # guessed. Checked live in both halves -- the numbers themselves, and
    # the relabel that has to travel with them.
    check(
        "the backup table's usage is measured, not estimated",
        "usage measured from Sleeper" in served,
    )
    # Scoped to the CUFFS block, and that scoping is not pedantry: five
    # OTHER rows elsewhere on the page say "GL carries" in curated prose
    # this injection does not touch, so a page-wide `not in` could never
    # pass. Written that way on Aug 25 and never run live -- the check
    # was as broken as the code it was watching.
    cuffs = re.search(r"const CUFFS = \[.*?\n\];", served, re.S)
    block = cuffs.group(0) if cuffs else ""
    check(
        "red-zone carries are not labelled goal-line",
        bool(block) and "RZ carries" in block and "GL carries" not in block,
    )
    rz_rows = block.count("RZ carries")
    print(f"  INFO  handcuff rows carrying measured red-zone work: {rz_rows}")
    check("Build-a-team shelved", '{ id: "build", label: "Build a team" }' not in served)
    # The Trusted-sources panel, after the Aug 21 design resync. Five of
    # nine sliders used to move a bar and change no output; the panel now
    # renders a slider only for the rank lists and labels the other two
    # groups for what they are. A revert would not error -- it would just
    # start claiming influence again, which is why this is checked live.
    check("only the board-mix group gets a slider", "showSlider: board && on" in served)
    check(
        "source groups say what they do",
        '"not wired"' in served and '"on/off only"' in served,
    )
    # Two different things were called "sources" and the panel described
    # the wrong one. The four board sliders set one ratio; the real
    # ranking lists blend with no weights. A revert would not error -- it
    # would just start claiming to blend lists again.
    check(
        "board-mix group no longer calls itself a list blend",
        "Rank lists — draft board" not in served and "Each list's share blends" not in served,
    )
    check("board-mix group names what it actually sets", "Board order mix" in served)
    check(
        "analyzer slider stops promising named sources",
        "pure ESPN/Yahoo ADP blend" not in served,
    )

    # The one-time club ask. Owner, Aug 21: "choose your team should be in
    # middle of page so I can see it" -- it was a 12px strip on the bottom
    # edge among the sync footer and the menu button. A revert to that bar
    # is the failure this guards.
    ask_js = get("/app/mobile.js").decode("utf-8", errors="replace")
    check("club ask is a centred panel", "fb-team-ask-card" in ask_js)
    check("club ask asks the question in words", "Choose your team" in ask_js)

    # The Draft analyzer's source panel (owner, Aug 21: the list of lists
    # belongs in the analyzer "so they know how the average is created").
    # Three separate ways this goes quiet without erroring, so three
    # checks: the payload stops being injected, the endpoint that keeps it
    # current stops answering, or mobile.js loses the row it hangs off.
    sources = re.search(r"const FB_RANK_SOURCES = (\[.*?\]);\n", served, re.S)
    published = json.loads(sources.group(1)) if sources else []
    check(
        "rank sources published to the page",
        bool(published),
        f"{len(published)} lists, {sum(1 for x in published if x['active'])} in the blend",
    )
    check(
        "every published list carries its size and date",
        bool(published) and all(x.get("n") and x.get("asOf") for x in published),
    )
    live_sources = get_json("/app/data/ranksources.json")
    check(
        "ranksources.json answers",
        isinstance(live_sources, list) and bool(live_sources),
        f"{len(live_sources) if isinstance(live_sources, list) else 0} lists",
    )
    # The panel is built client-side, so a live page cannot prove it
    # rendered. What it can prove is that the script still carries the
    # anchor and the page still carries the row -- the pair that has to
    # survive a design resync.
    # Renamed at serve time; mobile.js anchors on the served text.
    check("analyzer keeps the row the panel hangs off", "Board order</span>" in served)

    # Owner, Aug 25: switch any ranking list on or off from the draft page,
    # "that way we can turn off and on from one part". Checked in both
    # halves -- the endpoint that persists it and the script that renders
    # the control -- because either alone is a button wired to nothing.
    #
    # A POST, not anon_status: that sends a GET, and a GET on a POST-only
    # route is 405 whether the route is guarded or not, which would pass
    # while proving nothing about who may call it.
    code, _ = post_json("/app/mine/list/active")
    check(
        "the list switch refuses a stranger",
        code == 401,
        f"HTTP {code} (405 means the probe used the wrong method)",
    )
    check("the sources panel renders a control, not a label", "fb-src-btn" in ask_js)
    check("the panel offers one switch for all of them", "All off" in ask_js)
    check(
        "every list reports whether it can be deleted",
        bool(live_sources) and all("builtin" in row for row in live_sources),
    )

    # Owner, Aug 25: the Sleepers tab was 19 rows transcribed from other
    # people's previews on Aug 14 and frozen -- "right now it doesnt make
    # sense and this list should be editble". Three halves have to survive
    # for the tab to have a list on it, and each fails silently alone: the
    # serve-time anchor, the script that binds to it, and the route that
    # persists an edit.
    check(
        "the sleepers tab carries the watchlist anchor",
        "data-fb-sleepers" in served,
    )
    check(
        "your list sits above the analysts' table",
        "data-fb-sleepers" in served
        and "{{ showSleeperTable }}" in served
        and served.index("data-fb-sleepers") < served.index("{{ showSleeperTable }}"),
    )
    check(
        "the analysts' table is named rather than passed off as yours",
        "hand-read, not live" in served,
    )
    # A POST, as above: anon_status sends a GET, and a GET on a POST-only
    # route is 405 whether it is guarded or not.
    code, _ = post_json("/app/mine/sleepers")
    # Owner, Aug 26: one sleepers list, not two. The page's stars wrote to
    # localStorage while the panel wrote to the server.
    #
    # THIS WATCHDOG CANNOT SEE THE UNIFIED HALF, and saying so is the
    # point. It authenticates with a sync token, not a session cookie, so
    # `session_email` is None and the server list is deliberately not
    # injected for it -- exactly as for any signed-out reader. The first
    # version of this asserted the injected strings anyway and failed on
    # its first live run, the second check in two days written against an
    # environment it does not run in.
    #
    # So it checks the two things it genuinely observes: that the
    # signed-out fallback is intact for a reader with no session, and that
    # the script half shipped. The signed-in injection is pinned by
    # tests/test_watchlist.py against the real served page.
    # Owner, Aug 26: "why make a list you cant save", and "when i log
    # into other devices i dont see my changes". Same shape as the
    # sleepers checks below -- the watchdog holds a sync token, not a
    # session, so it is served the SIGNED-OUT page and the shim is
    # correctly absent. What it can prove is that a reader with no
    # account is left alone, which is the half that would otherwise
    # regress silently. The signed-in half is pinned in tests/test_prefs.py.
    check(
        "a reader with no session gets no storage shim",
        "localStorage.getItem = function" not in served,
        "no session cookie here, so the page keeps plain localStorage -- by design",
    )
    check(
        "the save route refuses a stranger",
        post_json("/app/mine/prefs")[0] == 401,
        f"HTTP {post_json('/app/mine/prefs')[0]}",
    )
    check(
        "a reader with no session keeps the browser's own sleepers list",
        'localStorage.getItem("ww_my_sleepers")' in served,
        "no session cookie here, so no server list is injected -- by design",
    )
    check(
        "the sleepers edit refuses a stranger",
        code == 401,
        f"HTTP {code} (405 means the probe used the wrong method)",
    )

    mobile_css = get("/app/mobile.css")
    check("mobile.css serves", b"min-height: 100vh" in mobile_css)
    check("wire-stamp styles serve", b"fb-wire-stamp" in mobile_css)
    mobile_js = get("/app/mobile.js")
    check("mobile.js serves", b"fb-menu-btn" in mobile_js)
    check("overlay decorator serves", b"fb-new-badge" in mobile_js and b"injury_wire" in mobile_js)
    # Owner, Sep 1: three tabs "stuck on Aug 14th" on an installed app
    # instance that had not cold-started in weeks. Both pullers -- the
    # page's own feeds fetch and this decorator's -- must re-ask on wake.
    check(
        "the overlay re-pulls when the app wakes",
        b"wakeFeeds" in mobile_js and b"visibilitychange" in mobile_js,
    )
    check(
        "game-stack panel decorator serves",
        b"showGameStack" in mobile_js and b"fb-gs-row" in mobile_js,
    )
    check("weekly-stars panel decorator serves", b"showWeeklyStars" in mobile_js)
    check(
        "FFBets per-game panel decorator serves",
        b"showGameBets" in mobile_js and b"fb-gb-card" in mobile_js,
    )
    # Nov 23: the Best 2 card -- two legs from different games, per sport.
    check(
        "FFBets Best 2 card serves (two legs, different games)",
        b"pairCard" in mobile_js and b"Best 2 " in mobile_js,
    )
    # Dec 1: the player-history view (hit-rate chart against a line).
    check(
        "FFBets player history serves (chart, windows, game log)",
        b"rsCard" in mobile_js and b"fb-rs-chart" in mobile_js,
    )
    check("the IDP tracker is linked from the analyzer", b"/app/idpweek" in mobile_js)
    # The deployed shell is the committed one. Sep 6: a fix to the served
    # page was merged and nothing here could say whether production was
    # serving it yet -- /health carries no commit, and the page itself is
    # gated. The service worker's VERSION is bumped on every shell change
    # (frontend/sw.js says so), so the deployed worker naming the same
    # version as the checkout is the cheapest honest "this deploy is live".
    sw_version = re.search(
        r"const VERSION = '([^']+)'",
        (REPO_ROOT / "frontend" / "sw.js").read_text(encoding="utf-8"),
    )
    sw_live = get("/app/sw.js")
    live_version = re.search(rb"const VERSION = '([^']+)'", sw_live)
    check(
        "the deployed service worker is the committed one",
        bool(sw_version and live_version and sw_version.group(1).encode() == live_version.group(1)),
        f"repo {sw_version.group(1) if sw_version else '?'} · "
        f"live {live_version.group(1).decode() if live_version else '?'}",
    )
    check(
        "source panel decorator serves",
        b"fb-rank-sources" in mobile_js and b"Board order" in mobile_js,
    )
    check(
        "sleepers panel decorator serves",
        b"fb-sleepers" in mobile_js and b"/app/data/sleepers.json" in mobile_js,
    )
    # The half of "one list, not two" that lives in the static script and
    # so is visible to a reader with no session: the panel hands the page
    # its new list, and listens for a star clicked elsewhere.
    check(
        "the sleepers panel and the page's stars talk to each other",
        b"__fbSetSleepers" in mobile_js and b"fb-sleepers-changed" in mobile_js,
    )
    check("sleepers panel styles serve", b"fb-sl-thread" in mobile_css)
    check(
        "community consensus decorator serves",
        b"Community consensus" in mobile_js and b"fb-cs-row" in mobile_css,
    )

    # The nightly backup's endpoint: wired (not a 404 from a missing
    # route) and shut to anyone without the sync token. What it serves is
    # sealed ciphertext, so the refusal IS the check — a 200 here would
    # mean the store dump is open to strangers.
    backup_code = anon_status("/internal/backup")
    check(
        "backup endpoint is wired and refuses a stranger",
        backup_code == 401,
        f"HTTP {backup_code}",
    )

    # The nightly community read (scripts/fetch_sleepers.py). Absent is a
    # legitimate state -- the feature ships before its first push, and an
    # empty run deliberately leaves the store alone -- but a block that IS
    # there has to be fresh and has to carry its credit: a consensus older
    # than the window below is the nightly job broken while the tab keeps
    # wearing a live-sounding heading, exactly the lie the dated kickers
    # were built to kill.
    sleeper_payload = get_json("/app/data/sleepers.json")
    consensus = sleeper_payload.get("consensus") if isinstance(sleeper_payload, dict) else None
    if consensus is None:
        check(
            "community consensus absent, honestly",
            True,
            "no block stored yet -- the nightly workflow has not pushed",
        )
    else:
        try:
            fetched = datetime.fromisoformat(str(consensus.get("fetched_at")))
            age = datetime.now(UTC) - fetched
        except ValueError:
            age = None
        check(
            "community consensus is fresh",
            age is not None and age <= MAX_CONSENSUS_AGE,
            f"pushed {age} ago" if age is not None else "unparseable fetched_at",
        )
        check(
            "community consensus credits Sleeper for trend data",
            "Sleeper" in str(consensus.get("attribution", "")),
        )
        rows = consensus.get("players") or []
        check(
            "community consensus rows carry names and real links",
            bool(rows)
            and all(r.get("name") for r in rows)
            and any(
                link.get("url", "").startswith("http")
                for r in rows
                for link in r.get("links") or []
            ),
            f"{len(rows)} rows",
        )

    # --- verdict -----------------------------------------------------------
    print(f"\n{len(passes)} passed, {len(failures)} failed")
    if failures:
        print("\nFAILED checks:")
        for f in failures:
            print(f"  - {f}")
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - a crashed check run must still fail loudly
        print(f"\nverification crashed: {type(exc).__name__}: {exc}")
        raise SystemExit(2) from exc
