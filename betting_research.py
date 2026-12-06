"""
Prop Research Bot: NFL + NBA  (live odds + live injuries)
Run:  pip install streamlit pandas requests nba_api nflreadpy anthropic pyarrow
      streamlit run betting_research.py
Keys: ODDS_API_KEY (live odds) and optional ANTHROPIC_API_KEY (AI breakdown),
      pasted in the sidebar or saved in Streamlit Secrets.
Research tool only. Odds from The Odds API, injuries from ESPN's public feed.
"""
import html
import os
import re
import unicodedata
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Prop Research Bot", page_icon="🔥", layout="wide")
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
STAT_LABELS = {
    "PTS": "Points", "REB": "Rebounds", "AST": "Assists", "FG3M": "3-Pointers", "PRA": "Pts+Reb+Ast",
    "passing_yards": "Pass Yds", "passing_tds": "Pass TDs", "rushing_yards": "Rush Yds",
    "receptions": "Receptions", "receiving_yards": "Rec Yds", "rush_rec_yards": "Rush+Rec Yds", "targets": "Targets",
}

# Nicknames -> real names. Real names themselves are matched against the live NBA/NFL player lists,
# so every player is searchable; this table only adds the nicknames people actually type.
ALIASES = {
    # NBA
    "kd": ["Kevin Durant"], "steph": ["Stephen Curry"], "wemby": ["Victor Wembanyama"],
    "wemba": ["Victor Wembanyama"], "sga": ["Shai Gilgeous-Alexander"], "ant": ["Anthony Edwards"],
    "ant man": ["Anthony Edwards"], "greek freak": ["Giannis Antetokounmpo"], "joker": ["Nikola Jokic"],
    "the joker": ["Nikola Jokic"], "bron": ["LeBron James"], "king james": ["LeBron James"],
    "lbj": ["LeBron James"], "ad": ["Anthony Davis"], "pg": ["Paul George"], "beard": ["James Harden"],
    "the beard": ["James Harden"], "dame": ["Damian Lillard"], "book": ["Devin Booker"],
    "melo": ["LaMelo Ball"], "dray": ["Draymond Green"], "cp": ["Chris Paul"], "kat": ["Karl-Anthony Towns"],
    "jb": ["Jaylen Brown", "Jalen Brunson"], "klaw": ["Kawhi Leonard"], "the klaw": ["Kawhi Leonard"],
    "jimmy buckets": ["Jimmy Butler"], "hali": ["Tyrese Haliburton"], "mpj": ["Michael Porter Jr."],
    "kpj": ["Kristaps Porzingis"], "unicorn": ["Kristaps Porzingis"], "jjj": ["Jaren Jackson Jr."],
    "dlo": ["D'Angelo Russell"], "wiggs": ["Andrew Wiggins"], "the process": ["Joel Embiid"],
    "jt": ["Jayson Tatum", "Jonathan Taylor"], "russ": ["Russell Westbrook", "Russell Wilson"],
    "jj": ["Justin Jefferson", "J.J. McCarthy"],
    # NFL
    "cmc": ["Christian McCaffrey"], "cmac": ["Christian McCaffrey"], "pat": ["Patrick Mahomes"],
    "jsn": ["Jaxon Smith-Njigba"], "arsb": ["Amon-Ra St. Brown"], "amon ra": ["Amon-Ra St. Brown"],
    "cd": ["CeeDee Lamb"], "jetta": ["Justin Jefferson"], "the cheetah": ["Tyreek Hill"],
    "king henry": ["Derrick Henry"], "dk": ["DK Metcalf"], "lj": ["Lamar Jackson"],
    "joey b": ["Joe Burrow"], "kw3": ["Kenneth Walker III"], "tank": ["Tank Dell"],
    "mr irrelevant": ["Brock Purdy"], "hollywood": ["Marquise Brown"],
}

