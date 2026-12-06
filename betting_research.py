"""
Prop Research Bot: NFL + NBA  (live odds + live injuries)
Run:  pip install streamlit pandas requests nba_api nflreadpy anthropic pyarrow
      export ODDS_API_KEY=your_key        # https://the-odds-api.com
      export ANTHROPIC_API_KEY=your_key   # optional, for the AI breakdown
      streamlit run betting_research.py
Research tool only. Odds are pulled live from The Odds API, injuries from ESPN's public feed.
"""
import os
import re
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Prop Research Bot", layout="wide")
NBA_SEASON = "2026-27"
NFL_SEASON = 2026
SPORT_KEY = {"NBA": "basketball_nba", "NFL": "americanfootball_nfl"}
ESPN_PATH = {"NBA": "basketball/nba", "NFL": "football/nfl"}

# Odds API market -> our stat column (None = shown in the all-props table, not modeled)
MARKETS = {
    "NBA": {
        "player_points": "PTS", "player_rebounds": "REB", "player_assists": "AST",
        "player_threes": "FG3M", "player_points_rebounds_assists": "PRA",
        "player_points_rebounds": None, "player_points_assists": None, "player_rebounds_assists": None,
        "player_steals": None, "player_blocks": None, "player_double_double": None,
    },
    "NFL": {
        "player_pass_yds": "passing_yards", "player_pass_tds": "passing_tds",
        "player_rush_yds": "rushing_yards", "player_receptions": "receptions",
        "player_reception_yds": "receiving_yards", "player_rush_reception_yds": "rush_rec_yards",
        "player_pass_completions": None, "player_pass_attempts": None, "player_rush_attempts": None,
        "player_anytime_td": None, "player_1st_td": None,
    },
}
NBA_PROPS = {"PTS": "OPP_PTS", "REB": "OPP_REB", "AST": "OPP_AST", "FG3M": "OPP_FG3M", "PRA": "OPP_PRA"}
NFL_PROPS = {
    "QB": ["passing_yards", "passing_tds", "rushing_yards"],
    "RB": ["rushing_yards", "receptions", "receiving_yards", "rush_rec_yards"],
    "WR": ["receiving_yards", "receptions", "targets"],
    "TE": ["receiving_yards", "receptions", "targets"],
}
NFL_NAMES = {
    "ARI": "Arizona Cardinals", "ATL": "Atlanta Falcons", "BAL": "Baltimore Ravens", "BUF": "Buffalo Bills",
    "CAR": "Carolina Panthers", "CHI": "Chicago Bears", "CIN": "Cincinnati Bengals", "CLE": "Cleveland Browns",
    "DAL": "Dallas Cowboys", "DEN": "Denver Broncos", "DET": "Detroit Lions", "GB": "Green Bay Packers",
    "HOU": "Houston Texans", "IND": "Indianapolis Colts", "JAX": "Jacksonville Jaguars", "KC": "Kansas City Chiefs",
    "LA": "Los Angeles Rams", "LAR": "Los Angeles Rams", "LAC": "Los Angeles Chargers", "LV": "Las Vegas Raiders",
    "MIA": "Miami Dolphins", "MIN": "Minnesota Vikings", "NE": "New England Patriots", "NO": "New Orleans Saints",
    "NYG": "New York Giants", "NYJ": "New York Jets", "PHI": "Philadelphia Eagles", "PIT": "Pittsburgh Steelers",
    "SEA": "Seattle Seahawks", "SF": "San Francisco 49ers", "TB": "Tampa Bay Buccaneers",
    "TEN": "Tennessee Titans", "WAS": "Washington Commanders",
}

def get_secret(name):
    """Read a key from Streamlit Secrets if present, otherwise from environment variables."""
    try:
        return st.secrets[name]
    except Exception:
        return os.getenv(name, "")


ODDS_KEY = st.sidebar.text_input("The Odds API key", value=get_secret("ODDS_API_KEY"), type="password")
st.sidebar.caption("Odds refresh every 60s. Each lookup uses several API credits (one per market).")
if st.sidebar.button("Refresh odds & injuries now"):
    st.cache_data.clear()


