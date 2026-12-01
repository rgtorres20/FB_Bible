"""Best 2 (owner, Nov 23: "go more in depth on my picks -- we want to look
for high probability", then "we always have to pick 2 from different games
for each sport").

Runs the real mobile.js against the served page's FFBets anchor (the
harness in tests/test_gamebets_panel.py). Every number asserted here is
arithmetic on the fixture's game logs, worked out in the comments.
"""

from __future__ import annotations

from tests.test_gamebets_panel import _flat, _game, _lines, _render, _texts

FUTURE = "2099-11-29T18:00Z"


def _prop(name, pos, team, log, **line):
    return {"name": name, "position": pos, "team": team, "injury": "", "log": {"26": log}, **line}


def _games(rows, key):
    return [{"w": w + 1, key: v} for w, v in enumerate(rows)]


def _hill():
    # rec_yd 90,110,40,70,95,60 -> 80th-pct cut is the 5th best (60): line
    # 59.5, over in 5 of 6. Catches 6,8,4,7,9,5 -> cut 5: line 4.5, 5 of 6.
    log = [
        {"w": i + 1, "rec": r, "rec_yd": y}
        for i, (r, y) in enumerate(zip([6, 8, 4, 7, 9, 5], [90, 110, 40, 70, 95, 60], strict=True))
    ]
    return _prop("Tyreek Hill", "WR", "MIA", log, rec=6.5, rec_yd=90.0)


def _lamb():
    # rec_yd 100,80,120,90,85,110,70 -> 7 games, cut is the 6th best (80):
    # line 79.5, over in 6 of 7.
    log = [
        {"w": i + 1, "rec": r, "rec_yd": y}
        for i, (r, y) in enumerate(
            zip([7, 6, 9, 8, 7, 8, 5], [100, 80, 120, 90, 85, 110, 70], strict=True)
        )
    ]
    return _prop("CeeDee Lamb", "WR", "DAL", log, rec=7.0, rec_yd=95.0)


def _hurt():
    # A perfect record -- and Questionable, so never offered.
    p = _prop("Hurt Guy", "WR", "BUF", _games([150] * 8, "rec_yd"), rec_yd=120.0)
    p["injury"] = "Questionable"
    return p


def _scen(*props):
    return {
        "script": [],
        "touchdowns": [],
        "passing": [],
        "rushing": None,
        "receiving": None,
        "stack": None,
        "props": list(props),
    }


def _stack():
    return {
        "week": 12,
        "source": "Rotowire via Sleeper",
        "as_of": "2026-11-23",
        "leagues": [{"key": "nddpl", "name": "NDDPL"}],
        "default_league": "nddpl",
        "uncovered": [],
        "games": [
            _game(
                "MIA @ BUF", "MIA", "BUF", "Sun Nov 29 · 12:00 PM", FUTURE, _scen(_hill(), _hurt())
            ),
            _game("DAL @ PHI", "DAL", "PHI", "Sun Nov 29 · 3:25 PM", FUTURE, _scen(_lamb())),
            # Already kicked off: a perfect record here cannot be bet.
            _game(
                "NYJ @ NE",
                "NYJ",
                "NE",
                "Thu Nov 26 · 7:15 PM",
                "2020-11-26T01:15Z",
                _scen(
                    _prop("Garrett Wilson", "WR", "NYJ", _games([200] * 9, "rec_yd"), rec_yd=99.0)
                ),
            ),
        ],
    }


def _pair(node):
    return [n["text"] for n in _flat(node) if n["cls"] == "fb-gb-bestrow fb-gb-pairleg"]


def test_best_two_takes_the_top_legs_from_different_games():
    out = _render({"news": [], "game_stack": _stack()}, [])
    anchor = out["anchor"]
    assert _texts(anchor, "fb-gb-sidehead")[0] == "Best 2 · NFL · different games"
    assert _pair(anchor) == [
        "CeeDee Lamb (WR · DAL) More than 79.5 receiving yds — over in 6 of 7 games this season"
        " — DAL at PHI · Sun Nov 29 · 3:25 PM",
        "Tyreek Hill (WR · MIA) More than 59.5 receiving yds — over in 5 of 6 games this season"
        " — MIA at BUF · Sun Nov 29 · 12:00 PM",
    ]
    # 6/7 x 5/6 = 0.714
    assert "Both hit: ≈71% if each repeats his season rate" in _lines(anchor)
    text = " ".join(n["text"] or "" for n in _flat(anchor))
    assert "Hurt Guy" not in text.split("Game by game")[0]
    assert "Garrett Wilson" not in text