st.markdown("""
<style>
.hero{background:linear-gradient(120deg,#7c3aed,#ec4899 55%,#f59e0b);padding:18px 22px;border-radius:20px;
      color:#fff;margin-bottom:14px;box-shadow:0 8px 24px rgba(236,72,153,.25)}
.hero h1{margin:0;font-size:1.8rem;color:#fff;padding:0}
.hero p{margin:4px 0 0;opacity:.95}
div[data-testid="stMetric"]{background:rgba(124,58,237,.13);border:1px solid rgba(236,72,153,.35);
      padding:10px 14px;border-radius:16px}
.stTabs [data-baseweb="tab"]{font-weight:700;font-size:1rem}
.stButton>button{background:linear-gradient(90deg,#7c3aed,#ec4899);color:#fff;border:0;border-radius:14px;
      font-weight:700;padding:.5rem 1rem}
.leg{border-radius:18px;padding:14px 18px;margin:10px 0;color:#fff;box-shadow:0 6px 18px rgba(0,0,0,.25)}
.leg.over{background:linear-gradient(120deg,#059669,#34d399)}
.leg.under{background:linear-gradient(120deg,#dc2626,#fb923c)}
.leg .tag{font-size:.75rem;letter-spacing:.08em;font-weight:800;opacity:.9}
.leg .big{font-size:1.45rem;font-weight:800;line-height:1.25}
.leg .sub{opacity:.96;font-size:.92rem;margin-top:2px}
.pill{display:inline-block;padding:3px 12px;border-radius:999px;font-weight:700;font-size:.85rem;margin:2px 4px 2px 0}
.pill.hot{background:#f97316;color:#fff}.pill.cold{background:#38bdf8;color:#04283f}.pill.even{background:#a78bfa;color:#fff}
</style>
""", unsafe_allow_html=True)
st.markdown('<div class="hero"><h1>🔥 Prop Research Bot</h1>'
            '<p>🏀 NBA &nbsp;+&nbsp; 🏈 NFL &nbsp;·&nbsp; last-10 form · matchups · injuries · live odds · smart parlays</p></div>',
            unsafe_allow_html=True)


def get_secret(name):
    """Read a key from Streamlit Secrets if present, otherwise from environment variables."""
    try:
        return st.secrets[name]
    except Exception:
        return os.getenv(name, "")


ODDS_KEY = st.sidebar.text_input("🔑 The Odds API key", value=get_secret("ODDS_API_KEY"), type="password")
st.sidebar.caption("Odds refresh every 60s. Each lookup uses several API credits (one per market).")
if st.sidebar.button("🔄 Refresh odds & injuries"):
    st.cache_data.clear()


# ---------------------------------------------------------------- names + search
def fold(s):
    """Lowercase, strip accents/punctuation, return name tokens: 'Luka Dončić' -> ['luka', 'doncic']."""
    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace(".", "").replace("'", "").replace("\u2019", "")
    return re.sub(r"[^a-z ]", " ", s).split()


def norm(s):
    t = fold(s)
    if len(t) > 2 and t[-1] in ("jr", "sr", "ii", "iii", "iv"):
        t = t[:-1]
    return " ".join(t)


def name_matches(query, full_name):
    """Each typed word must start a word of the name ('steph curry' -> 'Stephen Curry');
    also tolerates spacing differences ('cee dee lamb' -> 'CeeDee Lamb')."""
    q, n = fold(query), fold(full_name)
    if not q:
        return False
    if all(any(w.startswith(x) for w in n) for x in q):
        return True
    cq = "".join(q)
    return len(cq) >= 5 and cq in "".join(n)


def expand_query(q):
    return [q] + ALIASES.get(" ".join(fold(q)), [])


@st.cache_data(ttl=3600, show_spinner=False)
def nfl_stats():
    import nflreadpy as nfl
    df = nfl.load_player_stats(seasons=[NFL_SEASON]).to_pandas()
    df = df[df["season_type"] == "REG"].copy()
    df["rush_rec_yards"] = df["rushing_yards"].fillna(0) + df["receiving_yards"].fillna(0)
    return df