# ---------------------------------------------------------------- odds math
def half_round(x):
    return round(x * 2) / 2


def am_to_dec(p):
    return 1 + p / 100 if p > 0 else 1 + 100 / abs(p)


def am_to_prob(p):
    return 100 / (p + 100) if p > 0 else abs(p) / (abs(p) + 100)


def dec_to_am(d):
    return round((d - 1) * 100) if d >= 2 else round(-100 / (d - 1))


def fmt_price(p):
    return f"{int(p):+d}"


# ---------------------------------------------------------------- live odds
@st.cache_data(ttl=60, show_spinner=False)
def odds_get(path, params, key):
    r = requests.get(f"https://api.the-odds-api.com/v4{path}", params={**params, "apiKey": key}, timeout=25)
    r.raise_for_status()
    return r.json(), r.headers.get("x-requests-remaining")


def team_key(name):
    """Match teams by nickname so 'LA Clippers' == 'Los Angeles Clippers'."""
    return name.lower().split()[-1]


def find_event(sport, team_a, team_b, key):
    events, _ = odds_get(f"/sports/{SPORT_KEY[sport]}/events", {}, key)
    want = {team_key(team_a), team_key(team_b)}
    cands = [e for e in events if {team_key(e["home_team"]), team_key(e["away_team"])} == want]
    return sorted(cands, key=lambda e: e["commence_time"])[0] if cands else None


def game_lines(sport, event, key):
    data, _ = odds_get(f"/sports/{SPORT_KEY[sport]}/odds",
                       {"regions": "us", "markets": "h2h,spreads,totals", "oddsFormat": "american"}, key)
    g = next((x for x in data if x["id"] == event["id"]), None)
    if not g:
        return pd.DataFrame()
    home, away = g["home_team"], g["away_team"]
    rows = []
    for b in g["bookmakers"]:
        row = {"Book": b["title"]}
        for m in b["markets"]:
            for o in m["outcomes"]:
                if m["key"] == "h2h":
                    row[f"ML {'Home' if o['name'] == home else 'Away'}"] = fmt_price(o["price"])
                elif m["key"] == "spreads" and o["name"] == home:
                    row["Spread (home)"] = f"{o['point']:+g} ({fmt_price(o['price'])})"
                elif m["key"] == "totals" and o["name"] == "Over":
                    row["Total"] = f"{o['point']:g} (o{fmt_price(o['price'])})"
        rows.append(row)
    return pd.DataFrame(rows)


def norm(s):
    s = re.sub(r"[^a-z ]", "", s.lower().replace(".", "")).strip()
    return re.sub(r"\s(jr|sr|ii|iii|iv)$", "", s)


def fetch_props(sport, event_id, player, key):
    mk = list(MARKETS[sport])
    try:
        data, rem = odds_get(f"/sports/{SPORT_KEY[sport]}/events/{event_id}/odds",
                             {"regions": "us", "markets": ",".join(mk), "oddsFormat": "american"}, key)
    except requests.HTTPError:  # some market not offered: fall back to the core five
        data, rem = odds_get(f"/sports/{SPORT_KEY[sport]}/events/{event_id}/odds",
                             {"regions": "us", "markets": ",".join(mk[:5]), "oddsFormat": "american"}, key)
    target = norm(player)
    rows = []
    for b in data.get("bookmakers", []):
        for m in b.get("markets", []):
            for o in m.get("outcomes", []):
                d = norm(o.get("description", ""))
                if d and (d == target or d in target or target in d):
                    rows.append({"market": m["key"], "side": o["name"], "line": o.get("point"),
                                 "book": b["title"], "price": o["price"]})
    return pd.DataFrame(rows), rem


def main_line(pdf, market):
    sub = pdf[(pdf["market"] == market) & (pdf["side"] == "Over")]
    return None if sub.empty else sub["line"].value_counts().idxmax()


def best_price(pdf, market, side, line):
    sub = pdf[(pdf["market"] == market) & (pdf["side"] == side)]
    if line is not None:
        sub = sub[sub["line"] == line]
    return None if sub.empty else sub.loc[sub["price"].idxmax()]


