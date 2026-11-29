-- Database tables for the Premier League tracker.
-- "IF NOT EXISTS" means running this again doesn't wipe anything, which
-- matters because the database keeps growing as the season goes on.

CREATE TABLE IF NOT EXISTS teams (
    team_id    INTEGER PRIMARY KEY,
    team_name  TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS matches (
    match_id      INTEGER PRIMARY KEY,
    season        TEXT    NOT NULL,          -- e.g. '2026/27'
    match_date    TEXT    NOT NULL,          -- YYYY-MM-DD
    kickoff_time  TEXT,
    home_team_id  INTEGER NOT NULL,
    away_team_id  INTEGER NOT NULL,
    home_goals    INTEGER NOT NULL CHECK (home_goals >= 0),
    away_goals    INTEGER NOT NULL CHECK (away_goals >= 0),
    result        TEXT    NOT NULL CHECK (result IN ('H', 'D', 'A')),
    home_shots    INTEGER,
    away_shots    INTEGER,
    FOREIGN KEY (home_team_id) REFERENCES teams (team_id),
    FOREIGN KEY (away_team_id) REFERENCES teams (team_id),
    -- Each team hosts each other team exactly once per season, so this
    -- combination identifies a match. I didn't include the date because
    -- postponed games get moved, and I don't want a moved game counted twice.
    UNIQUE (season, home_team_id, away_team_id)
);

CREATE TABLE IF NOT EXISTS standings (
    season          TEXT    NOT NULL,
    team_id         INTEGER NOT NULL,
    position        INTEGER NOT NULL,
    played          INTEGER NOT NULL,
    won             INTEGER NOT NULL,
    drawn           INTEGER NOT NULL,
    lost            INTEGER NOT NULL,
    goals_for       INTEGER NOT NULL,
    goals_against   INTEGER NOT NULL,
    goal_difference INTEGER NOT NULL,
    points          INTEGER NOT NULL,
    form_last5      TEXT,                    -- e.g. 'WWDLW' (oldest -> newest)
    form_points     INTEGER,                 -- points from those 5 games
    PRIMARY KEY (season, team_id),
    FOREIGN KEY (team_id) REFERENCES teams (team_id)
);

-- Players come from the football-data.org API, so I use THEIR player id as
-- the primary key. That way the same player always gets the same id.
CREATE TABLE IF NOT EXISTS players (
    player_id    INTEGER PRIMARY KEY,
    player_name  TEXT NOT NULL,
    nationality  TEXT
);

-- One row per player per matchday. Keeping a snapshot for every matchday
-- (instead of overwriting) is what lets me chart the Golden Boot race over
-- the season.
CREATE TABLE IF NOT EXISTS scorer_snapshots (
    season          TEXT    NOT NULL,
    matchday        INTEGER NOT NULL,
    player_id       INTEGER NOT NULL,
    team_id         INTEGER NOT NULL,     -- team at the time (players can transfer in January)
    goals           INTEGER NOT NULL CHECK (goals >= 0),
    assists         INTEGER,              -- the API sometimes sends null
    penalties       INTEGER,
    played_matches  INTEGER,
    PRIMARY KEY (season, matchday, player_id),
    FOREIGN KEY (player_id) REFERENCES players (player_id),
    FOREIGN KEY (team_id) REFERENCES teams (team_id)
);

-- A view = a saved query I can use like a table. It turns each match into
-- two rows, one from each team's point of view, which makes "per team"
-- questions (form, unbeaten runs, home vs away) much easier to write.
CREATE VIEW IF NOT EXISTS team_matches AS
SELECT m.season, m.match_date, t.team_name AS team, o.team_name AS opponent, 'Home' AS venue,
       m.home_goals AS goals_for, m.away_goals AS goals_against,
       CASE m.result WHEN 'H' THEN 'W' WHEN 'D' THEN 'D' ELSE 'L' END AS outcome
FROM matches m
JOIN teams t ON t.team_id = m.home_team_id
JOIN teams o ON o.team_id = m.away_team_id
UNION ALL
SELECT m.season, m.match_date, t.team_name, o.team_name, 'Away',
       m.away_goals, m.home_goals,
       CASE m.result WHEN 'A' THEN 'W' WHEN 'D' THEN 'D' ELSE 'L' END
FROM matches m
JOIN teams t ON t.team_id = m.away_team_id
JOIN teams o ON o.team_id = m.home_team_id;