@st.cache_data(ttl=3600, show_spinner="Loading NFL players...")
def nfl_index():
    """Every NFL player: those with stats this season plus everyone on a roster."""
    import nflreadpy as nfl
    stats = nfl_stats()
    idx = stats.drop_duplicates("player_display_name")[["player_display_name", "position", "team"]].rename(
        columns={"player_display_name": "name"})
    idx["has_stats"] = True
    try:
        r = nfl.load_rosters(seasons=[NFL_SEASON]).to_pandas()
        col = "full_name" if "full_name" in r.columns else "player_name"
        ro = r[[col, "position", "team"]].rename(columns={col: "name"}).dropna(subset=["name"])
        ro = ro.drop_duplicates("name")
        ro = ro[~ro["name"].isin(idx["name"])].copy()
        ro["has_stats"] = False
        idx = pd.concat([idx, ro], ignore_index=True)
    except Exception:
        pass
    return idx


def search_players(query, mode):
    qs = expand_query(query)
    out, notes = [], []
    if mode in ("Both", "NBA"):
        try:
            from nba_api.stats.static import players
            for x in players.get_players():
                if any(name_matches(q, x["full_name"]) for q in qs):
                    out.append({"sport": "NBA", "name": x["full_name"], "id": x["id"], "rank": 0 if x["is_active"] else 3,
                                "detail": "🏀 NBA" + ("" if x["is_active"] else " (inactive)")})
        except Exception as e:
            notes.append(f"NBA player list unavailable: {e}")
    if mode in ("Both", "NFL"):
        try:
            for r in nfl_index().itertuples():
                if any(name_matches(q, r.name) for q in qs):
                    ok = r.has_stats and r.position in NFL_PROPS
                    out.append({"sport": "NFL", "name": r.name, "id": None,
                                "rank": 0 if ok else (1 if r.has_stats else 2),
                                "detail": f"🏈 NFL {r.position} {r.team}" + ("" if r.has_stats else " (no stats yet)")})
        except Exception as e:
            notes.append(f"NFL player list unavailable: {e}")
    out.sort(key=lambda d: (d["rank"], d["name"]))
    return out, notes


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
    home = g["home_team"]
    rows = []
    for b in g["bookmakers"]:
        row = {"Book": b["title"]}
        for m in b["markets"]:
            for o in m["outcomes"]:
                if m["key"] == "h2h":
                    row[f"Moneyline {'Home' if o['name'] == home else 'Away'}"] = fmt_price(o["price"])
                elif m["key"] == "spreads" and o["name"] == home:
                    row["Spread (home)"] = f"{o['point']:+g} ({fmt_price(o['price'])})"
                elif m["key"] == "totals" and o["name"] == "Over":
                    row["Total"] = f"{o['point']:g} (o{fmt_price(o['price'])})"
        rows.append(row)
    return pd.DataFrame(rows)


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
        row = {"Market": mkt.replace("player_", "").replace("_", " ").title(), "Line": line if line else ""}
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
        st.warning(f"Couldn't load the injury report: {e}")
        return None
    for i in inj.get(team_key(my_full), []):
        if norm(i["Player"]) == norm(player):
            own = i
    if own:
        msg = f"🩹 {player}: **{own['Status']}**. {own['Detail']}"
        (st.error if own["Status"].lower() in ("out", "doubtful") else st.warning)(msg)
    else:
        st.success(f"✅ {player} is not on the injury report.")
    c1, c2 = st.columns(2)
    for col, name in ((c1, my_full), (c2, opp_full)):
        with col:
            st.markdown(f"**{name}**")
            lst = inj.get(team_key(name), [])
            if lst:
                st.dataframe(pd.DataFrame(lst), hide_index=True)
            else:
                st.caption("No players listed. 🎉")
    return own


def odds_panel(sport, player, my_full, opp_full):
    pdf = pd.DataFrame()
    if not ODDS_KEY:
        st.info("🔑 Paste your The Odds API key in the sidebar (tap the arrow at the top left) to see live odds.")
        return pdf
    try:
        ev = find_event(sport, my_full, opp_full, ODDS_KEY)
        if not ev:
            st.info("No upcoming or live event with odds found for this matchup yet.")
            return pdf
        st.caption(f"{ev['away_team']} @ {ev['home_team']} · starts {ev['commence_time']} (UTC)")
        gl = game_lines(sport, ev, ODDS_KEY)
        if len(gl):
            st.markdown("#### 🏟️ Game lines")
            st.dataframe(gl, hide_index=True)
        pdf, rem = fetch_props(sport, ev["id"], player, ODDS_KEY)
        if pdf.empty:
            st.info("No player props posted for this player yet. Books usually post them on game day.")
        else:
            st.markdown(f"#### 🎲 Every live prop for {player}")
            st.dataframe(all_props_table(pdf), hide_index=True)
        if rem is not None:
            st.caption(f"Odds API credits remaining: {rem}")
    except Exception as e:
        st.error(f"Odds fetch failed: {e}")
    return pdf


