"""
Tests for my transform functions. Run with:  pytest

The main idea: a tiny made up league where I can work out the right table by
hand, then check my code gets the same answer.
"""

import pandas as pd

from pipeline import build_form, build_league_table, build_team_matches, clean_matches, clean_scorers


def mini_league_raw():
    """3 teams, 4 games. Worked out by hand:

    A 2-0 B   -> A win
    B 1-1 C   -> draw
    C 0-3 A   -> A win
    B 2-1 A   -> B win

    A: P3 W2 D0 L1, GF 6 GA 2, GD +4, 6 pts
    B: P3 W1 D1 L1, GF 3 GA 4, GD -1, 4 pts
    C: P2 W0 D1 L1, GF 1 GA 4, GD -3, 1 pt
    """
    return pd.DataFrame({
        "Date": ["01/08/2026", "08/08/26", "15/08/2026", "22/08/2026"],   # mixed date formats
        "HomeTeam": ["A", "B", "C", "B"],
        "AwayTeam": ["B", "C", "A", "A"],
        "FTHG": [2, 1, 0, 2],
        "FTAG": [0, 1, 3, 1],
        "FTR": ["H", "D", "A", "H"],
    })


def test_league_table_matches_hand_calculation():
    table = build_league_table(build_team_matches(clean_matches(mini_league_raw())))
    table = table.set_index("team")

    assert list(table.index) == ["A", "B", "C"]            # sorted by points
    assert table.loc["A", ["played", "won", "drawn", "lost", "points"]].tolist() == [3, 2, 0, 1, 6]
    assert table.loc["B", ["goals_for", "goals_against", "goal_difference", "points"]].tolist() == [3, 4, -1, 4]
    assert table.loc["C", "points"] == 1
    assert table.loc["A", "position"] == 1


def test_clean_matches_handles_dates_names_duplicates_and_unplayed():
    raw = pd.DataFrame({
        "Date": ["01/08/2026", "01/08/2026", "08/08/26", "15/08/2026"],
        "HomeTeam": ["Man Utd", "Man Utd", " Arsenal ", "Leeds"],
        "AwayTeam": ["Arsenal", "Arsenal", "Leeds", "Man United"],
        "FTHG": [1, 1, 2, None],                  # last game not played yet
        "FTAG": [0, 0, 2, None],
        "FTR": ["H", "H", "D", None],
    })
    df = clean_matches(raw)

    assert len(df) == 2                                        # duplicate + unplayed removed
    assert df["home_team"].tolist() == ["Man United", "Arsenal"]  # alias fixed, spaces trimmed
    assert df["match_date"].dt.strftime("%Y-%m-%d").tolist() == ["2026-08-01", "2026-08-08"]
    assert df["result"].tolist() == ["H", "D"]


def test_tiebreak_uses_goal_difference_then_goals_scored():
    raw = pd.DataFrame({
        "Date": ["01/08/2026", "02/08/2026", "03/08/2026"],
        "HomeTeam": ["X", "Y", "Z"],
        "AwayTeam": ["W", "W", "W"],
        "FTHG": [3, 1, 4],          # X, Y and Z all win (3 pts each)
        "FTAG": [0, 0, 1],          # GD: X +3, Y +1, Z +3 (but Z scored more than X)
        "FTR": ["H", "H", "H"],
    })
    table = build_league_table(build_team_matches(clean_matches(raw)))
    assert table["team"].tolist()[:3] == ["Z", "X", "Y"]


def test_form_uses_only_the_last_five_games():
    # Team A: L, W, W, W, D, W  -> last 5 = W W W D W = 13 points
    results = [(0, 1), (1, 0), (2, 0), (3, 1), (1, 1), (2, 1)]
    raw = pd.DataFrame({
        "Date": [f"{day:02d}/09/2026" for day in range(1, 7)],
        "HomeTeam": ["A"] * 6,
        "AwayTeam": [f"Opp{i}" for i in range(6)],
        "FTHG": [h for h, _ in results],
        "FTAG": [a for _, a in results],
        "FTR": ["A", "H", "H", "H", "D", "H"],
    })
    form = build_form(build_team_matches(clean_matches(raw))).set_index("team")
    assert form.loc["A", "form_last5"] == "WWWDW"
    assert form.loc["A", "form_points"] == 13


def test_clean_scorers_flattens_api_json_and_fixes_team_names():
    # Same shape as the real football-data.org response (trimmed down)
    data = {
        "season": {"currentMatchday": 12},
        "scorers": [
            {"player": {"id": 1, "name": "Player One", "nationality": "Norway"},
             "team": {"shortName": "Man City"}, "goals": 10, "assists": None,
             "penalties": None, "playedMatches": 12},
            {"player": {"id": 2, "name": "Player Two", "nationality": "England"},
             "team": {"shortName": "Nottingham"}, "goals": 6, "assists": 1,
             "penalties": None, "playedMatches": 11},
        ],
    }
    df = clean_scorers(data)

    assert df["matchday"].tolist() == [12, 12]
    assert df["team"].tolist() == ["Man City", "Nott'm Forest"]    # API name mapped to CSV name
    assert df["goals"].tolist() == [10, 6]
    assert df["assists"].isna().tolist() == [True, False]          # null stays empty, not 0
