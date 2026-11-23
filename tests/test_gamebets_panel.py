"""The FFBets tab's game-by-game panel actually renders (owner, Sep 22/24).

"Give the best scenarios per game each week, not just overall bets, so we
can look at each game individually" -- then, with a pick'em app's game
screen as the model: "still not by games … I want info on tds … I can bet
on yards receptions". The numbers are tested in tests/test_gamestack.py;
this holds down the other half: mobile.js finds the anchor the server
inserts at the top of Predictions, opens on the next game to kick off,
shows one game at a time, and its market tabs list that game's players --
with a line box that says which side of the reader's line the projection
is on.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

import pytest

from app.feeds import page

JS_DIR = pathlib.Path("tests/js")
INDEX = pathlib.Path("frontend/index.html")


def _game(game, away, home, kick, kick_iso, scen, **over):
    row = {
        "game": game,
        "away": away,
        "home": home,
        "kickoff": kick,
        "kickoff_iso": kick_iso,
        "tv": "CBS",
        "fav": f"{home} -3.5",
        "total": "48.5",
        "implied": {home: 26.0, away: 22.5},
        "movement": "",
        "weather": None,
        "points": {"nddpl": {"total": 100.0, away: 50.0, home: 50.0}},
        "top": [],
        "out": [],
        "preview": "",
        "scenarios": scen,
    }
    row.update(over)
    return row


BUF = {
    "script": ["High total (48.5): shootout scenario — stack the passing games"],
    "touchdowns": [
        {
            "name": "Tyreek Hill",
            "position": "WR",
            "team": "MIA",
            "tds": 0.6,
            "chance": 45,
            "injury": "Questionable",
        }
    ],
    "passing": [
        {"name": "Josh Allen", "position": "QB", "team": "BUF", "yd": 280, "td": 2.1, "int": 0}
    ],
    "rushing": {"name": "Ray Davis", "position": "RB", "team": "BUF", "yd": 40, "rush_att": 9},
    "receiving": {"name": "Tyreek Hill", "position": "WR", "team": "MIA", "yd": 90, "rec": 6.5},
    "stack": {
        "team": "BUF",
        "qb": "Josh Allen",
        "catchers": ["Dalton Kincaid"],
        "bring_back": "Tyreek Hill",
        "bring_back_team": "MIA",
        "why": "BUF carries the higher implied total (26)",
    },
    "props": [
        {
            "name": "Josh Allen",
            "position": "QB",
            "team": "BUF",
            "injury": "",
            "pass_att": 36.0,
            "pass_cmp": 24.0,
            "pass_yd": 280.0,
            "pass_td": 2.1,
            "rush_att": 5.0,
            "rush_yd": 30.0,
            "td": 0.4,
            "td_chance": 33,
        },
        {
            "name": "Tyreek Hill",
            "position": "WR",
            "team": "MIA",
            "injury": "Questionable",
            "rec_tgt": 9.0,
            "rec": 6.5,
            "rec_yd": 90.0,
            "td": 0.6,
            "td_chance": 45,
        },
        {
            "name": "Ray Davis",
            "position": "RB",
            "team": "BUF",
            "injury": "",
            "rush_att": 9.0,
            "rush_yd": 40.0,
            "rec": 2.0,
            "rec_yd": 12.0,
            "td": 0.2,
            "td_chance": 18,
        },
    ],
}
EMPTY = {
    "script": [],
    "touchdowns": [],
    "passing": [],
    "rushing": None,
    "receiving": None,
    "stack": None,
    "props": [],
}


def _stack():
    return {
        "week": 3,
        "source": "Rotowire via Sleeper",
        "as_of": "2026-09-21",
        "leagues": [{"key": "nddpl", "name": "NDDPL"}],
        "default_league": "nddpl",
        "uncovered": ["CAR @ ATL"],
        "games": [
            # Ranked first by points, but kicks off later: the strip goes
            # by kickoff and opens on the next game, not the top-ranked one.
            _game(
                "MIA @ BUF",
                "MIA",
                "BUF",
                "Sun Sep 27 · 12:00 PM",
                "2099-09-27T17:00Z",
                BUF,
                out=[
                    {
                        "team": "BUF",
                        "position": "RB",
                        "starter": "James Cook",
                        "injury": "Out",
                        "next": "Ray Davis",
                    }
                ],
                weather={"summary": "Rain · 55°F", "read": "wet: lean run"},
            ),
            _game("DAL @ WSH", "DAL", "WSH", "Thu Sep 24 · 7:15 PM", "2020-09-24T00:15Z", EMPTY),
        ],
    }


LEAGUES = ("NFL", "College · Top 25", "NBA")

STEPS = [
    {"click": "Touchdowns"},
    {"click": "Receptions"},
    {"type": {"nth": 0, "value": "5.5"}},
    {"click": "Rushing yds"},
    {"type": {"nth": 0, "value": "45.5"}},
    {"click": "DAL @ WSH · Thu 7:15 PM"},
]


def _render(feeds: dict, steps=None) -> dict:
    if shutil.which("node") is None:  # pragma: no cover - CI pins node
        pytest.fail("node is required: this test is the only proof the panel renders")
    served, misses = page.apply(INDEX.read_text(encoding="utf-8"), page.PRE)
    assert not misses, f"serve-time transforms found no anchor for {misses}"
    fixture = pathlib.Path("/tmp/fb_gamebets_fixture.json")
    fixture.write_text(
        json.dumps(
            {
                "hasAnchor": "data-fb-gamebets" in served,
                "selector": "[data-fb-gamebets]",
                "feeds": feeds,
                "steps": steps,
            }
        )
    )
    proc = subprocess.run(
        ["node", str(JS_DIR / "gamestack_harness.js"), str(fixture)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _flat(node):
    out = [node]
    for kid in node["kids"]:
        out.extend(_flat(kid))
    return out


def _texts(node, cls):
    return [n["text"] for n in _flat(node) if n["cls"] == cls and n["text"]]


def _lines(node):
    return [
        " ".join(k["text"].strip() for k in n["kids"])
        for n in _flat(node)
        if n["cls"] == "fb-gb-line"
    ]


def _props(node):
    """Each prop row as (name, projection, verdict)."""
    out = []
    for n in _flat(node):
        if n["cls"] != "fb-gb-prop":
            continue
        who = _texts(n, "fb-gb-who") or [k["text"] for k in n["kids"][0]["kids"] if k["tag"] == "b"]
        proj = [k["text"] for k in n["kids"][1]["kids"] if k["tag"] == "b"]
        verdict = _texts(n, "fb-gb-verdict")
        out.append((who[0], proj[0], verdict[0] if verdict else ""))
    return out


@pytest.fixture(scope="module")
def rendered():
    return _render({"news": [], "game_stack": _stack()}, STEPS)


def test_the_panel_hangs_off_the_served_ffbets_anchor(rendered):
    assert rendered["anchor"] is not None, (
        "mobile.js found no [data-fb-gamebets] in the served page -- the "
        "transform in app/feeds/page.py stopped firing"
    )
    assert _texts(rendered["anchor"], "fb-gs-head") == [
        "Game by game · Wk 3 · Rotowire via Sleeper · revised 2026-09-21"
    ]


def test_it_opens_on_the_next_game_one_game_at_a_time(rendered):
    anchor = rendered["anchor"]
    strip = [n for n in _flat(anchor) if n["tag"] == "button" and "@" in (n["text"] or "")]
    # Kickoff order, not points order: the Thursday game comes first...
    assert [b["text"] for b in strip] == ["DAL @ WSH · Thu 7:15 PM", "MIA @ BUF · Sun 12:00 PM"]
    # ...but it has been played, so the panel opens on the next kickoff.
    assert [b["cls"] for b in strip] == ["fb-gs-chip", "fb-gs-chip on"]
    assert _texts(anchor, "fb-gs-game") == ["MIA @ BUF"]


def test_the_game_tab_is_the_scenario_summary(rendered):
    anchor = rendered["anchor"]
    lines = _lines(anchor)
    assert "Script (rule): High total (48.5): shootout scenario — stack the passing games" in lines
    assert (
        "Stack: Josh Allen + Dalton Kincaid (BUF) · bring-back Tyreek Hill (MIA) — "
        "BUF carries the higher implied total (26)" in lines
    )
    assert "Weather (rule): Rain · 55°F — wet: lean run" in lines
    assert _texts(anchor, "fb-gs-out") == ["Out on BUF: James Cook (RB, Out) → Ray Davis"]
    tabs = [
        n["text"]
        for n in _flat(anchor)
        if n["tag"] == "button" and "@" not in n["text"] and n["text"] not in LEAGUES
    ]
    assert tabs == [
        "Game",
        "Matchup",
        "Touchdowns",
        "Passing yds",
        "Passing TDs",
        "Completions",
        "Pass attempts",
        "Interceptions",
        "Receiving yds",
        "Receptions",
        "Rushing yds",
        "Rush attempts",
        "Rush + rec yds",
    ]


def test_touchdowns_list_the_games_players_by_chance(rendered):
    tds = _props(rendered["steps"][0])
    assert [(n, p) for n, p, _ in tds] == [
        ("Tyreek Hill", "45%"),
        ("Josh Allen", "33%"),
        ("Ray Davis", "18%"),
    ]


def test_a_typed_line_says_which_side_the_projection_is_on(rendered):
    recs = _props(rendered["steps"][1])
    assert [(n, p) for n, p, _ in recs] == [("Tyreek Hill", "6.5"), ("Ray Davis", "2")]
    typed = _props(rendered["steps"][2])
    assert typed[0] == ("Tyreek Hill", "6.5", "More · +1 vs your 5.5")
    rush = _props(rendered["steps"][4])
    assert rush[0] == ("Ray Davis", "40", "Less · -5.5 vs your 45.5")
    assert rush[1][:2] == ("Josh Allen", "30")


def test_another_game_keeps_the_market_and_says_when_it_has_nothing(rendered):
    other = rendered["steps"][5]
    assert _texts(other, "fb-gs-game") == ["DAL @ WSH"]
    assert "No projected rushing yds in this game." in _texts(other, "fb-gs-note")


def test_no_forecast_says_so_instead_of_an_empty_panel():
    out = _render({"news": []})
    notes = _texts(out["anchor"], "fb-gs-note")
    assert notes and notes[0].startswith("No weekly forecast is stored yet")
    assert _texts(out["anchor"], "fb-gb-card") == []


SPREADS = {
    "season": 2025,
    "markets": {
        "rec": {"WR": {"cv": 0.45, "players": 60}},
        "rush_yd": {"RB": {"cv": 0.5, "players": 40}},
    },
}


def test_with_measured_spreads_the_line_gets_an_over_under_chance():
    """Hill: 6.5 projected catches, spread 0.45 x 6.5 = 2.925, line 5.5
    -> P(over) = 1 - PHI(-1 / 2.925) = 63%. Davis: 40 rushing yards,
    spread 20, line 45.5 -> P(over) = 1 - PHI(0.275) = 39%, so 61% under."""
    out = _render({"news": [], "game_stack": {**_stack(), "spreads": SPREADS}}, STEPS)
    typed = _props(out["steps"][2])
    assert typed[0] == ("Tyreek Hill", "6.5", "More · +1 vs your 5.5 · ≈63% to go over")
    rush = _props(out["steps"][4])
    assert rush[0] == ("Ray Davis", "40", "Less · -5.5 vs your 45.5 · ≈61% to stay under")
    feet = _texts(out["steps"][4], "fb-gs-foot")
    assert any("measured from every 2025 regular-season box score" in f for f in feet)


def test_a_position_with_no_measured_spread_gets_no_chance(rendered):
    """Without the table (or for a position it does not cover) the row
    says which side the projection is on and nothing more."""
    typed = _props(rendered["steps"][2])
    assert typed[0][2] == "More · +1 vs your 5.5"


def _with_evidence():
    stack = _stack()
    buf = stack["games"][0]["scenarios"]
    hill = next(p for p in buf["props"] if p["name"] == "Tyreek Hill")
    hill["log"] = {
        "26": [
            {"w": 1, "o": "NE", "rec": 6, "rec_yd": 90, "td": 1},
            {"w": 2, "o": "NYJ", "rec": 8, "rec_yd": 110},
            {"w": 3, "o": "LAC", "rec": 4, "rec_yd": 40},
        ],
        "25": [{"w": 1, "rec": 5}, {"w": 2, "rec": 7}, {"w": 3, "rec": 3}, {"w": 4, "rec": 6}],
    }
    buf["allowed"] = {
        "BUF": {"games": 2, "WR": {"rec": [14.2, 4, 27, 1, 30], "td": [1.5, 1, 25, 3, 30]}},
        "MIA": {"games": 3, "RB": {"rush_yd": [61.0, 27, 4, 1, 30]}},
    }
    return stack


def _stats(node, name):
    for n in _flat(node):
        if n["cls"] == "fb-gb-prop" and any(k["text"] == name for k in _flat(n)):
            return _texts(n, "fb-gb-stat") + _texts(n, "fb-gb-stat fb-gb-hits")
    raise AssertionError(f"no row for {name}")


def test_each_row_shows_his_real_games_his_hit_rate_and_the_matchup():
    """Owner, Sep 24: "yes" to the stats behind each pick. Every figure is a
    count of real games and says how many games it is out of."""
    out = _render({"news": [], "game_stack": _with_evidence()}, STEPS)
    td = _stats(out["steps"][0], "Tyreek Hill")
    assert "TD in 1 of 3 games ('26) · 0 of 4 ('25)" in td
    assert (
        "vs BUF defense: allows 1.5 rush + rec TDs/g to WRs — the most (tied with 2) of 30 (2 g)"
        in td
    )
    recs = _stats(out["steps"][1], "Tyreek Hill")
    assert "'26: 6 · 8 · 4 (avg 6) · '25 avg 5.3 in 4 g" in recs
    assert "vs BUF defense: allows 14.2 catches/g to WRs — 4th-most of 30 (2 g)" in recs
    typed = _stats(out["steps"][2], "Tyreek Hill")
    assert "Over 5.5 in 2 of 3 ('26) · 2 of 4 ('25)" in typed
    # A defense near the bottom reads as fewest, not "27th-most".
    rush = _stats(out["steps"][3], "Ray Davis")
    assert "vs MIA defense: allows 61 rushing yds/g to RBs — 4th-fewest of 30 (3 g)" in rush
    assert "No games in the box scores yet." in rush


def _college_stack():
    miss = {
        "script": [],
        "touchdowns": [],
        "passing": [],
        "rushing": None,
        "receiving": None,
        "stack": None,
        "allowed": {"UGA": {"games": 3, "RB": {"rush_yd": [88.3, 12, 20, 1, 31]}}},
        "props": [
            {
                "name": "Kewan Lacy",
                "position": "RB",
                "team": "MISS",
                "injury": "",
                "rush_att": 18.0,
                "rush_yd": 104.5,
                "log": {"26": [{"w": 20260905, "o": "GT", "rush_yd": 120}]},
            }
        ],
    }
    return {
        "league": "college",
        "week": 5,
        "source": "ESPN box scores · season averages, not projections",
        "as_of": "2026-09-26",
        "leagues": [],
        "default_league": None,
        "uncovered": [],
        "games": [
            _game(
                "MISS @ UGA",
                "MISS",
                "UGA",
                "Sat Oct 3 · 2:30 PM",
                "2099-10-03T19:30Z",
                miss,
                ranks={"MISS": 21, "UGA": 5},
                fav="UGA -7.5",
                total="55.5",
                implied={"UGA": 31.5, "MISS": 24.0},
            )
        ],
    }


def test_the_college_switch_shows_the_top_25_slate_as_season_averages():
    """Owner, Sep 26: "another section that looks at college games too just
    like nfl -- let's keep to top 25 games"."""
    feeds = {"news": [], "game_stack": _stack(), "cfb_stack": _college_stack()}
    out = _render(feeds, [{"click": "College · Top 25"}, {"click": "Rushing yds"}])
    college = out["steps"][0]
    assert _texts(college, "fb-gs-head") == [
        "College FFBets · Top 25 · Wk 5 · ESPN box scores · season averages, not projections"
        " · pulled 2026-09-26"
    ]
    strip = [n["text"] for n in _flat(college) if n["tag"] == "button" and "@" in (n["text"] or "")]
    assert strip == ["#21 MISS @ #5 UGA · Sat 2:30 PM"]
    rush = out["steps"][1]
    row = _props(rush)[0]
    assert row[:2] == ("Kewan Lacy", "104.5")
    assert "Rusher · MISS" in _texts(rush, "fb-gs-pos")
    stats = _stats(rush, "Kewan Lacy")
    assert "vs UGA defense: allows 88.3 rushing yds/g to Rushers — 12th-most of 31 (3 g)" in stats
    feet = _texts(rush, "fb-gs-foot")
    assert any("Season average per game from ESPN box scores — not a projection" in f for f in feet)