def test_the_second_leg_never_comes_from_the_first_legs_game():
    """Lamb's catches (6 of 7) outrank Hill's yards (5 of 6), but they are
    the same game as Lamb's yards -- so Hill is the partner, and Lamb's
    catches wait in the next-best list."""
    out = _render({"news": [], "game_stack": _stack()}, [])
    rest = [n["text"] for n in _flat(out["anchor"]) if n["cls"] == "fb-gb-bestrow"]
    assert any(r.startswith("CeeDee Lamb (WR · DAL) More than 5.5 receptions") for r in rest)
    assert [r.split(" (")[0] for r in _pair(out["anchor"])] == ["CeeDee Lamb", "Tyreek Hill"]


def test_a_typed_line_replaces_the_safe_line_on_the_side_his_games_favour():
    """Hill at the app's 7.5 catches: over in 2 of 6 (8, 9), under in 4 --
    so the leg reads Less, 4 of 6, and drops below the pair."""
    out = _render(
        {"news": [], "game_stack": _stack()},
        [
            {"click": "MIA @ BUF · Sun 12:00 PM"},
            {"click": "Receptions"},
            {"type": {"nth": 0, "value": "7.5"}},
        ],
    )
    rows = [n["text"] for n in _flat(out["steps"][2]) if "fb-gb-bestrow" in n["cls"]]
    assert any(
        r.startswith(
            "Tyreek Hill (WR · MIA) Less than 7.5 receptions (your line) — under in 4 of 6"
        )
        for r in rows
    )


def test_one_game_alone_cannot_make_a_pair():
    stack = _stack()
    stack["games"] = stack["games"][:1]
    out = _render({"news": [], "game_stack": stack}, [])
    notes = _texts(out["anchor"], "fb-gs-note")
    assert any(n.startswith("Only one game has a leg") for n in notes)


def _nba():
    def player(pid, name, team, pts):
        return {
            "id": pid,
            "name": name,
            "team": team,
            "pos": "G",
            "status": "",
            "note": "",
            "this": {"n": len(pts), "pts": sum(pts) / len(pts)},
            "last": None,
            "g": {"this": [[v, 0, 0] for v in pts], "last": []},
            "recent": [],
        }

    def game(code, away, home, players, tip="2099-11-24T00:30Z"):
        return {
            "game": code,
            "away": away,
            "home": home,
            "tip": "Mon 6:30 PM CT",
            "tip_iso": tip,
            "state": "pre",
            "players": {away: players, home: []},
            "injuries": [],
            "allowed": {},
        }

    # Brunson: 30,28,25,32,27,26,31,29 -> 8 games, cut is the 7th best (26):
    # line 25.5, 7 of 8. Young: 20,22,18,25,21,19,24,23,26,17 -> 10 games,
    # cut the 8th best (19): line 18.5, 8 of 10.
    return {
        "league": "nba",
        "day": "2026-11-23",
        "day_label": "Mon Nov 23",
        "this_label": "'26-27",
        "last_label": "'25-26",
        "source": "ESPN",
        "as_of": "Nov 23",
        "injuries_as_of": "",
        "games": [
            game(
                "NYK @ BOS",
                "NYK",
                "BOS",
                [player("1", "Jalen Brunson", "NYK", [30, 28, 25, 32, 27, 26, 31, 29])],
            ),
            game(
                "ATL @ MIA",
                "ATL",
                "MIA",
                [player("2", "Trae Young", "ATL", [20, 22, 18, 25, 21, 19, 24, 23, 26, 17])],
            ),
        ],
        "uncovered": [],
    }


def test_the_nba_gets_its_own_best_two_from_real_games_only():
    out = _render({"news": [], "game_stack": _stack(), "nba_stack": _nba()}, [{"click": "NBA"}])
    nba = out["steps"][0]
    assert _texts(nba, "fb-gb-sidehead")[0] == "Best 2 · NBA · different games"
    pair = _pair(nba)
    assert pair[0].startswith(
        "Jalen Brunson (G · NYK) More than 25.5 points — over in 7 of 8 games"
    )
    assert any(p.startswith("Trae Young (G · ATL) More than ") for p in pair)
    assert "model" not in " ".join(pair)  # no NBA projection, so no model chance


# --- Player history (owner, Dec 1, with a prop-research site's player
# screen: "help me see what I should choose based on previous games") -------


def _history_stack():
    stack = _stack()
    hill = stack["games"][0]["scenarios"]["props"][0]
    # This season's catches 6,8,4,7,9,5 vs NE,NYJ,LAC,BUF,KC,DEN; last
    # season's 3,7 with one of them against this week's opponent, BUF.
    for gm, opp, tgt in zip(
        hill["log"]["26"],
        ["NE", "NYJ", "LAC", "BUF", "KC", "DEN"],
        [9, 11, 6, 10, 12, 8],
        strict=True,
    ):
        gm["o"], gm["rec_tgt"] = opp, tgt
    hill["log"]["25"] = [{"w": 3, "o": "BUF", "rec": 3}, {"w": 9, "o": "NE", "rec": 7}]
    return stack


