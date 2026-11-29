"""
Analysis: run the SQL queries, make the charts, and write the summary.

pipeline.py calls run_analysis() automatically after the checks pass,
but you can also run it on its own:
    python src/analysis.py
"""

import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # save charts to files without opening windows
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "premier_league.db"
QUERIES_PATH = ROOT / "sql" / "queries.sql"
OUTPUT_DIR = ROOT / "outputs"

MY_TEAM = "Arsenal"   # <- change this to your team (spelled like football-data.co.uk)

# Chart colours: a fixed order, and my team always gets the orange one.
COLORS = ["#257de0", "#00a888", "#6a4ce2", "#ec4647"]
MY_TEAM_COLOR = "#f47230"
GREY = "#666666"


def load_queries() -> dict:
    """Split queries.sql into {name: sql} using the '-- name:' lines."""
    queries, name, lines = {}, None, []
    for line in QUERIES_PATH.read_text().splitlines():
        if line.startswith("-- name:"):
            if name:
                queries[name] = "\n".join(lines)
            name, lines = line.split(":", 1)[1].strip(), []
        elif name:
            lines.append(line)
    if name:
        queries[name] = "\n".join(lines)
    return queries


def style(ax, title, subtitle):
    ax.set_title(title, loc="left", fontsize=13, fontweight="bold", pad=20)
    ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=9, color=GREY)
    for side in ["top", "right"]:
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=GREY)
    ax.set_axisbelow(True)


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

def chart_points_over_time(conn, table: pd.DataFrame):
    """Points after each game for the top 4, plus my team if they're not in it."""
    games = pd.read_sql_query(
        """SELECT team, match_date,
                  CASE outcome WHEN 'W' THEN 3 WHEN 'D' THEN 1 ELSE 0 END AS pts
           FROM team_matches WHERE season = (SELECT MAX(season) FROM matches)
           ORDER BY team, match_date""", conn)
    games["games_played"] = games.groupby("team").cumcount() + 1
    games["total_points"] = games.groupby("team")["pts"].cumsum()

    teams = list(table["team"].head(4))
    if MY_TEAM in set(table["team"]) and MY_TEAM not in teams:
        teams.append(MY_TEAM)

    fig, ax = plt.subplots(figsize=(10, 5.5))
    color_i = 0
    for team in teams:
        data = games[games["team"] == team]
        if team == MY_TEAM:
            color, width = MY_TEAM_COLOR, 2.6
        else:
            color, width = COLORS[color_i % len(COLORS)], 1.8
            color_i += 1
        ax.plot(data["games_played"], data["total_points"], color=color, linewidth=width,
                marker="o", markersize=3.5, label=team + (" (my team)" if team == MY_TEAM else ""))
    style(ax, "Points over the season", "Top 4 teams right now, plus my team")
    ax.set_xlabel("Games played", color=GREY)
    ax.set_ylabel("Points", color=GREY)
    ax.grid(axis="y", color="#e6e6e6")
    ax.legend(frameon=False, loc="upper left")
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / "points_over_time.png", dpi=150)
    plt.close(fig)


def chart_home_vs_away_goals(conn):
    df = pd.read_sql_query(
        """SELECT team, SUM(CASE WHEN venue = 'Home' THEN goals_for ELSE 0 END) AS home_goals,
                        SUM(CASE WHEN venue = 'Away' THEN goals_for ELSE 0 END) AS away_goals
           FROM team_matches WHERE season = (SELECT MAX(season) FROM matches)
           GROUP BY team""", conn)
    df["total"] = df["home_goals"] + df["away_goals"]
    df = df.sort_values(["total", "team"], ascending=[True, False]).reset_index(drop=True)

    fig, ax = plt.subplots(figsize=(10, 7.5))
    y = range(len(df))
    ax.barh([i + 0.2 for i in y], df["home_goals"], height=0.38, color=COLORS[0], label="Home")
    ax.barh([i - 0.2 for i in y], df["away_goals"], height=0.38, color=COLORS[1], label="Away")
    ax.set_yticks(list(y))
    ax.set_yticklabels(df["team"])
    for label in ax.get_yticklabels():
        if label.get_text() == MY_TEAM:
            label.set_fontweight("bold")
    style(ax, "Goals scored at home vs away", "Sorted by total goals")
    ax.grid(axis="x", color="#e6e6e6")
    ax.spines["left"].set_visible(False)
    ax.legend(frameon=False, loc="lower right")
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / "home_vs_away_goals.png", dpi=150)
    plt.close(fig)