def test_college_with_nothing_stored_says_so():
    out = _render({"news": [], "game_stack": _stack()}, [{"click": "College · Top 25"}])
    notes = _texts(out["steps"][0], "fb-gs-note")
    assert notes and notes[0].startswith("No college slate is stored yet")


# --- Oct 8: "expand FFBets" -- the defense each side faces, the injuries
# that touch a player, the week's best bets, and a slip -----------------------


def _expanded():
    stack = _with_evidence()
    buf = stack["games"][0]["scenarios"]
    buf["injuries"] = {
        "BUF": [
            {
                "name": "James Cook",
                "position": "RB",
                "slot": 1,
                "injury": "Out",
                "side": "offense",
                "out": True,
                "vacated": 240,
                "work": "carries + targets",
            },
            {
                "name": "Taron Johnson",
                "position": "DB",
                "slot": 2,
                "injury": "Questionable",
                "side": "defense",
                "out": False,
                "vacated": 60,
                "work": "tackles",
            },
        ],
        "MIA": [],
    }
    davis = next(p for p in buf["props"] if p["name"] == "Ray Davis")
    davis["impact"] = [
        "Steps in: James Cook (RB, Out) is out — 240 '25 carries + targets to absorb"
    ]
    allen = next(p for p in buf["props"] if p["name"] == "Josh Allen")
    allen["log"] = {
        "26": [
            {"w": 1, "pass_cmp": 25, "k": 1},
            {"w": 2, "pass_cmp": 20, "k": 1},
            {"w": 3, "pass_yd": 250},
        ]
    }
    stack["best"] = {
        "td": [
            {
                "game": "MIA @ BUF",
                "name": "Tyreek Hill",
                "position": "WR",
                "team": "MIA",
                "injury": "Questionable",
                "chance": 45,
                "td": 0.6,
            }
        ],
        "matchups": [
            {
                "game": "MIA @ BUF",
                "name": "Tyreek Hill",
                "position": "WR",
                "team": "MIA",
                "injury": "",
                "opp": "BUF",
                "stat": "rec",
                "proj": 6.5,
                "allowed": 14.2,
                "rank": 4,
                "of": 30,
            }
        ],
    }
    return stack