def all_props_table(pdf):
    rows = []
    for (mkt, line), g in pdf.assign(_l=pdf["line"].fillna(0)).groupby(["market", "_l"]):
        row = {"Market": mkt.replace("player_", ""), "Line": line if line else ""}
        for side, gs in g.groupby("side"):
            b = gs.loc[gs["price"].idxmax()]
            row[side] = f"{fmt_price(b['price'])} ({b['book']})"
        rows.append(row)
    return pd.DataFrame(rows).fillna("")


# ---------------------------------------------------------------- live injuries
@st.cache_data(ttl=300, show_spinner=False)
def fetch_injuries(sport):
    r = requests.get(f"https://site.api.espn.com/apis/site/v2/sports/{ESPN_PATH[sport]}/injuries", timeout=20)
    r.raise_for_status()
    out = {}
    for t in r.json().get("injuries", []):
        out[team_key(t["displayName"])] = [{
            "Player": i.get("athlete", {}).get("displayName", "?"),
            "Status": i.get("status", ""),
            "Detail": i.get("shortComment") or i.get("longComment") or "",
        } for i in t.get("injuries", [])]
    return out


def injury_panel(sport, player, my_full, opp_full):
    own = None
    try:
        inj = fetch_injuries(sport)
    except Exception as e:
        st.warning(f"Couldn't load injury report: {e}")
        return None
    for i in inj.get(team_key(my_full), []):
        if norm(i["Player"]) == norm(player):
            own = i
    if own:
        msg = f"{player}: **{own['Status']}**. {own['Detail']}"
        (st.error if own["Status"].lower() in ("out", "doubtful") else st.warning)(msg)
    else:
        st.success(f"{player} is not on the current injury report.")
    c1, c2 = st.columns(2)
    for col, name in ((c1, my_full), (c2, opp_full)):
        with col:
            st.markdown(f"**{name}: injuries**")
            lst = inj.get(team_key(name), [])
            if lst:
                st.dataframe(pd.DataFrame(lst), hide_index=True)
            else:
                st.caption("No players listed.")
    return own


# ---------------------------------------------------------------- scoring
def score_legs(log, props, opp_rank, n_teams, lines):
    rows = []
    for stat in props:
        if stat not in log:
            continue
        line = lines.get(stat, half_round(log[stat].median()))
        hit_over = (log[stat] > line).mean()
        rank = opp_rank.get(stat)
        tilt = 0 if rank is None else 1 - 2 * (rank - 1) / max(n_teams - 1, 1)
        over_s, under_s = hit_over + 0.10 * tilt, (1 - hit_over) - 0.10 * tilt
        side, sc, hr = ("Over", over_s, hit_over) if over_s >= under_s else ("Under", under_s, 1 - hit_over)
        rows.append({"Stat": stat, "Line": line, "Side": side, "Last10 Avg": round(log[stat].mean(), 1),
                     "L10 Hit": hr, "Opp Rank Allowed": rank if rank else "n/a", "Score": round(sc, 2)})
    return pd.DataFrame(rows).sort_values("Score", ascending=False).reset_index(drop=True)


def attach_odds(legs, pdf, sport):
    """Add best live price / book / implied prob / edge to each leg using the book's real market."""
    stat_to_mkt = {v: k for k, v in MARKETS[sport].items() if v}
    price, book, imp, edge = [], [], [], []
    for r in legs.itertuples():
        b = best_price(pdf, stat_to_mkt.get(r.Stat), r.Side, r.Line) if pdf is not None and len(pdf) else None
        if b is None:
            price.append(None); book.append(""); imp.append(None); edge.append(None)
        else:
            p = am_to_prob(b["price"])
            price.append(int(b["price"])); book.append(b["book"]); imp.append(p); edge.append(r[5] - p)
    legs = legs.copy()
    legs["Best Odds"] = [fmt_price(p) if p is not None else "n/a" for p in price]
    legs["Book"] = book
    legs["Implied %"] = [f"{i:.0%}" if i is not None else "" for i in imp]
    legs["Edge vs L10"] = [f"{e:+.0%}" if e is not None else "" for e in edge]
    legs["L10 Hit"] = [f"{int(round(h * 10))}/10" for h in legs["L10 Hit"]]
    legs["_price"] = price
    return legs