def chart_form(form: pd.DataFrame):
    df = form.sort_values(["form_points", "team"], ascending=[True, False])
    colors = [MY_TEAM_COLOR if t == MY_TEAM else COLORS[0] for t in df["team"]]
    fig, ax = plt.subplots(figsize=(10, 7))
    ax.barh(df["team"], df["form_points"], color=colors, height=0.65)
    for i, v in enumerate(df["form_points"]):
        ax.text(v + 0.15, i, str(v), va="center", fontsize=9, color="#333333")
    ax.set_xlim(0, 15.5)   # 5 wins = 15 points is the max
    style(ax, "Current form: points from the last 5 games",
          "Maximum is 15 (five wins). My team in orange.")
    ax.grid(axis="x", color="#e6e6e6")
    ax.spines["left"].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / "form_last5.png", dpi=150)
    plt.close(fig)


def chart_top_scorers(top: pd.DataFrame):
    df = top.iloc[::-1]   # reverse so the leader is at the top of the chart
    labels = [f"{r.player} ({r.team})" for r in df.itertuples()]
    colors = [MY_TEAM_COLOR if t == MY_TEAM else COLORS[0] for t in df["team"]]
    fig, ax = plt.subplots(figsize=(10, 5.5))
    ax.barh(labels, df["goals"], color=colors, height=0.65)
    for i, v in enumerate(df["goals"]):
        ax.text(v + 0.1, i, str(v), va="center", fontsize=9, color="#333333")
    style(ax, "Golden Boot: top scorers", "Premier League goals this season. My team's players in orange.")
    ax.grid(axis="x", color="#e6e6e6")
    ax.spines["left"].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / "top_scorers.png", dpi=150)
    plt.close(fig)


def chart_golden_boot_race(conn, top: pd.DataFrame):
    """Goals by matchday for the current top 5. Needs at least 2 snapshots,
    so this chart only appears once the pipeline has run for 2 matchdays."""
    history = pd.read_sql_query(
        """SELECT ss.matchday, p.player_name AS player, ss.goals
           FROM scorer_snapshots ss JOIN players p USING (player_id)
           WHERE ss.season = (SELECT MAX(season) FROM scorer_snapshots)
           ORDER BY ss.matchday""", conn)
    if history["matchday"].nunique() < 2:
        return False
    fig, ax = plt.subplots(figsize=(10, 5.5))
    other_colors = iter(COLORS + ["#8a8a8a"])   # orange stays reserved for my team
    for r in top.head(5).itertuples():
        data = history[history["player"] == r.player]
        color = MY_TEAM_COLOR if r.team == MY_TEAM else next(other_colors)
        ax.plot(data["matchday"], data["goals"], color=color,
                linewidth=2, marker="o", markersize=4, label=f"{r.player} ({r.team})")
    style(ax, "The Golden Boot race", "Goals after each matchday (tracked since I started running the pipeline)")
    ax.set_xlabel("Matchday", color=GREY)
    ax.set_ylabel("Goals", color=GREY)
    ax.xaxis.get_major_locator().set_params(integer=True)
    ax.yaxis.get_major_locator().set_params(integer=True)   # goals are whole numbers
    ax.set_ylim(0, history["goals"].max() + 1)
    ax.grid(axis="y", color="#e6e6e6")
    # legend outside the plot so it never covers a line
    ax.legend(frameon=False, loc="upper left", bbox_to_anchor=(1.01, 1))
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / "golden_boot_race.png", dpi=150)
    plt.close(fig)
    return True


# ---------------------------------------------------------------------------
# Markdown summary
# ---------------------------------------------------------------------------

def to_markdown(df: pd.DataFrame) -> str:
    """Tiny markdown table writer (so I don't need an extra library)."""
    header = "| " + " | ".join(str(c).upper() for c in df.columns) + " |"
    divider = "|" + "|".join("---" for _ in df.columns) + "|"
    # blank cell instead of "None" when the API didn't give a number
    rows = ["| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |"
            for row in df.itertuples(index=False)]
    return "\n".join([header, divider] + rows)


