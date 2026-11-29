-- Analysis queries. analysis.py splits this file on the "-- name:" lines and
-- runs each query. Every query looks at the latest season in the database.
--
-- Note: the match CSV has team level data only, so "highest scoring teams"
-- uses it. Player goals come from the football-data.org API (scorer_snapshots).


-- name: highest_scoring_teams
SELECT team,
       COUNT(*)                              AS played,
       SUM(goals_for)                        AS goals,
       ROUND(1.0 * SUM(goals_for) / COUNT(*), 2) AS goals_per_game
FROM team_matches
WHERE season = (SELECT MAX(season) FROM matches)
GROUP BY team
ORDER BY goals DESC, goals_per_game DESC
LIMIT 10;


-- name: best_home_record
-- Points per game instead of total points, because teams may have played a
-- different number of home games so far.
SELECT team,
       COUNT(*)                                          AS home_played,
       SUM(outcome = 'W')                                AS won,
       SUM(outcome = 'D')                                AS drawn,
       SUM(outcome = 'L')                                AS lost,
       SUM(CASE outcome WHEN 'W' THEN 3 WHEN 'D' THEN 1 ELSE 0 END) AS points,
       ROUND(1.0 * SUM(CASE outcome WHEN 'W' THEN 3 WHEN 'D' THEN 1 ELSE 0 END) / COUNT(*), 2)
                                                         AS points_per_game
FROM team_matches
WHERE venue = 'Home' AND season = (SELECT MAX(season) FROM matches)
GROUP BY team
ORDER BY points_per_game DESC, points DESC
LIMIT 5;


-- name: biggest_wins
SELECT m.match_date,
       h.team_name AS home_team,
       m.home_goals || ' - ' || m.away_goals AS score,
       a.team_name AS away_team,
       ABS(m.home_goals - m.away_goals) AS margin
FROM matches m
JOIN teams h ON h.team_id = m.home_team_id
JOIN teams a ON a.team_id = m.away_team_id
WHERE m.season = (SELECT MAX(season) FROM matches)
  AND m.result != 'D'
ORDER BY margin DESC, m.home_goals + m.away_goals DESC, m.match_date
LIMIT 5;


-- name: longest_unbeaten_run
-- Trick: keep a running count of losses for each team. Every game between
-- two losses has the same count, so grouping by that count gives each
-- unbeaten run. Then I keep each team's longest one.
WITH numbered AS (
    SELECT team, match_date, outcome,
           SUM(CASE WHEN outcome = 'L' THEN 1 ELSE 0 END)
               OVER (PARTITION BY team ORDER BY match_date ROWS UNBOUNDED PRECEDING) AS losses_so_far
    FROM team_matches
    WHERE season = (SELECT MAX(season) FROM matches)
),
runs AS (
    SELECT team,
           SUM(CASE WHEN outcome != 'L' THEN 1 ELSE 0 END)       AS games_unbeaten,
           MIN(CASE WHEN outcome != 'L' THEN match_date END)     AS run_start,
           MAX(CASE WHEN outcome != 'L' THEN match_date END)     AS run_end
    FROM numbered
    GROUP BY team, losses_so_far
),
ranked AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY team ORDER BY games_unbeaten DESC, run_end DESC) AS rn
    FROM runs
)
SELECT team, games_unbeaten, run_start, run_end
FROM ranked
WHERE rn = 1 AND games_unbeaten > 0
ORDER BY games_unbeaten DESC, team
LIMIT 10;


-- name: current_form
-- ROW_NUMBER counts each team's games from newest (1) to oldest, so
-- rn <= 5 is their last 5 games.
WITH recent AS (
    SELECT team, outcome,
           ROW_NUMBER() OVER (PARTITION BY team ORDER BY match_date DESC) AS rn
    FROM team_matches
    WHERE season = (SELECT MAX(season) FROM matches)
)
SELECT team,
       SUM(outcome = 'W') AS won,
       SUM(outcome = 'D') AS drawn,
       SUM(outcome = 'L') AS lost,
       SUM(CASE outcome WHEN 'W' THEN 3 WHEN 'D' THEN 1 ELSE 0 END) AS form_points
FROM recent
WHERE rn <= 5
GROUP BY team
ORDER BY form_points DESC, won DESC, team;


-- name: current_table
SELECT s.position AS pos, t.team_name AS team, s.played AS p, s.won AS w, s.drawn AS d,
       s.lost AS l, s.goals_for AS gf, s.goals_against AS ga, s.goal_difference AS gd,
       s.points AS pts, s.form_last5 AS form
FROM standings s
JOIN teams t ON t.team_id = s.team_id
WHERE s.season = (SELECT MAX(season) FROM standings)
ORDER BY s.position;


-- name: top_scorers
-- Latest matchday only. RANK() gives tied players the same position
-- (two players on 6 goals are both 3rd), like a real Golden Boot table.
SELECT RANK() OVER (ORDER BY ss.goals DESC) AS rank,
       p.player_name AS player,
       t.team_name   AS team,
       ss.goals,
       ss.assists,
       ss.played_matches AS played,
       ROUND(1.0 * ss.goals / ss.played_matches, 2) AS goals_per_game
FROM scorer_snapshots ss
JOIN players p ON p.player_id = ss.player_id
JOIN teams t   ON t.team_id   = ss.team_id
WHERE ss.season = (SELECT MAX(season) FROM scorer_snapshots)
  AND ss.matchday = (SELECT MAX(matchday) FROM scorer_snapshots
                     WHERE season = (SELECT MAX(season) FROM scorer_snapshots))
ORDER BY ss.goals DESC, goals_per_game DESC, player
LIMIT 10;


-- name: share_of_team_goals
-- How much does each team rely on its top scorer? Joins the API's player goals
-- to the team totals I calculated from the match results.
WITH latest AS (
    SELECT ss.*, ROW_NUMBER() OVER (PARTITION BY ss.team_id ORDER BY ss.goals DESC) AS rn
    FROM scorer_snapshots ss
    WHERE ss.season = (SELECT MAX(season) FROM scorer_snapshots)
      AND ss.matchday = (SELECT MAX(matchday) FROM scorer_snapshots
                         WHERE season = (SELECT MAX(season) FROM scorer_snapshots))
)
SELECT t.team_name AS team, p.player_name AS top_scorer, l.goals AS player_goals,
       s.goals_for AS team_goals,
       ROUND(100.0 * l.goals / s.goals_for, 1) AS pct_of_team_goals
FROM latest l
JOIN players p   ON p.player_id = l.player_id
JOIN teams t     ON t.team_id = l.team_id
JOIN standings s ON s.team_id = l.team_id AND s.season = (SELECT MAX(season) FROM standings)
WHERE l.rn = 1 AND s.goals_for > 0
ORDER BY pct_of_team_goals DESC
LIMIT 10;