COMPOSITE = {"PRA": {"PTS", "REB", "AST"}, "rush_rec_yards": {"rushing_yards", "receiving_yards"}}


def overlaps(a, b):
    return any((a == c and b in parts) or (b == c and a in parts) for c, parts in COMPOSITE.items())


def pick_legs(pool, n=3):
    chosen = []
    for idx, r in pool[pool["Score"] >= 0.60].iterrows():
        if not any(overlaps(r["Stat"], pool.loc[j, "Stat"]) for j in chosen):
            chosen.append(idx)
        if len(chosen) == n:
            break
    return pool.loc[chosen]


def best_leg_and_parlay(legs, own_status):
    if own_status and own_status["Status"].lower() in ("out", "doubtful"):
        st.error("Player is listed Out/Doubtful, so no parlay is suggested.")
        return
    priced = legs[legs["_price"].notna()]
    pool = priced if len(priced) else legs
    best = pool.iloc[0]
    st.markdown("### Best known leg")
    if best["_price"] is not None and best["_price"] == best["_price"]:
        st.success(f"**{best['Stat']} {best['Side']} {best['Line']}** at **{best['Best Odds']}** ({best['Book']}). "
                   f"Hit {best['L10 Hit']} last 10, book implies {best['Implied %']} (edge {best['Edge vs L10']}).")
    else:
        st.success(f"**{best['Stat']} {best['Side']} {best['Line']}**: hit {best['L10 Hit']} last 10. "
                   "No live price found for this player. Add an Odds API key or check the book.")
    good = pick_legs(pool)
    st.markdown("### Suggested parlay")
    if len(good) < 2:
        st.info("No strong multi-leg parlay tonight. The best single leg above may be the better play.")
        return
    st.write("  +  ".join(f"{r.Stat} {r.Side} {r.Line}" for r in good.itertuples()))
    if good["_price"].notna().all():
        dec = 1.0
        for p in good["_price"]:
            dec *= am_to_dec(p)
        st.metric("Combined odds if priced as independent legs", fmt_price(dec_to_am(dec)))
        st.caption("Same-game parlays are priced by the book with correlation, so the real parlay price will differ. "
                   "Check the book's own SGP quote.")


def ai_summary(payload):
    key = get_secret("ANTHROPIC_API_KEY")
    if not key:
        st.warning("Set ANTHROPIC_API_KEY to enable the AI breakdown.")
        return
    import anthropic
    msg = anthropic.Anthropic(api_key=key).messages.create(
        model="claude-sonnet-5-5", max_tokens=900,
        messages=[{"role": "user", "content":
                   "You are a sports prop research analyst. Using ONLY the data below, write a concise breakdown: "
                   "recent form, role/utilization, performance vs strong/weak defenses, tonight's matchup, injuries "
                   "that matter, live odds value, and the strongest and weakest legs. Be honest about small samples.\n\n" + payload}])
    st.markdown(msg.content[0].text)


def live_panel(sport, player, my_full, opp_full):
    """Game odds + injuries + all player props. Returns (props_df, own_injury)."""
    st.subheader("Injuries (live)")
    own = injury_panel(sport, player, my_full, opp_full)
    pdf = pd.DataFrame()
    st.subheader("Live odds")
    if not ODDS_KEY:
        st.info("Add your The Odds API key in the sidebar to see live game and player odds.")
        return pdf, own
    try:
        ev = find_event(sport, my_full, opp_full, ODDS_KEY)
        if not ev:
            st.info("No upcoming/live event with odds found for this matchup yet.")
            return pdf, own
        st.caption(f"{ev['away_team']} @ {ev['home_team']}, starts {ev['commence_time']} (UTC)")
        gl = game_lines(sport, ev, ODDS_KEY)
        if len(gl):
            st.markdown("**Game lines**")
            st.dataframe(gl, hide_index=True)
        pdf, rem = fetch_props(sport, ev["id"], player, ODDS_KEY)
        if pdf.empty:
            st.info("No player props posted for this player yet (books usually post them on game day).")
        else:
            with st.expander(f"All live props for {player} (every market the books offer)", expanded=False):
                st.dataframe(all_props_table(pdf), hide_index=True)
        if rem is not None:
            st.caption(f"Odds API credits remaining: {rem}")
    except Exception as e:
        st.error(f"Odds fetch failed: {e}")
    return pdf, own