def test_the_matchup_tab_shows_the_defense_each_side_faces_and_who_is_hurt():
    out = _render({"news": [], "game_stack": _expanded()}, [{"click": "Matchup"}])
    tab = out["steps"][0]
    assert [t for t in _texts(tab, "fb-gb-sidehead") if " offense vs " in t] == [
        "MIA offense vs BUF defense · implied 22.5 pts",
        "BUF offense vs MIA defense · implied 26 pts",
    ]
    lines = _lines(tab)
    assert (
        "BUF allows to WRs: 14.2 catches/g (4th-most of 30) · 1.5 rush + rec TDs/g "
        "(the most (tied with 2) of 30)" in lines
    )
    assert "BUF defense hurt: Taron Johnson (DB2, Questionable)" in lines
    assert "BUF offense hurt: James Cook (RB, Out) — 240 '25 carries + targets" in lines
    assert "MIA offense hurt: no flagged starters" in lines


def test_a_player_the_injuries_touch_says_so_on_every_market():
    out = _render({"news": [], "game_stack": _expanded()}, [{"click": "Rushing yds"}])
    davis = [n for n in _flat(out["steps"][0]) if n["cls"] == "fb-gb-impact"]
    assert [n["text"] for n in davis] == [
        "Injury watch: Steps in: James Cook (RB, Out) is out — 240 '25 carries + targets to absorb"
    ]