def live_panels(sport, player, my_full, opp_full, t_inj, t_odds):
    with t_inj:
        own = injury_panel(sport, player, my_full, opp_full)
    with t_odds:
        pdf = odds_panel(sport, player, my_full, opp_full)
    return pdf, own


def lines_from_book(pdf, props, sport, log):
    stat_to_mkt = {v: k for k, v in MARKETS[sport].items() if v}
    out = []
    for s in props:
        ml = main_line(pdf, stat_to_mkt[s]) if len(pdf) and s in stat_to_mkt else None
        out.append(float(ml) if ml is not None else half_round(log[s].median()))
    return out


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
    legs["Hit %"] = (legs["L10 Hit"] * 100).round().astype(int)
    legs["Best Odds"] = [fmt_price(p) if p is not None else "n/a" for p in price]
    legs["Book"] = book
    legs["Implied %"] = [f"{i:.0%}" if i is not None else "" for i in imp]
    legs["Edge vs L10"] = [f"{e:+.0%}" if e is not None else "" for e in edge]
    legs["L10 Hit"] = [f"{int(round(h * 10))}/10" for h in legs["L10 Hit"]]
    legs["_price"] = price
    legs["Stat"] = [STAT_LABELS.get(s, s) for s in legs["Stat"]]
    return legs


COMPOSITE = {"Pts+Reb+Ast": {"Points", "Rebounds", "Assists"}, "Rush+Rec Yds": {"Rush Yds", "Rec Yds"}}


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


def leg_card(r, tag):
    cls = "over" if r["Side"] == "Over" else "under"
    priced = r["_price"] == r["_price"] and r["_price"] is not None
    odds = html.escape(str(r["Best Odds"])) if priced else "no live price yet"
    book = f" · {html.escape(str(r['Book']))}" if priced and r["Book"] else ""
    edge = f" · edge {html.escape(str(r['Edge vs L10']))}" if priced and r["Edge vs L10"] else ""
    st.markdown(
        f'<div class="leg {cls}"><div class="tag">{html.escape(tag)}</div>'
        f'<div class="big">{"⬆️" if cls == "over" else "⬇️"} {html.escape(str(r["Stat"]))} '
        f'{html.escape(str(r["Side"]))} {r["Line"]}</div>'
        f'<div class="sub">💵 {odds}{book} · hit {html.escape(str(r["L10 Hit"]))} last 10{edge}</div></div>',
        unsafe_allow_html=True)


def show_legs(legs):
    cols = ["Stat", "Side", "Line", "Last10 Avg", "Hit %", "Score", "Opp Rank Allowed", "Best Odds", "Book", "Edge vs L10"]
    st.dataframe(legs[cols], hide_index=True, column_config={
        "Hit %": st.column_config.ProgressColumn("Hit rate", min_value=0, max_value=100, format="%d%%"),
        "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=1.1, format="%.2f"),
    })


def best_leg_and_parlay(legs, own_status, key):
    if own_status and own_status["Status"].lower() in ("out", "doubtful"):
        st.error("🚫 Player is listed Out/Doubtful, so no parlay is suggested.")
        return
    priced = legs[legs["_price"].notna()]
    pool = priced if len(priced) else legs
    leg_card(pool.iloc[0], "⭐ BEST KNOWN LEG")
    if not len(priced):
        st.caption("No live price found for this player yet, so this leg is ranked on form and matchup only.")
    good = pick_legs(pool)
    st.markdown("### 🎰 Suggested parlay")
    if len(good) < 2:
        st.info("No strong multi-leg parlay tonight. The best single leg above may be the better play.")
        return
    for _, r in good.iterrows():
        leg_card(r, "PARLAY LEG")
    if good["_price"].notna().all():
        dec = 1.0
        for p in good["_price"]:
            dec *= am_to_dec(p)
        st.metric("💥 Combined odds (if legs were independent)", fmt_price(dec_to_am(dec)))
        st.caption("Same-game parlays are priced by the book with correlation, so the real price will differ. "
                   "Check the book's own SGP quote.")
    if "celebrated" not in st.session_state:
        st.session_state["celebrated"] = set()
    if key not in st.session_state["celebrated"]:
        st.session_state["celebrated"].add(key)
        st.balloons()