def lines_from_book(pdf, props, sport, log):
    stat_to_mkt = {v: k for k, v in MARKETS[sport].items() if v}
    out = []
    for s in props:
        ml = main_line(pdf, stat_to_mkt[s]) if len(pdf) and s in stat_to_mkt else None
        out.append(float(ml) if ml is not None else half_round(log[s].median()))
    return out


# ---------------------------------------------------------------- NBA
@st.cache_data(ttl=3600, show_spinner=False)
def nba_defense():
    from nba_api.stats.endpoints import leaguedashteamstats as l
    opp = l.LeagueDashTeamStats(season=NBA_SEASON, measure_type_detailed_defense="Opponent",
                                per_mode_detailed="PerGame", timeout=30).get_data_frames()[0]
    adv = l.LeagueDashTeamStats(season=NBA_SEASON, measure_type_detailed_defense="Advanced",
                                per_mode_detailed="PerGame", timeout=30).get_data_frames()[0]
    opp["OPP_PRA"] = opp["OPP_PTS"] + opp["OPP_REB"] + opp["OPP_AST"]
    return opp[["TEAM_ID", "TEAM_NAME", "OPP_PTS", "OPP_REB", "OPP_AST", "OPP_FG3M", "OPP_PRA"]].merge(
        adv[["TEAM_ID", "DEF_RATING", "PACE"]], on="TEAM_ID")


def nba_tonight(abbr):
    from nba_api.live.nba.endpoints import scoreboard
    for g in scoreboard.ScoreBoard().get_dict()["scoreboard"]["games"]:
        h, a = g["homeTeam"]["teamTricode"], g["awayTeam"]["teamTricode"]
        if abbr == h:
            return a, "home"
        if abbr == a:
            return h, "away"
    return None, None


