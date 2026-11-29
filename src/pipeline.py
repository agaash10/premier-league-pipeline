"""
Premier League data pipeline.

Downloads this season's results from football-data.co.uk, cleans them,
works out the league table myself, loads it all into SQLite, checks the data,
and then builds the charts and summary.

Run everything with one command from the project folder:
    python src/pipeline.py
"""

import json
import logging
import os
import sqlite3
import sys
from datetime import date, datetime
from io import StringIO
from pathlib import Path

import pandas as pd
import requests

# ---------------------------------------------------------------------------
# Settings (update SEASON and KNOWN_TEAMS every summer)
# ---------------------------------------------------------------------------

SEASON = "2627"                 # football-data.co.uk's code for 2026/27
SEASON_LABEL = "2026/27"
DATA_URL = f"https://football-data.co.uk/mmz4281/{SEASON}/E0.csv"   # E0 = Premier League

# Top scorers come from a second source: the football-data.org API (free
# account + API key). The key is NOT in this file; see load_api_key().
SCORERS_URL = "https://api.football-data.org/v4/competitions/PL/scorers"
SCORERS_LIMIT = 30              # how many players to ask for (ties make the top 10 fuzzy)

# The 20 teams this season, spelled the way football-data.co.uk spells them.
# The quality check uses this list to catch typos or a renamed team.
KNOWN_TEAMS = {
    "Arsenal", "Aston Villa", "Bournemouth", "Brentford", "Brighton", "Chelsea",
    "Coventry", "Crystal Palace", "Everton", "Fulham", "Hull", "Ipswich", "Leeds",
    "Liverpool", "Man City", "Man United", "Newcastle", "Nott'm Forest",
    "Sunderland", "Tottenham",
}

# Other spellings I might see (other sources, older files). Mapping them to
# one name means a team never gets split into two different teams.
TEAM_ALIASES = {
    "Man Utd": "Man United",
    "Manchester United": "Man United",
    "Manchester City": "Man City",
    "Nottingham Forest": "Nott'm Forest",
    "Spurs": "Tottenham",
    "Tottenham Hotspur": "Tottenham",
    "Brighton & Hove Albion": "Brighton",
    "Newcastle United": "Newcastle",
    "Leeds United": "Leeds",
    "Ipswich Town": "Ipswich",
    "Hull City": "Hull",
    "Coventry City": "Coventry",
    # football-data.org (the scorers API) uses slightly different short names.
    # If a new one shows up, the "unknown team" check will catch it and I add it here.
    "Nottingham": "Nott'm Forest",
    "Brighton Hove": "Brighton",
    "Wolverhampton": "Wolves",
}

GAMES_IN_SEASON = 38

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"
DB_PATH = ROOT / "data" / "premier_league.db"
SCHEMA_PATH = ROOT / "sql" / "schema.sql"
LOG_DIR = ROOT / "logs"

for folder in (RAW_DIR, CLEAN_DIR, LOG_DIR):
    folder.mkdir(parents=True, exist_ok=True)

# Logging instead of print() so each run leaves a timestamped record.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(message)s",
    handlers=[logging.FileHandler(LOG_DIR / "pipeline.log"), logging.StreamHandler()],
)
log = logging.getLogger("pipeline")


# ---------------------------------------------------------------------------
# 1. EXTRACT
# ---------------------------------------------------------------------------

def read_csv_text(text: str) -> pd.DataFrame:
    # The file sometimes ends with empty rows/columns, so drop fully empty ones.
    df = pd.read_csv(StringIO(text))
    return df.dropna(how="all").dropna(axis=1, how="all")


def latest_raw_file():
    """Newest saved copy for this season (dates in the name sort correctly)."""
    files = sorted(RAW_DIR.glob(f"E0_{SEASON}_*.csv"))
    return files[-1] if files else None


