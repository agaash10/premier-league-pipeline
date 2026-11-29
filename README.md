# Premier League Data Pipeline and Stats Tracker

A Python project that downloads this season's Premier League results and top scorers every day, cleans them, calculates the league table itself, stores everything in a SQLite database, checks the data quality, and publishes charts and a summary. It updates itself using GitHub Actions.

**Latest results:** see [outputs/latest_summary.md](outputs/latest_summary.md). It's updated automatically.

![Points over the season](outputs/points_over_time.png)

## Why I built it

I've played soccer for over 10 years, competitively and recreationally. I've won 2 MVPs and I've coached, so I follow the game closely. I wanted to learn data engineering with data I actually care about, and a league season is a good test: new results arrive every week, so the pipeline has to handle updates without breaking or double counting.

[Add your own line here, e.g. why you follow your team.]

## Data sources

### Match results

Match results come from [football-data.co.uk](https://www.football-data.co.uk/englandm.php), which offers free CSV files. Before writing any code, I checked:

* the 2026/27 Premier League file: `https://football-data.co.uk/mmz4281/2627/E0.csv`;
* the columns I use: `Date`, `Time`, `HomeTeam`, `AwayTeam`, `FTHG` (home goals), `FTAG` (away goals), `FTR` (result), `HS` and `AS` (shots). The meanings are listed in the site's [notes.txt](https://www.football-data.co.uk/notes.txt);
* that dates are `dd/mm/yyyy` in this season's file, even though the notes say `dd/mm/yy`, so my code accepts both.

This file is team level only, with no players.

### Top scorers

Player goals come from the [football-data.org API](https://www.football-data.org/), using its `/v4/competitions/PL/scorers` endpoint. It needs a free account and API key, and I tested that the free plan returns scorers before building this part. The response gives each player's goals, assists, games played and team. The API uses slightly different team names (like `Nottingham` and `Brighton Hove`), so I map them to the match data's names. The "unknown team" check catches any new ones.

**The API key is never in the code.** On my laptop it's in a `.env` file that `.gitignore` keeps off GitHub. GitHub Actions gets it from an encrypted **GitHub Secret**. If there's no key, the pipeline still runs and just skips the scorers.

## What it does

```
football-data.co.uk ──> data/raw/ (dated copy, only saved when it changed)
        │ (fallback: last saved copy)
        v
   transform (pandas) ──> data/clean/  matches, league table, form, home/away, team stats
        v
   load (SQLite, incremental) ──> data/premier_league.db  teams, matches, standings
        v
   validate ──> PASS/FAIL report (logs/)
        v
   analysis (SQL) ──> outputs/  3 charts + latest_summary.md
```

1. **Extract:** downloads the season CSV and the top scorers JSON with `requests`. A dated copy of each is saved only when it has changed. If a download fails, it uses the last saved copy.
2. **Transform:** cleans dates, team names, number types, duplicates, and games without a score yet. Then it builds:
   * a match results table;
   * **the league table, calculated from the results** (points, then goal difference, then goals scored);
   * form (points from the last 5 games);
   * home vs away performance;
   * goals per game and clean sheets.
3. **Load:** puts everything into SQLite with primary and foreign keys. Scorers are saved as one snapshot per player per matchday, so I can chart the Golden Boot race over the season. The load is **incremental** (it only adds matches that aren't stored yet) and **idempotent** (running it again changes nothing).
4. **Validate:** 10 checks, covering:
   * no duplicate matches;
   * no missing scores;
   * the match count matches the source;
   * no unknown team names;
   * a plausible number of games per team;
   * points = 3 × wins + draws;
   * total goals scored = total goals conceded;
   * the stored scorers match the API;
   * a player's goal total never goes down from one matchday to the next;
   * a team's scorers can't have more goals than the team scored. This is only checked when both sources have seen the same games, since they update at different times.
5. **Analyze:** SQL queries for:
   * top scorers (with `RANK()` so tied players share a position);
   * each team's reliance on its top scorer;
   * the highest scoring teams, best home record and biggest wins;
   * the longest unbeaten run and current form.

   It also makes 5 charts and a markdown summary.

**Does my table match the real one?** [After your first run, compare with the official Premier League table and write what you found.]

## How to run it

```bash
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env              # then open .env and paste your football-data.org key
python src/pipeline.py            # one command: extract, transform, load, validate, charts, summary
pytest                            # run the tests
```

Settings live at the top of the files:

* **`src/pipeline.py`:** `SEASON` and `KNOWN_TEAMS`. Update both every summer, when teams are promoted and relegated.
* **`src/analysis.py`:** `MY_TEAM`, the team highlighted in the charts and summary.

## How the automation works

`.github/workflows/update_data.yml` runs on GitHub's servers every day at 09:17 UTC. It:

1. installs Python and the libraries, and gets the API key from the `FOOTBALL_DATA_API_KEY` secret;
2. runs the tests;
3. runs the pipeline;
4. commits the updated database, CSVs, charts and summary back to this repo, **only if something changed**.

On days with no new matches, the outputs are identical, so nothing is committed and the run still passes. A run only fails (red X) if a test or a data quality check fails. That's on purpose, so I'd notice. You can also run it by hand from the **Actions** tab with **Run workflow**.

### Running it on a schedule on your own computer instead

* **Mac or Linux (cron):** run `crontab -e` and add this line (use your own path). It runs every day at 8am:
  ```
  0 8 * * * cd /path/to/premier-league-pipeline && venv/bin/python src/pipeline.py
  ```
* **Windows (Task Scheduler):**
  1. Create a Basic Task with a Daily trigger.
  2. For the action, choose "Start a program".
  3. Set Program to the full path of `venv\Scripts\python.exe`.
  4. Set Arguments to `src\pipeline.py`.
  5. Set "Start in" to the project folder.

The computer has to be on at that time, which is why I use GitHub Actions instead.

## Project structure

```
.github/workflows/update_data.yml   daily automation
data/raw/                           dated copies of the source CSV
data/clean/                         cleaned and derived tables as CSV
data/premier_league.db              SQLite database
sql/schema.sql                      tables, keys and the team_matches view
sql/queries.sql                     analysis queries
.env.example                        template for the API key file (the real .env is not committed)
src/pipeline.py                     extract(), transform(), load(), validate(), run_pipeline()
src/analysis.py                     runs the queries, makes charts and the summary
tests/test_transform.py             pytest tests (including a tiny made up league)
outputs/                            charts and latest_summary.md
```

## Tools used

Python, requests (CSV download and a REST API with a key), JSON, pandas, SQLite (`sqlite3`), SQL (joins, CTEs, window functions, a view), matplotlib, pytest, Python `logging`, Git, GitHub Actions, and GitHub Secrets.

## What I learned

* What incremental and idempotent loads mean, and how a unique key plus `ON CONFLICT DO NOTHING` gives you both.
* Why a match is identified by season + home team + away team rather than by date: postponed games get moved.
* Turning each match into two rows (one per team) makes the league table a simple group by.
* That outputs need to be identical when nothing changes, otherwise the automation commits every day for no reason.
* How to keep an API key secret: environment variables, a git ignored `.env` file, and GitHub Secrets.
* Joining two data sources that name teams differently.
* How GitHub Actions schedules work (cron syntax in UTC) and how to commit back to a repo from a workflow.
* [Add what went wrong for you and how you fixed it, e.g. the team name typo test.]

## Limitations and future ideas

* Score corrections: once a match is stored, it isn't updated if the source later corrects the score.
* Only one season and one league. I could loop over past seasons, or add the Championship (`E1.csv`).
* Head to head tiebreakers aren't implemented (points, goal difference and goals scored are).
* The Golden Boot race chart only starts from when I first ran the pipeline. The API gives current totals, not history.
* Assists are often blank in the API's free data.
* I could add a simple web page (for example with GitHub Pages) to show the summary.