def run_nba(name):
    from nba_api.stats.static import players, teams
    from nba_api.stats.endpoints import playergamelog, teamgamelog
    found = players.find_players_by_full_name(name)
    if not found:
        st.error("Player not found.")
        return
    p = found[0]
    gl = playergamelog.PlayerGameLog(player_id=p["id"], season=NBA_SEASON, timeout=30).get_data_frames()[0]
    if gl.empty:
        st.error("No games this season for that player.")
        return
    gl["GAME_DATE"] = pd.to_datetime(gl["GAME_DATE"])
    gl = gl.sort_values("GAME_DATE", ascending=False).head(10).copy()
    gl["PRA"] = gl["PTS"] + gl["REB"] + gl["AST"]
    gl["OPP"] = gl["MATCHUP"].str.split().str[-1]
    my_abbr = gl["MATCHUP"].iloc[0].split()[0]
    my_team = teams.find_team_by_abbreviation(my_abbr)

    tg = teamgamelog.TeamGameLog(team_id=my_team["id"], season=NBA_SEASON, timeout=30).get_data_frames()[0]
    tg["TEAM_POSS"] = tg["FGA"] + 0.44 * tg["FTA"] + tg["TOV"]
    gl = gl.merge(tg[["Game_ID", "TEAM_POSS"]], on="Game_ID", how="left")
    gl["Poss Share %"] = ((gl["FGA"] + 0.44 * gl["FTA"] + gl["TOV"]) / gl["TEAM_POSS"] * 100).round(1)

    d = nba_defense()
    abbr_to_id = {t["abbreviation"]: t["id"] for t in teams.get_teams()}
    gl = gl.merge(d, left_on=gl["OPP"].map(abbr_to_id).rename("TEAM_ID_OPP"), right_on="TEAM_ID",
                  how="left", suffixes=("", "_d"))
    for c in ["OPP_PTS", "OPP_REB", "OPP_AST", "OPP_FG3M", "OPP_PRA"]:
        d[c + "_rank"] = d[c].rank(ascending=False, method="min")
    d["DEF_RANK"] = d["DEF_RATING"].rank(ascending=True, method="min")

    st.subheader(f"{p['full_name']} ({my_abbr}): last {len(gl)} games")
    show = gl[["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA", "Poss Share %",
               "DEF_RATING", "OPP_PTS", "PACE"]].copy()
    show["GAME_DATE"] = show["GAME_DATE"].dt.strftime("%b %d")
    show = show.rename(columns={"DEF_RATING": "Opp DefRtg", "OPP_PTS": "Opp PPG Allowed", "PACE": "Opp Pace"})
    st.dataframe(show, hide_index=True)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("MIN avg", f"{gl['MIN'].mean():.1f}")
    c2.metric("PTS avg", f"{gl['PTS'].mean():.1f}")
    c3.metric("Poss share", f"{gl['Poss Share %'].mean():.1f}%")
    c4.metric("PRA avg", f"{gl['PRA'].mean():.1f}")

    opp_abbr, loc = nba_tonight(my_abbr)
    if not opp_abbr:
        st.info("No game found for this team tonight (per the live scoreboard).")
        return
    row = d[d["TEAM_ID"] == abbr_to_id[opp_abbr]].iloc[0]
    st.subheader(f"Tonight: {'vs' if loc == 'home' else '@'} {opp_abbr}")
    st.write(f"{row['TEAM_NAME']}: DefRtg {row['DEF_RATING']:.1f} (rank {int(row['DEF_RANK'])}, 1 = best), "
             f"Pace {row['PACE']:.1f}, allows {row['OPP_PTS']:.1f} PTS / {row['OPP_REB']:.1f} REB / {row['OPP_AST']:.1f} AST.")
    ranks = {s: int(row[NBA_PROPS[s] + "_rank"]) for s in NBA_PROPS}

    opp_full = teams.find_team_by_abbreviation(opp_abbr)["full_name"]
    pdf, own = live_panel("NBA", p["full_name"], my_team["full_name"], opp_full)

    st.markdown("**Lines (auto-filled from the live book; edit to override):**")
    default = pd.DataFrame({"Stat": list(NBA_PROPS), "Line": lines_from_book(pdf, list(NBA_PROPS), "NBA", gl)})
    edited = st.data_editor(default, hide_index=True, key=f"nba_lines_{p['id']}")
    legs = attach_odds(score_legs(gl, list(NBA_PROPS), ranks, len(d), dict(zip(edited["Stat"], edited["Line"]))), pdf, "NBA")
    st.dataframe(legs.drop(columns="_price"), hide_index=True)
    best_leg_and_parlay(legs, own)
    if st.button("AI breakdown"):
        ai_summary(f"Player: {p['full_name']}\nInjury: {own}\nLast 10:\n{show.to_string(index=False)}\n\n"
                   f"Tonight vs {opp_abbr}: {row.to_dict()}\n\nLegs:\n{legs.drop(columns='_price').to_string(index=False)}")


# ---------------------------------------------------------------- NFL
@st.cache_data(ttl=3600, show_spinner=False)
def nfl_stats():
    import nflreadpy as nfl
    df = nfl.load_player_stats(seasons=[NFL_SEASON]).to_pandas()
    df = df[df["season_type"] == "REG"].copy()
    df["rush_rec_yards"] = df["rushing_yards"].fillna(0) + df["receiving_yards"].fillna(0)
    return df