def _history(steps):
    base = [{"click": "MIA @ BUF · Sun 12:00 PM"}, {"click": "Receptions"}, {"click": "History ›"}]
    out = _render({"news": [], "game_stack": _history_stack()}, base + steps)
    return out["steps"]


def _rate(node):
    box = next(n for n in _flat(node) if n["cls"] == "fb-rs-rate")
    return [k["text"] for k in box["kids"]]


def _bars(node):
    return [
        (n["kids"][0]["kids"][0]["text"], n["kids"][0]["cls"].split()[-1], n["kids"][1]["text"])
        for n in _flat(node)
        if n["cls"].startswith("fb-rs-col")
    ]


def test_history_charts_every_game_against_the_line_he_has_cleared():
    """Opens on the 80% line (4.5 catches: over in 5 of his 6 this season)
    and the last 10 -- here all 8 games across both seasons, oldest first.
    Over 4.5: 7,6,8,7,9,5 hit; 3 and 4 miss -> 6 of 8 = 75%."""
    view = _history([])[2]
    assert _texts(view, "fb-gs-game") == ["Tyreek Hill"]
    assert _texts(view, "fb-rs-line") == ["Line 4.5"]
    assert _rate(view) == ["75%", "over 4.5 in 6 of 8 (6-2) · avg 6.1"]
    assert _bars(view) == [
        ("3", "fb-rs-miss", "BUF"),
        ("7", "fb-rs-hit", "NE"),
        ("6", "fb-rs-hit", "NE"),
        ("8", "fb-rs-hit", "NYJ"),
        ("4", "fb-rs-miss", "LAC"),
        ("7", "fb-rs-hit", "BUF"),
        ("9", "fb-rs-hit", "KC"),
        ("5", "fb-rs-hit", "DEN"),
    ]


def test_history_splits_the_rate_by_window_and_by_this_opponent():
    view = _history([])[2]
    chips = [n["text"] for n in _flat(view) if n["tag"] == "button" and "%" in (n["text"] or "")]
    # L5: 8,4,7,9,5 -> 4 of 5. vs BUF: 3 and 7 -> 1 of 2. '26: 5 of 6. '25: 1 of 2.
    assert chips == ["Last 5 80%", "Last 10 75%", "vs BUF 50%", "'26 83%", "'25 50%", "All 75%"]
    h2h = _history([{"click": "vs BUF 50%"}])[3]
    assert _rate(h2h) == ["50%", "over 4.5 in 1 of 2 (1-1) · avg 5"]
    assert [b[2] for b in _bars(h2h)] == ["BUF", "BUF"]


def test_history_steps_the_line_and_flips_the_side():
    """Two steps up to 5.5: over in 7,6,8,7,9 = 5 of 8 (63%). Under 5.5 is
    then 3 of 8 (38%)."""
    steps = _history([{"click": "+"}, {"click": "+"}, {"click": "Under"}])
    assert _texts(steps[4], "fb-rs-line") == ["Line 5.5"]
    assert _rate(steps[4])[0] == "63%"
    assert _rate(steps[5]) == ["38%", "under 5.5 in 3 of 8 (3-5) · avg 6.1"]


def test_history_logs_each_game_newest_first_with_his_targets():
    view = _history([])[2]
    rows = [[k["text"] for k in n["kids"]] for n in _flat(view) if n["cls"] == "fb-rs-row"]
    assert rows[0] == ["'26 Wk 6", "DEN", "5", "8", "✓"]
    assert rows[2] == ["'26 Wk 4", "BUF", "7", "10", "✓"]
    assert rows[3] == ["'26 Wk 3", "LAC", "4", "6", "✗"]
    assert rows[-1] == ["'25 Wk 3", "BUF", "3", "0", "✗"]


def test_history_goes_back_to_the_game():
    back = _history([{"click": "← Back to MIA at BUF"}])[3]
    assert not [n for n in _flat(back) if n["cls"] == "fb-rs-rate"]
    assert "Tyreek Hill" in " ".join(n["text"] or "" for n in _flat(back))


def test_history_names_the_current_streak_and_marks_where_the_season_turns():
    """Newest first: 5, 9, 7 are over 4.5, then LAC's 4 breaks it."""
    view = _history([])[2]
    assert "Streak: over 4.5 in each of his last 3 games" in _lines(view)
    cols = [n["cls"] for n in _flat(view) if n["cls"].startswith("fb-rs-col")]
    assert cols.index("fb-rs-col fb-rs-new") == 2  # the first '26 game