def form_pill(delta, label):
    cls = "hot" if delta > 0.05 else ("cold" if delta < -0.05 else "even")
    word = {"hot": "🔥 Heating up", "cold": "🧊 Cooling off", "even": "➖ Steady"}[cls]
    st.markdown(f'<span class="pill {cls}">{word}</span> <span style="opacity:.8">{html.escape(label)}</span>',
                unsafe_allow_html=True)


def ai_summary(payload):
    key = get_secret("ANTHROPIC_API_KEY")
    if not key:
        st.warning("Set ANTHROPIC_API_KEY to enable the AI breakdown.")
        return
    import anthropic
    msg = anthropic.Anthropic(api_key=key).messages.create(
        model="claude-sonnet-5-5", max_tokens=900,
        messages=[{"role": "user", "content":
                   "You are a sports prop research analyst. Using ONLY the data below, write a concise, fun-to-read "
                   "breakdown: recent form, role/utilization, performance vs strong/weak defenses, tonight's matchup, "
                   "injuries that matter, live odds value, and the strongest and weakest legs. Be honest about small "
                   "samples.\n\n" + payload}])
    st.markdown(msg.content[0].text)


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


@st.cache_data(ttl=600, show_spinner="Pulling game log...")
def nba_gamelog(pid):
    from nba_api.stats.endpoints import playergamelog
    return playergamelog.PlayerGameLog(player_id=pid, season=NBA_SEASON, timeout=30).get_data_frames()[0]


@st.cache_data(ttl=600, show_spinner=False)
def nba_teamlog(tid):
    from nba_api.stats.endpoints import teamgamelog
    return teamgamelog.TeamGameLog(team_id=tid, season=NBA_SEASON, timeout=30).get_data_frames()[0]


@st.cache_data(ttl=120, show_spinner=False)
def nba_tonight(abbr):
    from nba_api.live.nba.endpoints import scoreboard
    for g in scoreboard.ScoreBoard().get_dict()["scoreboard"]["games"]:
        h, a = g["homeTeam"]["teamTricode"], g["awayTeam"]["teamTricode"]
        if abbr == h:
            return a, "home"
        if abbr == a:
            return h, "away"
    return None, None