def extract() -> pd.DataFrame:
    """Download the season CSV. Save a dated copy only if something changed.

    Saving only when the content is different means data/raw doesn't fill up
    with identical files every day, and it tells me if there's new data.
    If the download fails, fall back to the last copy I saved.
    """
    previous = latest_raw_file()
    try:
        response = requests.get(DATA_URL, timeout=30)
        response.raise_for_status()  # turns 404 / 500 errors into exceptions
        # utf-8-sig removes the invisible "BOM" character some CSV files start with
        text = response.content.decode("utf-8-sig", errors="replace")
        if not text.startswith("Div"):
            # If the site sends back an error page instead of a CSV, don't use it.
            raise ValueError("download doesn't look like the results CSV")

        if previous is not None and previous.read_text(encoding="utf-8") == text:
            log.info("Downloaded %s: no change since %s (no new matches)", DATA_URL, previous.name)
        else:
            path = RAW_DIR / f"E0_{SEASON}_{date.today().isoformat()}.csv"
            path.write_text(text, encoding="utf-8")
            log.info("Downloaded %s: saved new copy %s", DATA_URL, path.name)
        df = read_csv_text(text)

    except Exception as error:
        log.warning("Download failed (%s)", error)
        if previous is None:
            raise RuntimeError("download failed and there is no saved CSV to fall back on")
        log.warning("Using last saved copy: %s", previous.name)
        df = read_csv_text(previous.read_text(encoding="utf-8"))

    log.info("Extracted %d rows", len(df))
    return df


