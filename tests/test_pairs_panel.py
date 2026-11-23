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