def run_nba(p):
    from nba_api.stats.static import teams
    gl = nba_gamelog(p["id"]).copy()
    if gl.empty:
        st.error("No games this season for that player (injured all year, or hasn't debuted).")
        return
    parsed = pd.to_datetime(gl["GAME_DATE"], format="%b %d, %Y", errors="coerce")
    gl["GAME_DATE"] = parsed if parsed.notna().all() else pd.to_datetime(gl["GAME_DATE"])
    gl = gl.sort_values("GAME_DATE", ascending=False).head(10).copy()
    gl["PRA"] = gl["PTS"] + gl["REB"] + gl["AST"]
    gl["OPP"] = gl["MATCHUP"].str.split().str[-1]
    my_abbr = gl["MATCHUP"].iloc[0].split()[0]
    my_team = teams.find_team_by_abbreviation(my_abbr)

    tg = nba_teamlog(my_team["id"]).copy()
    tg["TEAM_POSS"] = tg["FGA"] + 0.44 * tg["FTA"] + tg["TOV"]
    gl = gl.merge(tg[["Game_ID", "TEAM_POSS"]], on="Game_ID", how="left")
    gl["Possession share %"] = ((gl["FGA"] + 0.44 * gl["FTA"] + gl["TOV"]) / gl["TEAM_POSS"] * 100).round(1)

    d = nba_defense().copy()
    abbr_to_id = {t["abbreviation"]: t["id"] for t in teams.get_teams()}
    gl = gl.merge(d, left_on=gl["OPP"].map(abbr_to_id).rename("TEAM_ID_OPP"), right_on="TEAM_ID",
                  how="left", suffixes=("", "_d"))
    for c in ["OPP_PTS", "OPP_REB", "OPP_AST", "OPP_FG3M", "OPP_PRA"]:
        d[c + "_rank"] = d[c].rank(ascending=False, method="min")
    d["DEF_RANK"] = d["DEF_RATING"].rank(ascending=True, method="min")

    t_last, t_match, t_inj, t_odds, t_pick = st.tabs(
        ["📊 Last 10", "🛡️ Matchup", "🩹 Injuries", "💰 Live odds", "🎯 Best leg & parlay"])

    show = gl[["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA", "Possession share %",
               "DEF_RATING", "OPP_PTS", "PACE"]].copy()
    show["GAME_DATE"] = show["GAME_DATE"].dt.strftime("%b %d")
    show = show.rename(columns={"DEF_RATING": "Opp DefRtg", "OPP_PTS": "Opp PPG allowed", "PACE": "Opp pace"})
    l5 = gl.head(5)
    with t_last:
        st.markdown(f"### 🏀 {p['name']} · {my_abbr}")
        form_pill((l5["PTS"].mean() - gl["PTS"].mean()) / max(gl["PTS"].mean(), 1), "last 5 vs last 10 scoring")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("⏱️ Minutes", f"{gl['MIN'].mean():.1f}", f"{l5['MIN'].mean() - gl['MIN'].mean():+.1f}")
        c2.metric("🏀 Points", f"{gl['PTS'].mean():.1f}", f"{l5['PTS'].mean() - gl['PTS'].mean():+.1f}")
        c3.metric("📈 Pts+Reb+Ast", f"{gl['PRA'].mean():.1f}", f"{l5['PRA'].mean() - gl['PRA'].mean():+.1f}")
        c4.metric("🎯 Possession share", f"{gl['Possession share %'].mean():.1f}%")
        st.caption("Little arrows compare the last 5 games to the last 10.")
        stat = st.selectbox("Chart a stat", list(NBA_PROPS), format_func=lambda s: STAT_LABELS[s],
                            key=f"nba_chart_{p['id']}")
        chart = gl.sort_values("GAME_DATE").assign(Game=lambda x: x["GAME_DATE"].dt.strftime("%b %d")).set_index("Game")
        st.bar_chart(chart[[stat]], color="#ec4899")
        with st.expander("Full game-by-game table"):
            st.dataframe(show, hide_index=True)

    opp_abbr, loc = nba_tonight(my_abbr)
    if not opp_abbr:
        for t in (t_match, t_inj, t_odds, t_pick):
            with t:
                st.info("😴 No game found for this team tonight (per the live scoreboard).")
        return
    row = d[d["TEAM_ID"] == abbr_to_id[opp_abbr]].iloc[0]
    with t_match:
        st.markdown(f"### Tonight: {'vs' if loc == 'home' else '@'} {row['TEAM_NAME']}")
        m1, m2, m3 = st.columns(3)
        m1.metric("🛡️ Defensive rating", f"{row['DEF_RATING']:.1f}", f"rank {int(row['DEF_RANK'])} (1 = best)", delta_color="off")
        m2.metric("⚡ Pace", f"{row['PACE']:.1f}")
        m3.metric("🏀 Points allowed", f"{row['OPP_PTS']:.1f}", f"rank {int(row['OPP_PTS_rank'])} most", delta_color="off")
        st.write(f"They also allow **{row['OPP_REB']:.1f}** rebounds and **{row['OPP_AST']:.1f}** assists per game.")
    ranks = {s: int(row[NBA_PROPS[s] + "_rank"]) for s in NBA_PROPS}

    opp_full = teams.find_team_by_abbreviation(opp_abbr)["full_name"]
    pdf, own = live_panels("NBA", p["name"], my_team["full_name"], opp_full, t_inj, t_odds)

    with t_pick:
        st.markdown("##### ✏️ Lines (auto-filled from the live book, edit to override)")
        default = pd.DataFrame({"Stat": list(NBA_PROPS), "Line": lines_from_book(pdf, list(NBA_PROPS), "NBA", gl)})
        edited = st.data_editor(default, hide_index=True, key=f"nba_lines_{p['id']}")
        legs = attach_odds(score_legs(gl, list(NBA_PROPS), ranks, len(d), dict(zip(edited["Stat"], edited["Line"]))), pdf, "NBA")
        best_leg_and_parlay(legs, own, f"NBA-{p['id']}")
        with st.expander("All legs ranked"):
            show_legs(legs)
        if st.button("🤖 AI breakdown", key=f"nba_ai_{p['id']}"):
            ai_summary(f"Player: {p['name']}\nInjury: {own}\nLast 10:\n{show.to_string(index=False)}\n\n"
                       f"Tonight vs {opp_abbr}: {row.to_dict()}\n\nLegs:\n{legs.drop(columns='_price').to_string(index=False)}")