def load_api_key():
    """Find the football-data.org API key WITHOUT it ever being in the code.

    1. GitHub Actions puts it in an environment variable (from a GitHub Secret).
    2. On my laptop it's in a .env file, which .gitignore keeps off GitHub.
    """
    key = os.environ.get("FOOTBALL_DATA_API_KEY")
    env_file = ROOT / ".env"
    if not key and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("FOOTBALL_DATA_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"')
    return key or None


def latest_scorers_file():
    files = sorted(RAW_DIR.glob(f"scorers_{SEASON}_*.json"))
    return files[-1] if files else None


def extract_scorers():
    """Download the top scorers. Returns the JSON as a dict, or None.

    The scorers are a nice extra, so if anything goes wrong here (no key,
    API down) I log it and carry on. The match pipeline should never fail
    because of this part.
    """
    previous = latest_scorers_file()
    key = load_api_key()
    try:
        if not key:
            raise ValueError("no API key found (set FOOTBALL_DATA_API_KEY or add it to .env)")
        response = requests.get(SCORERS_URL, headers={"X-Auth-Token": key},
                                params={"limit": SCORERS_LIMIT}, timeout=30)
        response.raise_for_status()
        data = response.json()
        if "scorers" not in data:
            raise ValueError("response has no 'scorers' list")

        # Only save a new dated copy if the scorers actually changed.
        old = json.loads(previous.read_text())["scorers"] if previous else None
        if old == data["scorers"]:
            log.info("Scorers: no change since %s", previous.name)
        else:
            path = RAW_DIR / f"scorers_{SEASON}_{date.today().isoformat()}.json"
            path.write_text(json.dumps(data, indent=2))
            log.info("Scorers: saved new copy %s", path.name)
        return data

    except Exception as error:
        log.warning("Scorers download failed (%s)", error)
        if previous is None:
            log.warning("No saved scorers file either, skipping scorers this run")
            return None
        log.warning("Using last saved scorers file: %s", previous.name)
        return json.loads(previous.read_text())


# ---------------------------------------------------------------------------
# 2. TRANSFORM
# ---------------------------------------------------------------------------

def parse_dates(series: pd.Series) -> pd.Series:
    """The site's notes say dd/mm/yy, but this season's file uses dd/mm/yyyy.
    Try the 4 digit year first, then the 2 digit year for anything left."""
    parsed = pd.to_datetime(series, format="%d/%m/%Y", errors="coerce")
    two_digit = pd.to_datetime(series, format="%d/%m/%y", errors="coerce")
    return parsed.fillna(two_digit)


def clean_team_name(name) -> str:
    name = str(name).strip()            # " Arsenal " -> "Arsenal"
    return TEAM_ALIASES.get(name, name)


def clean_matches(raw: pd.DataFrame) -> pd.DataFrame:
    """Keep the columns I need, fix types, drop unplayed and duplicate games."""
    df = raw.rename(columns={
        "Date": "match_date", "Time": "kickoff_time", "HomeTeam": "home_team",
        "AwayTeam": "away_team", "FTHG": "home_goals", "FTAG": "away_goals",
        "FTR": "result", "HS": "home_shots", "AS": "away_shots",
    })
    for optional in ["kickoff_time", "home_shots", "away_shots"]:
        if optional not in df.columns:      # some older seasons don't have these
            df[optional] = None
    df = df[["match_date", "kickoff_time", "home_team", "away_team",
             "home_goals", "away_goals", "result", "home_shots", "away_shots"]].copy()

    df["match_date"] = parse_dates(df["match_date"])
    df["home_team"] = df["home_team"].apply(clean_team_name)
    df["away_team"] = df["away_team"].apply(clean_team_name)
    for col in ["home_goals", "away_goals", "home_shots", "away_shots"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # No score = not played yet (or abandoned). It can't count in the table.
    unplayed = df["home_goals"].isna() | df["away_goals"].isna() | df["match_date"].isna()
    if unplayed.any():
        log.info("Skipping %d rows with no score or no date", unplayed.sum())
    df = df[~unplayed]

    df["home_goals"] = df["home_goals"].astype(int)
    df["away_goals"] = df["away_goals"].astype(int)
    df["home_shots"] = df["home_shots"].astype("Int64")   # Int64 allows blanks
    df["away_shots"] = df["away_shots"].astype("Int64")

    # I work out the result from the score myself instead of trusting the
    # FTR column, so the result can never disagree with the score.
    df["result"] = "D"
    df.loc[df["home_goals"] > df["away_goals"], "result"] = "H"
    df.loc[df["home_goals"] < df["away_goals"], "result"] = "A"

    # Same two teams, same home side = same match. Keep the latest row.
    before = len(df)
    df = df.drop_duplicates(subset=["home_team", "away_team"], keep="last")
    if len(df) < before:
        log.info("Removed %d duplicate matches", before - len(df))

    return df.sort_values(["match_date", "home_team"]).reset_index(drop=True)


def build_team_matches(matches: pd.DataFrame) -> pd.DataFrame:
    """One row per team per match (so every match becomes 2 rows).

    This makes the table much easier: I can just group by team.
    """
    home = pd.DataFrame({
        "match_date": matches["match_date"], "team": matches["home_team"],
        "opponent": matches["away_team"], "venue": "Home",
        "goals_for": matches["home_goals"], "goals_against": matches["away_goals"],
    })
    away = pd.DataFrame({
        "match_date": matches["match_date"], "team": matches["away_team"],
        "opponent": matches["home_team"], "venue": "Away",
        "goals_for": matches["away_goals"], "goals_against": matches["home_goals"],
    })
    tm = pd.concat([home, away], ignore_index=True)
    tm["outcome"] = "D"
    tm.loc[tm["goals_for"] > tm["goals_against"], "outcome"] = "W"
    tm.loc[tm["goals_for"] < tm["goals_against"], "outcome"] = "L"
    tm["points"] = tm["outcome"].map({"W": 3, "D": 1, "L": 0})
    return tm.sort_values(["team", "match_date"]).reset_index(drop=True)


def build_league_table(team_matches: pd.DataFrame) -> pd.DataFrame:
    """Work out the table myself from the results (3 for a win, 1 for a draw)."""
    table = team_matches.groupby("team").agg(
        played=("outcome", "size"),
        won=("outcome", lambda s: (s == "W").sum()),
        drawn=("outcome", lambda s: (s == "D").sum()),
        lost=("outcome", lambda s: (s == "L").sum()),
        goals_for=("goals_for", "sum"),
        goals_against=("goals_against", "sum"),
        points=("points", "sum"),
    ).reset_index()
    table["goal_difference"] = table["goals_for"] - table["goals_against"]

    # Premier League tiebreakers: points, then goal difference, then goals
    # scored. (Head to head comes after that, but I sort by name instead to
    # keep it simple. It basically never gets that far.)
    table = table.sort_values(["points", "goal_difference", "goals_for", "team"],
                              ascending=[False, False, False, True]).reset_index(drop=True)
    table.insert(0, "position", range(1, len(table) + 1))
    return table[["position", "team", "played", "won", "drawn", "lost",
                  "goals_for", "goals_against", "goal_difference", "points"]]


def build_form(team_matches: pd.DataFrame, last_n: int = 5) -> pd.DataFrame:
    """Results and points from each team's last 5 games (oldest first)."""
    recent = team_matches.sort_values("match_date").groupby("team").tail(last_n)
    form = recent.groupby("team").agg(
        form_last5=("outcome", "".join),
        form_points=("points", "sum"),
    ).reset_index()
    return form.sort_values(["form_points", "team"], ascending=[False, True]).reset_index(drop=True)


def build_home_away(team_matches: pd.DataFrame) -> pd.DataFrame:
    """Points and goals split by home and away games."""
    split = team_matches.groupby(["team", "venue"]).agg(
        played=("points", "size"), points=("points", "sum"),
        goals_for=("goals_for", "sum"), goals_against=("goals_against", "sum"),
    ).reset_index()
    # pivot = turn the Home/Away rows into side by side columns
    wide = split.pivot(index="team", columns="venue")
    wide.columns = [f"{venue.lower()}_{stat}" for stat, venue in wide.columns]
    return wide.reset_index()


def build_team_stats(team_matches: pd.DataFrame) -> pd.DataFrame:
    """Goals per game and clean sheets (games where they conceded 0)."""
    stats = team_matches.groupby("team").agg(
        played=("points", "size"),
        goals_for=("goals_for", "sum"),
        goals_against=("goals_against", "sum"),
        clean_sheets=("goals_against", lambda s: (s == 0).sum()),
    ).reset_index()
    stats["goals_per_game"] = (stats["goals_for"] / stats["played"]).round(2)
    stats["conceded_per_game"] = (stats["goals_against"] / stats["played"]).round(2)
    return stats.sort_values("goals_per_game", ascending=False).reset_index(drop=True)


def clean_scorers(data: dict) -> pd.DataFrame:
    """Flatten the API's nested JSON into a simple table, one row per player.

    The JSON looks like {"season": {"currentMatchday": 12}, "scorers": [
    {"player": {...}, "team": {...}, "goals": 10, ...}, ...]}.
    """
    matchday = data["season"]["currentMatchday"]
    rows = []
    for s in data["scorers"]:
        rows.append({
            "matchday": matchday,
            "player_id": s["player"]["id"],
            "player_name": s["player"]["name"],
            "nationality": s["player"].get("nationality"),
            # Use the same team names as the match data so the two sources join up.
            "team": clean_team_name(s["team"]["shortName"]),
            "goals": s.get("goals"),
            "assists": s.get("assists"),      # often null in the API
            "penalties": s.get("penalties"),
            "played_matches": s.get("playedMatches"),
        })
    df = pd.DataFrame(rows)
    for col in ["goals", "assists", "penalties", "played_matches"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")
    df = df.dropna(subset=["goals"])                  # a scorer with no goals number is useless
    return df.drop_duplicates(subset=["player_id"]).reset_index(drop=True)


def transform(raw: pd.DataFrame, scorers_data=None) -> dict:
    matches = clean_matches(raw)
    team_matches = build_team_matches(matches)
    tables = {
        "matches": matches,
        "league_table": build_league_table(team_matches),
        "form": build_form(team_matches),
        "home_away": build_home_away(team_matches),
        "team_stats": build_team_stats(team_matches),
    }
    if scorers_data is not None:
        tables["scorers"] = clean_scorers(scorers_data)
    # Save the clean tables as CSVs too, so I can open them in Excel.
    for name, df in tables.items():
        df.to_csv(CLEAN_DIR / f"{name}.csv", index=False, date_format="%Y-%m-%d")
    log.info("Transformed %d matches into %d tables (saved to data/clean)", len(matches), len(tables))
    return tables


# ---------------------------------------------------------------------------
# 3. LOAD (incremental + idempotent)
# ---------------------------------------------------------------------------

def load(tables: dict, db_path: Path = DB_PATH) -> int:
    """Add only new matches and refresh the standings. Returns # of new matches.

    Incremental: matches already in the database are skipped, so only new
    ones get added. Idempotent: running it twice gives exactly the same
    database as running it once.
    """
    matches = tables["matches"]
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")  # SQLite ignores FKs unless you turn them on
        conn.executescript(SCHEMA_PATH.read_text())

        # Teams first (parent table). INSERT OR IGNORE = skip if it's already there.
        all_teams = set(matches["home_team"]) | set(matches["away_team"])
        if "scorers" in tables:
            all_teams |= set(tables["scorers"]["team"])   # an unknown name here gets caught by validate()
        all_teams = sorted(all_teams)
        conn.executemany("INSERT OR IGNORE INTO teams (team_name) VALUES (?)",
                         [(t,) for t in all_teams])
        team_ids = dict(conn.execute("SELECT team_name, team_id FROM teams"))

        rows = [
            (SEASON_LABEL, m.match_date.strftime("%Y-%m-%d"),
             None if pd.isna(m.kickoff_time) else str(m.kickoff_time),
             team_ids[m.home_team], team_ids[m.away_team], m.home_goals, m.away_goals, m.result,
             None if pd.isna(m.home_shots) else int(m.home_shots),
             None if pd.isna(m.away_shots) else int(m.away_shots))
            for m in matches.itertuples()
        ]
        before = conn.total_changes
        # ON CONFLICT DO NOTHING: if this season + home team + away team is
        # already stored, skip it. That's what stops duplicates.
        conn.executemany(
            """INSERT INTO matches (season, match_date, kickoff_time, home_team_id, away_team_id,
                                    home_goals, away_goals, result, home_shots, away_shots)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (season, home_team_id, away_team_id) DO NOTHING""",
            rows,
        )
        new_matches = conn.total_changes - before

        # Standings are a snapshot of "right now", so I replace this season's
        # rows. I only do it when something changed, so a day with no new
        # matches leaves the database file exactly as it was (no pointless
        # commit from GitHub Actions).
        has_standings = conn.execute("SELECT COUNT(*) FROM standings WHERE season = ?",
                                     (SEASON_LABEL,)).fetchone()[0] > 0
        if new_matches > 0 or not has_standings:
            standings = tables["league_table"].merge(tables["form"], on="team")
            conn.execute("DELETE FROM standings WHERE season = ?", (SEASON_LABEL,))
            conn.executemany(
                """INSERT INTO standings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(SEASON_LABEL, team_ids[r.team], r.position, r.played, r.won, r.drawn, r.lost,
                  r.goals_for, r.goals_against, r.goal_difference, r.points,
                  r.form_last5, r.form_points) for r in standings.itertuples()],
            )

        if "scorers" in tables:
            load_scorers(conn, tables["scorers"], team_ids)
        conn.commit()
    finally:
        conn.close()

    log.info("Loaded: %d new matches (%d already in the database)", new_matches, len(rows) - new_matches)
    return new_matches


def none_if_na(value):
    """sqlite3 doesn't understand pandas' <NA>, so turn it into None (NULL)."""
    return None if pd.isna(value) else int(value)


def load_scorers(conn, scorers: pd.DataFrame, team_ids: dict) -> None:
    """Save one snapshot per player per matchday.

    The upserts only UPDATE when a number actually changed (the WHERE part).
    If nothing changed, nothing gets written, so the database file stays
    identical and GitHub Actions has nothing to commit.
    """
    conn.executemany(
        """INSERT INTO players (player_id, player_name, nationality) VALUES (?, ?, ?)
           ON CONFLICT (player_id) DO UPDATE SET
               player_name = excluded.player_name, nationality = excluded.nationality
           WHERE player_name != excluded.player_name
              OR nationality IS NOT excluded.nationality""",
        [(int(r.player_id), r.player_name, r.nationality) for r in scorers.itertuples()],
    )
    before = conn.total_changes
    conn.executemany(
        """INSERT INTO scorer_snapshots (season, matchday, player_id, team_id, goals,
                                         assists, penalties, played_matches)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (season, matchday, player_id) DO UPDATE SET
               team_id = excluded.team_id, goals = excluded.goals, assists = excluded.assists,
               penalties = excluded.penalties, played_matches = excluded.played_matches
           WHERE goals != excluded.goals OR team_id != excluded.team_id
              OR assists IS NOT excluded.assists OR penalties IS NOT excluded.penalties
              OR played_matches IS NOT excluded.played_matches""",
        [(SEASON_LABEL, int(r.matchday), int(r.player_id), team_ids[r.team], int(r.goals),
          none_if_na(r.assists), none_if_na(r.penalties), none_if_na(r.played_matches))
         for r in scorers.itertuples()],
    )
    log.info("Loaded scorers for matchday %d: %d rows added or changed",
             scorers["matchday"].iloc[0], conn.total_changes - before)


# ---------------------------------------------------------------------------
# 4. VALIDATE
# ---------------------------------------------------------------------------

def validate(tables: dict, db_path: Path = DB_PATH) -> bool:
    """Run quality checks on the database, print a report and save it."""
    conn = sqlite3.connect(db_path)
    q = lambda sql, params=(): conn.execute(sql, params).fetchall()  # noqa: E731
    checks = []  # (name, passed, details)

    dups = q("""SELECT COUNT(*) FROM (SELECT season, home_team_id, away_team_id FROM matches
                GROUP BY season, home_team_id, away_team_id HAVING COUNT(*) > 1)""")[0][0]
    checks.append(("No duplicate matches", dups == 0, f"{dups} duplicates"))

    missing = q("SELECT COUNT(*) FROM matches WHERE home_goals IS NULL OR away_goals IS NULL")[0][0]
    checks.append(("No missing scores", missing == 0, f"{missing} matches missing a score"))

    in_db = q("SELECT COUNT(*) FROM matches WHERE season = ?", (SEASON_LABEL,))[0][0]
    expected = len(tables["matches"])
    checks.append(("Match count matches the source", in_db == expected,
                   f"{expected} in source, {in_db} in database"))

    unknown = sorted(t for (t,) in q("SELECT team_name FROM teams") if t not in KNOWN_TEAMS)
    checks.append(("No unknown team names", not unknown,
                   f"unknown: {unknown} (fix in TEAM_ALIASES)" if unknown else "all 20 known"))

    # Plausible games played: nobody over 38, and teams shouldn't be more than
    # a few games apart (postponements happen, but not 5+ games' worth).
    played = dict(q("SELECT t.team_name, s.played FROM standings s JOIN teams t USING (team_id) "
                    "WHERE season = ?", (SEASON_LABEL,)))
    spread = max(played.values()) - min(played.values()) if played else 0
    plausible = len(played) == 20 and max(played.values(), default=0) <= GAMES_IN_SEASON and spread <= 3
    checks.append(("Plausible games played per team", plausible,
                   f"{len(played)} teams, {min(played.values(), default=0)} to {max(played.values(), default=0)} games"))

    bad_points = q("""SELECT COUNT(*) FROM standings
                      WHERE points != 3 * won + drawn OR played != won + drawn + lost""")[0][0]
    checks.append(("Points = 3 x wins + draws", bad_points == 0, f"{bad_points} teams don't add up"))

    gf, ga = q("SELECT SUM(goals_for), SUM(goals_against) FROM standings WHERE season = ?",
               (SEASON_LABEL,))[0]
    checks.append(("Total goals scored = total conceded", gf == ga, f"{gf} scored, {ga} conceded"))

    if "scorers" in tables:
        checks += validate_scorers(conn, tables["scorers"])
    conn.close()

    passed = sum(ok for _, ok, _ in checks)
    lines = [f"DATA QUALITY REPORT  {datetime.now():%Y-%m-%d %H:%M:%S}  (season {SEASON_LABEL})", "=" * 76]
    lines += [f"[{'PASS' if ok else 'FAIL'}] {name:<38} {details}" for name, ok, details in checks]
    lines += ["=" * 76, f"{passed} passed, {len(checks) - passed} failed"]
    report = "\n".join(lines)
    print("\n" + report + "\n")
    path = LOG_DIR / f"quality_report_{datetime.now():%Y%m%d_%H%M%S}.txt"
    path.write_text(report + "\n")
    log.info("Quality report saved to %s", path.relative_to(ROOT))
    return passed == len(checks)


def validate_scorers(conn, scorers: pd.DataFrame) -> list:
    """Extra checks for the top scorers data."""
    checks = []
    matchday = int(scorers["matchday"].iloc[0])

    # Everything from the API made it into the database with the same goals.
    stored = pd.read_sql_query(
        "SELECT player_id, goals FROM scorer_snapshots WHERE season = ? AND matchday = ?",
        conn, params=(SEASON_LABEL, matchday))
    merged = scorers[["player_id", "goals"]].astype(int).merge(
        stored, on="player_id", how="left", suffixes=("_api", "_db"))
    mismatched = int((merged["goals_api"] != merged["goals_db"]).sum())
    checks.append(("Scorers stored match the API", mismatched == 0,
                   f"{len(scorers)} players, matchday {matchday}, {mismatched} mismatched"))

    # A player's season total can't go DOWN from one matchday to a later one.
    went_down = conn.execute(
        """SELECT COUNT(*) FROM scorer_snapshots a
           JOIN scorer_snapshots b ON b.player_id = a.player_id AND b.season = a.season
                                  AND b.matchday > a.matchday
           WHERE b.goals < a.goals""").fetchone()[0]
    checks.append(("Player goal totals never go down", went_down == 0,
                   f"{went_down} cases of goals decreasing"))

    # A team's scorers can't have more goals than the team scored in total.
    # The two sources update at different times, so I only compare teams where
    # the API hasn't seen more games than my match data has.
    played = dict(conn.execute(
        "SELECT t.team_name, s.played FROM standings s JOIN teams t USING (team_id) WHERE season = ?",
        (SEASON_LABEL,)).fetchall())
    team_goals = dict(conn.execute(
        "SELECT t.team_name, s.goals_for FROM standings s JOIN teams t USING (team_id) WHERE season = ?",
        (SEASON_LABEL,)).fetchall())
    per_team = scorers.groupby("team").agg(goals=("goals", "sum"), api_played=("played_matches", "max"))
    too_many = [team for team, r in per_team.iterrows()
                if team in team_goals and pd.notna(r.api_played) and r.api_played <= played[team]
                and r.goals > team_goals[team]]
    checks.append(("Team's scorers <= team's total goals", not too_many,
                   f"too many goals for: {too_many}" if too_many else "ok"))
    return checks


# ---------------------------------------------------------------------------
# Run it all
# ---------------------------------------------------------------------------

def run_pipeline() -> bool:
    log.info("===== Pipeline started (season %s) =====", SEASON_LABEL)
    raw = extract()
    scorers_data = extract_scorers()
    tables = transform(raw, scorers_data)
    load(tables)
    ok = validate(tables)
    log.info("===== Pipeline finished: %s =====", "all checks passed" if ok else "SOME CHECKS FAILED")
    return ok


if __name__ == "__main__":
    ok = run_pipeline()
    if ok:
        # Only build charts and the summary from data that passed the checks.
        import analysis
        analysis.run_analysis()
    # Exit code 1 if checks failed, so GitHub Actions marks the run as failed.
    sys.exit(0 if ok else 1)