def write_summary(conn, results: dict):
    table = results["current_table"]
    latest = conn.execute("SELECT MAX(match_date), COUNT(*) FROM matches "
                          "WHERE season = (SELECT MAX(season) FROM matches)").fetchone()
    season = conn.execute("SELECT MAX(season) FROM matches").fetchone()[0]

    top_scorers = results["highest_scoring_teams"].iloc[0]
    home = results["best_home_record"].iloc[0]
    win = results["biggest_wins"].iloc[0]
    run = results["longest_unbeaten_run"].iloc[0]
    form = results["current_form"].iloc[0]
    best_defence = table.sort_values(["ga", "pos"]).iloc[0]

    lines = [
        f"# Premier League {season}: latest summary",
        "",
        f"Data up to **{latest[0]}** ({latest[1]} matches played). "
        "Generated automatically by the pipeline. The table is calculated from the match results.",
        "",
        "## League table",
        "",
        to_markdown(table),
        "",
        "## Highlights",
        "",
        f"* **Leaders:** {table.iloc[0]['team']} with {table.iloc[0]['pts']} points",
        f"* **Highest scoring team:** {top_scorers['team']} ({top_scorers['goals']} goals, "
        f"{top_scorers['goals_per_game']} per game)",
        f"* **Best defence:** {best_defence['team']} ({best_defence['ga']} conceded)",
        f"* **Best home record:** {home['team']} ({home['points_per_game']} points per game at home)",
        f"* **Biggest win:** {win['home_team']} {win['score']} {win['away_team']} ({win['match_date']})",
        f"* **Longest unbeaten run:** {run['team']}, {run['games_unbeaten']} games "
        f"({run['run_start']} to {run['run_end']})",
        f"* **Best current form:** {form['team']} ({form['form_points']} points from the last 5)",
    ]
    top = results.get("top_scorers", pd.DataFrame())
    if not top.empty:
        leader = top.iloc[0]
        lines.insert(lines.index("## Highlights") + 3,
                     f"* **Top scorer:** {leader['player']} ({leader['team']}), {leader['goals']} goals")
        lines += ["", "## Top scorers", "", to_markdown(top), "",
                  "Player goals come from the football-data.org API."]

    mine = table[table["team"] == MY_TEAM]
    if not mine.empty:
        m = mine.iloc[0]
        lines += ["", f"## My team: {MY_TEAM}", "",
                  f"{_ordinal(m['pos'])} place, {m['pts']} points from {m['p']} games "
                  f"(W{m['w']} D{m['d']} L{m['l']}), goal difference {m['gd']:+d}, "
                  f"last 5: {m['form']}"]
        my_scorers = top[top["team"] == MY_TEAM] if not top.empty else top
        if not my_scorers.empty:
            lines.append(f"\nTop scorer: {my_scorers.iloc[0]['player']} ({my_scorers.iloc[0]['goals']} goals)")
    lines += ["", "## Charts", "",
              "![Points over time](points_over_time.png)", ""]
    if not top.empty:
        lines += ["![Top scorers](top_scorers.png)", ""]
        if (OUTPUT_DIR / "golden_boot_race.png").exists():
            lines += ["![Golden Boot race](golden_boot_race.png)", ""]
    lines += [
              "![Form](form_last5.png)", "",
              "![Home vs away goals](home_vs_away_goals.png)", ""]
    (OUTPUT_DIR / "latest_summary.md").write_text("\n".join(lines))


def _ordinal(n: int) -> str:
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


# ---------------------------------------------------------------------------

def run_analysis():
    if not DB_PATH.exists():
        print("No database yet. Run `python src/pipeline.py` first.")
        return
    OUTPUT_DIR.mkdir(exist_ok=True)
    pd.set_option("display.width", 120)

    conn = sqlite3.connect(DB_PATH)
    try:
        results = {}
        for name, sql in load_queries().items():
            results[name] = pd.read_sql_query(sql, conn)
            if name != "current_table":       # the table gets printed below
                print(f"\n{name.replace('_', ' ').title()}\n" + "-" * 30)
                print(results[name].to_string(index=False))

        print("\nCurrent table\n" + "-" * 30)
        print(results["current_table"].to_string(index=False))

        chart_points_over_time(conn, results["current_table"])
        chart_home_vs_away_goals(conn)
        chart_form(results["current_form"])
        if not results["top_scorers"].empty:      # empty if there's no API key yet
            chart_top_scorers(results["top_scorers"])
            chart_golden_boot_race(conn, results["top_scorers"])
        write_summary(conn, results)
        print("\nSaved charts and outputs/latest_summary.md")
    finally:
        conn.close()


if __name__ == "__main__":
    run_analysis()