def test_completions_count_only_the_games_that_recorded_them():
    out = _render(
        {"news": [], "game_stack": _expanded()},
        [{"click": "Completions"}, {"type": {"nth": 0, "value": "22.5"}}],
    )
    assert _props(out["steps"][0])[0][:2] == ("Josh Allen", "24")
    stats = _stats(out["steps"][1], "Josh Allen")
    # Week 3 predates the field: two games counted, not three.
    assert "'26: 25 · 20 (avg 22.5)" in stats
    assert "Over 22.5 in 1 of 2 ('26)" in stats


def test_best_bets_lead_the_panel_and_open_their_game():
    out = _render(
        {"news": [], "game_stack": _expanded()},
        [
            {"click": "Rushing yds"},
            {
                "click": "Tyreek Hill (WR · MIA) 6.5 catches vs BUF, which allows 14.2/g — "
                "4th-most of 30"
            },
        ],
    )
    rows = [n["text"] for n in _flat(out["anchor"]) if n["cls"] == "fb-gb-bestrow"]
    assert rows[0] == "45% · Tyreek Hill (WR · MIA) [Questionable] · MIA at BUF"
    assert _props(out["steps"][1])[0][:2] == ("Tyreek Hill", "6.5")  # opened on Receptions


def test_the_slip_multiplies_its_legs_and_says_what_that_assumes():
    out = _render(
        {"news": [], "game_stack": {**_expanded(), "spreads": SPREADS}},
        [
            {"click": "Touchdowns"},
            {"click": "+ Slip"},
            {"click": "Receptions"},
            {"type": {"nth": 0, "value": "5.5"}},
            {"click": "+ Slip"},
        ],
    )
    slip = out["steps"][4]
    legs = [n["kids"][0]["text"] for n in _flat(slip) if n["cls"] == "fb-gb-leg"]
    assert legs == ["Tyreek Hill anytime TD · ≈45%", "Tyreek Hill over 5.5 receptions · ≈63%"]
    # 0.45 x 0.63 = 0.2835
    assert any(line.startswith("All legs hit: ≈28.4% · fair odds +253") for line in _lines(slip))
    feet = _texts(slip, "fb-gs-foot")
    assert any("Legs in the same game (MIA @ BUF) move together" in f for f in feet)