def run_nfl(name):
    import nflreadpy as nfl
    df = nfl_stats()
    m = df[df["player_display_name"].str.contains(name, case=False, na=False, regex=False)]
    if m.empty:
        st.error("Player not found (try the full name).")
        return
    pname = m["player_display_name"].iloc[0]
    me = m[m["player_display_name"] == pname].sort_values("week", ascending=False).head(10).copy()
    pos, team = me["position"].iloc[0], me["team"].iloc[0]
    props = NFL_PROPS.get(pos)
    if not props:
        st.error(f"Position {pos} isn't supported (QB/RB/WR/TE only).")
        return
    tot = df.groupby(["team", "week"])[["targets", "carries"]].sum().reset_index().rename(
        columns={"targets": "team_targets", "carries": "team_carries"})
    me = me.merge(tot, on=["team", "week"], how="left")
    me["Target Share %"] = (me["targets"] / me["team_targets"] * 100).round(1)
    me["Carry Share %"] = (me["carries"] / me["team_carries"] * 100).round(1)

    posdf = df[df["position"] == pos]
    allowed, ranks_all = {}, {}
    for s in props:
        per = posdf.groupby(["opponent_team", "week"])[s].sum().groupby("opponent_team").mean()
        allowed[s], ranks_all[s] = per, per.rank(ascending=False, method="min")
        me[f"Opp allowed {s}"] = me["opponent_team"].map(per).round(1)

    st.subheader(f"{pname} ({pos}, {team}): last {len(me)} games")
    cols = ["week", "opponent_team"] + props + ["Target Share %", "Carry Share %"] + [f"Opp allowed {s}" for s in props]
    st.dataframe(me[cols].rename(columns={"opponent_team": "opp"}), hide_index=True)

    sch = nfl.load_schedules(seasons=[NFL_SEASON]).to_pandas()
    up = sch[(sch["result"].isna()) & ((sch["home_team"] == team) | (sch["away_team"] == team))].sort_values("gameday")
    if up.empty:
        st.info("No upcoming game found for this team.")
        return
    g = up.iloc[0]
    opp = g["away_team"] if g["home_team"] == team else g["home_team"]
    st.subheader(f"Next game: {'vs' if g['home_team'] == team else '@'} {opp} ({g['gameday']})")
    ranks = {s: int(ranks_all[s].get(opp)) for s in props if opp in ranks_all[s].index}
    for s in props:
        if opp in allowed[s].index:
            st.write(f"{opp} allows {allowed[s][opp]:.1f} {s} per game to {pos}s (rank {ranks[s]} most-allowed).")

    pdf, own = live_panel("NFL", pname, NFL_NAMES.get(team, team), NFL_NAMES.get(opp, opp))

    st.markdown("**Lines (auto-filled from the live book; edit to override):**")
    default = pd.DataFrame({"Stat": props, "Line": lines_from_book(pdf, props, "NFL", me)})
    edited = st.data_editor(default, hide_index=True, key=f"nfl_lines_{pname}")
    legs = attach_odds(score_legs(me, props, ranks, len(allowed[props[0]]), dict(zip(edited["Stat"], edited["Line"]))), pdf, "NFL")
    st.dataframe(legs.drop(columns="_price"), hide_index=True)
    best_leg_and_parlay(legs, own)
    if st.button("AI breakdown"):
        ai_summary(f"Player: {pname} ({pos}, {team})\nInjury: {own}\nLast 10:\n{me[cols].to_string(index=False)}\n\n"
                   f"Next opponent: {opp}\nLegs:\n{legs.drop(columns='_price').to_string(index=False)}")


# ---------------------------------------------------------------- UI
st.title("Prop Research Bot")
sport = st.radio("Sport", ["NBA", "NFL"], horizontal=True)
name = st.text_input("Search a player", placeholder="e.g. Jayson Tatum / Josh Allen")
if name:
    try:
        run_nba(name) if sport == "NBA" else run_nfl(name)
    except Exception as e:
        st.error(f"Data fetch failed: {e}")
        if sport == "NBA":
            st.caption("NBA.com sometimes blocks cloud servers. If this keeps timing out, tell Claude and "
                       "we'll switch the NBA stats source.")
st.caption("For research only. Books already price in most public info, so no tool guarantees profit. "
           "Only bet what you can afford to lose. 1-800-GAMBLER if gambling stops being fun.")