# ---------------------------------------------------------------- NFL
@st.cache_data(ttl=3600, show_spinner=False)
def nfl_schedule():
    import nflreadpy as nfl
    return nfl.load_schedules(seasons=[NFL_SEASON]).to_pandas()


def run_nfl(pname):
    df = nfl_stats()
    m = df[df["player_display_name"] == pname]
    if m.empty:
        st.warning(f"🕒 {pname} is on a roster but has no stats yet this season, so there's no game log to show.")
        return
    me = m.sort_values("week", ascending=False).head(10).copy()
    pos, team = me["position"].iloc[0], me["team"].iloc[0]
    props = NFL_PROPS.get(pos)
    if not props:
        st.error(f"Position {pos} isn't supported yet (QB, RB, WR and TE only).")
        return
    tot = df.groupby(["team", "week"])[["targets", "carries"]].sum().reset_index().rename(
        columns={"targets": "team_targets", "carries": "team_carries"})
    me = me.merge(tot, on=["team", "week"], how="left")
    me["Target share %"] = (me["targets"] / me["team_targets"] * 100).round(1)
    me["Carry share %"] = (me["carries"] / me["team_carries"] * 100).round(1)

    posdf = df[df["position"] == pos]
    allowed, ranks_all = {}, {}
    for s in props:
        per = posdf.groupby(["opponent_team", "week"])[s].sum().groupby("opponent_team").mean()
        allowed[s], ranks_all[s] = per, per.rank(ascending=False, method="min")
        me[f"Opp allows ({STAT_LABELS[s]})"] = me["opponent_team"].map(per).round(1)

    t_last, t_match, t_inj, t_odds, t_pick = st.tabs(
        ["📊 Last 10", "🛡️ Matchup", "🩹 Injuries", "💰 Live odds", "🎯 Best leg & parlay"])
    l5 = me.head(5)
    k = props[0]
    with t_last:
        st.markdown(f"### 🏈 {pname} · {pos} · {team}")
        form_pill((l5[k].mean() - me[k].mean()) / max(abs(me[k].mean()), 1), f"last 5 vs last 10 {STAT_LABELS[k].lower()}")
        c1, c2, c3 = st.columns(3)
        c1.metric(f"🔥 {STAT_LABELS[k]}", f"{me[k].mean():.1f}", f"{l5[k].mean() - me[k].mean():+.1f}")
        c2.metric("🎯 Target share", f"{me['Target share %'].mean():.1f}%")
        c3.metric("🏃 Carry share", f"{me['Carry share %'].mean():.1f}%")
        st.caption("Little arrows compare the last 5 games to the last 10.")
        stat = st.selectbox("Chart a stat", props, format_func=lambda s: STAT_LABELS[s], key=f"nfl_chart_{pname}")
        chart = me.sort_values("week").assign(Week=lambda x: "Wk " + x["week"].astype(int).astype(str)).set_index("Week")
        st.bar_chart(chart[[stat]], color="#ec4899")
        cols = ["week", "opponent_team"] + props + ["Target share %", "Carry share %"] + \
               [f"Opp allows ({STAT_LABELS[s]})" for s in props]
        with st.expander("Full game-by-game table"):
            st.dataframe(me[cols].rename(columns={"opponent_team": "opp"}), hide_index=True)

    sch = nfl_schedule()
    up = sch[(sch["result"].isna()) & ((sch["home_team"] == team) | (sch["away_team"] == team))].sort_values("gameday")
    if up.empty:
        for t in (t_match, t_inj, t_odds, t_pick):
            with t:
                st.info("😴 No upcoming game found for this team.")
        return
    g = up.iloc[0]
    opp = g["away_team"] if g["home_team"] == team else g["home_team"]
    ranks = {s: int(ranks_all[s].get(opp)) for s in props if opp in ranks_all[s].index}
    with t_match:
        st.markdown(f"### Next: {'vs' if g['home_team'] == team else '@'} {NFL_NAMES.get(opp, opp)} · {g['gameday']}")
        cols_m = st.columns(len(props))
        for col, s in zip(cols_m, props):
            if opp in allowed[s].index:
                col.metric(f"🛡️ {STAT_LABELS[s]} allowed", f"{allowed[s][opp]:.1f}",
                           f"rank {ranks[s]} most to {pos}s", delta_color="off")

    pdf, own = live_panels("NFL", pname, NFL_NAMES.get(team, team), NFL_NAMES.get(opp, opp), t_inj, t_odds)

    with t_pick:
        st.markdown("##### ✏️ Lines (auto-filled from the live book, edit to override)")
        default = pd.DataFrame({"Stat": props, "Line": lines_from_book(pdf, props, "NFL", me)})
        edited = st.data_editor(default, hide_index=True, key=f"nfl_lines_{pname}")
        legs = attach_odds(score_legs(me, props, ranks, len(allowed[props[0]]), dict(zip(edited["Stat"], edited["Line"]))), pdf, "NFL")
        best_leg_and_parlay(legs, own, f"NFL-{pname}")
        with st.expander("All legs ranked"):
            show_legs(legs)
        if st.button("🤖 AI breakdown", key=f"nfl_ai_{pname}"):
            ai_summary(f"Player: {pname} ({pos}, {team})\nInjury: {own}\nLast 10:\n{me[cols].to_string(index=False)}\n\n"
                       f"Next opponent: {opp}\nLegs:\n{legs.drop(columns='_price').to_string(index=False)}")