# --- Oct 10: travel and rest ("the Cowboys had traveled ... in 3 games when
# the opponent had 3 home games and no travel") --------------------------------

TRAVEL = {
    "source": "ESPN schedule",
    "as_of": "2026-10-10",
    "teams": {
        "MIA": {
            "game": "MIA @ BUF",
            "line": "Wk 3 at BUF · 3rd straight road game · ~1,190 mi this trip",
        },
        "BUF": {"game": "MIA @ BUF", "line": "Wk 3 vs MIA · 3rd straight home game · 7 days rest"},
        "DAL": {"game": "DAL @ PHI", "line": "a different game"},
    },
    "games": {"MIA @ BUF": ["Travel edge (rule): BUF — MIA on its 3rd straight road game"]},
}


def test_travel_and_rest_ride_the_game_tab_the_matchup_and_the_best_bets():
    out = _render(
        {"news": [], "game_stack": _expanded(), "travel": TRAVEL},
        [{"click": "MIA @ BUF · Sun 12:00 PM"}, {"click": "Matchup"}],
    )
    game = out["steps"][0]
    lines = _lines(game)
    assert "MIA travel & rest: Wk 3 at BUF · 3rd straight road game · ~1,190 mi this trip" in lines
    assert "BUF travel & rest: Wk 3 vs MIA · 3rd straight home game · 7 days rest" in lines
    edges = [n["text"] for n in _flat(game) if n["cls"] == "fb-gb-impact"]
    assert "Travel edge (rule): BUF — MIA on its 3rd straight road game" in edges
    best = [n["text"] for n in _flat(game) if n["cls"] == "fb-gb-bestrow"]
    assert "Travel edge (rule): BUF — MIA on its 3rd straight road game · MIA at BUF" in best
    matchup = out["steps"][1]
    assert (
        "MIA travel & rest: Wk 3 at BUF · 3rd straight road game · ~1,190 mi this trip"
        in _lines(matchup)
    )
    feet = _texts(matchup, "fb-gs-foot")
    assert any("miles between stadiums from ESPN’s schedule (pulled 2026-10-10)" in f for f in feet)


def test_no_schedule_pushed_means_no_travel_lines(rendered):
    assert not [ln for ln in _lines(rendered["anchor"]) if "travel & rest" in ln]