# ---------------------------------------------------------------- app
mode = st.radio("League", ["Both", "NBA", "NFL"], horizontal=True,
                format_func=lambda m: {"Both": "🔎 Both", "NBA": "🏀 NBA", "NFL": "🏈 NFL"}[m])
query = st.text_input("🔍 Search any player", placeholder="Try: Caleb Williams, Steph, Wemby, CMC, Jokic...")
if query:
    results, notes = search_players(query, mode)
    for n in notes:
        st.warning(n)
    if not results:
        st.error("🤷 No player matches that. Try just the last name, or switch the league above. "
                 "Players with no stats yet this season can be found but won't have a game log.")
    else:
        i = 0
        if len(results) > 1:
            i = st.selectbox(f"{len(results)} players match. Pick one:", range(len(results)),
                             format_func=lambda k: f"{results[k]['name']} · {results[k]['detail']}",
                             key=f"pick_{mode}_{query}")
        chosen = results[i]
        try:
            run_nba(chosen) if chosen["sport"] == "NBA" else run_nfl(chosen["name"])
        except Exception as e:
            st.error(f"Data fetch failed: {e}")
            if chosen["sport"] == "NBA":
                st.caption("NBA.com sometimes blocks cloud servers. If this keeps timing out, tell Claude and "
                           "we'll switch the NBA stats source.")
else:
    st.info("👆 Type a player's name or nickname to get started. Nicknames like Steph, KD, Wemby, CMC and JSN work too.")

try:
    from nba_api.stats.static import players as _p
    nba_n = len(_p.get_players())
except Exception:
    nba_n = "n/a"
try:
    _idx = nfl_index()
    nfl_n = f"{len(_idx)} ({int(_idx['has_stats'].sum())} with stats)"
except Exception as e:
    nfl_n = f"failed to load ({e})"
with st.sidebar.expander("⚙️ Data status"):
    st.write(f"🏀 NBA players known: {nba_n}")
    st.write(f"🏈 NFL players known: {nfl_n}")

st.caption("For research only. Books already price in most public info, so no tool guarantees profit. "
           "Only bet what you can afford to lose. 1-800-GAMBLER if gambling stops being fun.")
