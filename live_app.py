"""
Live Guillotine standings page.   Start with:  start_live_view.bat   (or:  streamlit run live_app.py)

Needs live_inputs_<season>_wk<week>.json (the model's projections). "refresh_live_inputs.py" rewrites it once a day (about 11 AM Central);
"Guillotine Week Projection 5.ipynb" produces the same file by hand.
Shared settings (immune teams, cut override) live in live_config.json so every viewer sees the same thing.
Built phone-first: team cards in a one-column grid on small screens, tabs instead of side-by-side tables,
and the settings sidebar starts collapsed.
"""
import os

import pandas as pd
import streamlit as st

import guillotine_history as gh
import guillotine_live as gl
import live_cards
import live_charts

st.set_page_config(page_title="Guillotine live", page_icon="⚔️", layout="wide", initial_sidebar_state="collapsed")
st.markdown(live_cards.CSS, unsafe_allow_html=True)

REFRESH_STALE_MINUTES = 27 * 60      # projections refresh once a day (about 11 AM Central): warn only once a whole day plus 3 hours of slack has been missed

SORTS = {
    # each list's primary column sorts worst/best-first as before; on a tie, break by the OTHER probability column (lowest to
    # highest) -- p_in_elim_spot already equals p_eliminated for a non-immune team and is an immune team's real odds of losing
    # immunity, so it alone slots every team in by real risk instead of clumping all-0% teams together -- then break any
    # remaining tie by projected final (lowest to highest)
    "Elimination risk": (["p_in_elim_spot", "p_first", "expected_final"], [False, True, True]),
    "Points now": (["current"], [False]),
    "Projected final": (["expected_final"], [False]),
    "First-place chance": (["p_first", "p_in_elim_spot", "expected_final"], [False, True, True]),
    "Title chance": (["p_title", "p_first", "expected_final"], [False, False, False]),
}


@st.cache_data(ttl=60)
def cached_state():
    return gl.nfl_state()


@st.cache_data(ttl=30)
def cached_inputs(path, mtime):
    return gl.load_inputs(path)


def _secret(key, default=None):
    """st.secrets raises outright when no secrets.toml exists at all (true for local runs), instead of just missing the key."""
    try:
        return st.secrets.get(key, default)
    except Exception:
        return default


@st.cache_resource
def start_sampler():
    """One background recorder per server process: keeps the Trends history whether or not anyone has the page open.
    If a GITHUB_TOKEN secret is set, it also archives each week's history to the "history-archive" branch (see
    guillotine_history.py) so it survives redeploys instead of living only on this server's disk."""
    if os.environ.get("GUILLOTINE_NO_LOG"):                      # tests / previews must not write real history
        return None
    sampler = gh.Sampler(github_token=_secret("GITHUB_TOKEN"), github_repo=_secret("GITHUB_REPO", "Nicholas-Traina/guillotine-live"))
    sampler.start()
    return sampler


sampler = start_sampler()


def recorder_status_text():
    """One line saying whether the background recorder is alive (so an empty chart is never a mystery)."""
    if sampler is None:
        return ""
    when = gl.format_central(sampler.last_time, seconds=False) if sampler.last_time else "starting up"
    state = {"recorded": "recording (a game is live)", "idle": "waiting for a game to start"}.get(sampler.last_status, sampler.last_status)
    archive = ""
    if sampler.github_token:
        push_error = next((r.last_push_error for r in sampler.recorders.values() if r.last_push_error), None)
        archive = " · history archiving: error, retrying" if push_error else " · history archiving: on"
    return f"Recorder: {state} · last check {when}" + (" · hit an error, retrying" if sampler.last_error else "") + archive


def show_chart(chart):
    try:
        st.altair_chart(chart, width="stretch")
    except TypeError:                                            # older Streamlit
        st.altair_chart(chart, use_container_width=True)


@st.cache_data(ttl=15, show_spinner=False)
def cached_snapshot(path, mtime, season, week, immune, k, n_sims, projection):
    """One computation shared by every viewer (at most one Sleeper/ESPN fetch + simulation per 15 seconds)."""
    inputs = cached_inputs(path, mtime)
    return gl.live_snapshot(inputs["league_id"], season, week, inputs, immune_owners=list(immune), k=k, n_sims=n_sims, projection=projection)


# ---------------------------------------------------------------- sidebar (settings; collapsed by default)
try:
    state = cached_state()
except Exception as e:
    st.error(f"Can't reach Sleeper to find the current NFL week: {e}")
    st.stop()

cfg = gl.load_config()
cfg_key = "|".join(sorted(u.lower() for u in cfg["immune_teams"])) + f"#{cfg['eliminations_override']}"      # new config -> widgets reset

st.sidebar.header("Settings")
default_view = os.environ.get("GUILLOTINE_DEFAULT_VIEW", "Cards")
view = st.sidebar.radio("View", ["Cards", "Table"], index=0 if default_view == "Cards" else 1, horizontal=True)
sort_by = st.sidebar.selectbox("Sort by", list(SORTS), index=0)
proj_keys = list(gl.PROJECTION_LABELS)
projection = st.sidebar.selectbox("Projection", proj_keys, index=proj_keys.index(cfg["projection_source"]),
                                  format_func=lambda key: gl.PROJECTION_LABELS[key], key=f"proj_{cfg['projection_source']}",
                                  help="Which projection drives the expected finals and odds. Set the default for everyone in live_config.json.")
show_banner = st.sidebar.checkbox("Show score banner", value=True, help="Keeps your team's safe scores (beating the elimination line in 50% and 95% of simulations) and winning score (beating every other team in half of them) at the top of the page. Pick your team under My team.")
season = st.sidebar.number_input("Season", value=state["season"], step=1, format="%d")
week = st.sidebar.number_input("Week", value=state["week"], min_value=1, max_value=18, step=1)
refresh = st.sidebar.slider("Refresh every (seconds)", 10, 120, 30, step=5)
n_sims = st.sidebar.select_slider("Simulations", options=[5000, 10000, 20000, 50000], value=10000)

path = gl.find_inputs_file(int(season), int(week))
if not path:
    st.title("⚔️ Guillotine live")
    st.error(f"No `live_inputs_{int(season)}_wk{int(week)}.json` next to this app yet. It is created by `refresh_live_inputs.py` "
             f"(daily) or by **Guillotine Week Projection 5.ipynb**.")
    st.stop()
mtime = os.path.getmtime(path)
inputs = cached_inputs(path, mtime)

owners = sorted((inputs["owners"][str(r)] for r in inputs["alive_roster_ids"]), key=str.lower)
lower_owners = [o.lower() for o in owners]
hl = cfg["highlight_default"].lower()
immune_default = [o for o in owners if o.lower() in {u.lower() for u in cfg["immune_teams"]}]
immune = st.sidebar.multiselect("Immune teams (can't be eliminated)", owners, default=immune_default, key=f"immune_{cfg_key}")
default_k = int(inputs.get("eliminations_by_week", {}).get(str(int(week)), 1))
k_override = st.sidebar.number_input(f"Teams eliminated (0 = schedule: {default_k})", min_value=0, max_value=5,
                                     value=cfg["eliminations_override"], step=1, key=f"k_{cfg_key}")
k = int(k_override) if k_override else default_k
age = gl.inputs_age_minutes(inputs)
age_txt = f" ({age / 60:.1f} h ago)" if age is not None and age >= 90 else (f" ({age:.0f} min ago)" if age is not None else "")
st.sidebar.caption(f"Projections: {os.path.basename(path)}\n\ngenerated {gl.inputs_generated_text(inputs)}{age_txt}")
st.sidebar.caption("Immune teams and the cut count are shared settings (live_config.json). Changing them here only affects your own view.")

# ---------------------------------------------------------------- header + "my team" (top of the page, not hidden in the sidebar)
st.markdown(f"### ⚔️ Guillotine · week {int(week)}")
my_team = st.selectbox("★ My team", ["-"] + owners, index=(1 + lower_owners.index(hl)) if hl in lower_owners else 0)
st.caption(f"{k} team{'s' if k != 1 else ''} eliminated this week" + (f" · 🛡 immune: {', '.join(immune)}" if immune else "")
           + f" · projection: {gl.PROJECTION_LABELS[projection]}")


def outcome_table(snap):
    """Expander under the cards: every way this week can end, its live chance and each team's title odds in it."""
    champ, probs = snap.get("champ"), snap.get("outcome_probs")
    if not champ or probs is None:
        return
    teams = list(champ["teams"])
    rows = []
    for o, p in sorted(zip(champ["outcomes"], probs), key=lambda x: -x[1]):
        kept = [t for t, v in o["immunities"].items() if v and t != o["winner"] or len(v) > 1]
        rows.append({"Chance": p * 100, "First (immunity)": o["winner"], "Cut": ", ".join(o["eliminated"]),
                     "Also immune next week": ", ".join(kept), **{t: o["title"].get(t, 0.0) * 100 for t in teams}})
    if all(o["winner"] == "—" for o in champ["outcomes"]):     # 2-team final next week: immunity no longer matters, only who is cut
        rows = [{k: v for k, v in r.items() if k not in ("First (immunity)", "Also immune next week")} for r in rows]
    with st.expander("Title odds by how this week ends"):
        st.caption(f"Each row is one way this week can finish. Chance = share of this page's simulations of the week that end that way. "
                   f"Team columns = that team's chance of winning the league if it does ({champ.get('n_seasons', '?')} simulated rest-of-seasons each, "
                   f"generated {str(champ.get('generated_at', ''))[:16].replace('T', ' ')}). A team's Title bar sums Chance x its column.")
        num = st.column_config.NumberColumn
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={"Chance": num("Chance", format="%.1f%%"), **{t: num(t, format="%.1f%%") for t in teams}})


# ---------------------------------------------------------------- live panel
@st.fragment(run_every=f"{refresh}s")
def live_panel():
    try:
        snap = cached_snapshot(path, mtime, int(season), int(week), tuple(sorted(immune)), k, n_sims, projection)
        st.session_state["last_snap"] = snap
    except Exception as e:
        snap = st.session_state.get("last_snap")
        st.warning(f"Refresh failed ({type(e).__name__}: {e}); showing the last good data.")
        if snap is None:
            return

    s = snap["standings"].copy()
    games = snap["games"]
    n_in = len({frozenset((t, g["opponent"])) for t, g in games.items() if g["state"] == "in"})
    st.caption(f"Updated {snap['fetched_central']} · {n_in} live · clock: {snap['clock_source']}")
    if snap.get("clock_estimated") and n_in:
        why = "; ".join(f"{name}: {result}" for name, result in snap.get("clock_attempts", []))
        how = "from kickoff times (accurate to roughly ±10% of a game)" if "kickoff" in snap["clock_source"] else "as half over"
        st.warning(f"The live game clock can't be reached from this server, so games in progress are estimated {how}. "
                   f"Probabilities are approximate. Details: {why or 'no source answered'}")
    if age is not None and age > REFRESH_STALE_MINUTES:
        st.warning(f"The model projections are {age / 60:.1f} hours old. They refresh once a day at about 11 AM Central, so today's refresh may have "
                   f"failed. Live scores are current.")

    # starters put in after the last projection refresh have no model projection yet
    missing = sorted({(r["player_id"], r["player"]) for d in snap["details"].values() for _, r in d.iterrows() if r["flag"] == "NOT IN EXPORT"})
    if missing:
        st.info(f"{len(missing)} starter(s) were added since the last projection refresh and use the average starter projection until the next "
                f"daily refresh (about 11 AM Central): {', '.join(pid for pid, _ in missing)}")

    s["rank_now"] = s["current"].rank(ascending=False, method="min").astype(int)
    s["rank_tied"] = s.groupby("rank_now")["rank_now"].transform("size") > 1
    cols_, asc = SORTS[sort_by]
    s = s.sort_values(cols_, ascending=asc).reset_index(drop=True)

    if show_banner:
        if my_team == "-":
            st.markdown(live_cards.banner_prompt_html(), unsafe_allow_html=True)
        else:
            lines = gl.score_lines(s, snap["k"], list(s.loc[s["immune"], "owner"]), n_sims, owner=my_team)       # depends on which team you are
            banner = live_cards.banner_html(lines)
            st.markdown(banner or live_cards.banner_prompt_html(), unsafe_allow_html=True)

    tab_stand, tab_detail, tab_games, tab_trends = st.tabs(["Standings", "Team detail", "NFL games", "Trends"])

    with tab_stand:
        if view == "Cards":
            st.caption("Left edge: 🔴 in an elimination spot (the teams most likely to be cut) · 🟠 5%+ chance of elimination · 🟢 under 5% · dark green 10%+ chance of first place. "
                       "🛡 Immune teams are blue on top; below it they're coloured by their chance of finishing in a cut spot, as if they weren't immune.")
            st.markdown(live_cards.cards_html(s, snap["k"], my_team, details=snap["details"]), unsafe_allow_html=True)
            outcome_table(snap)
        else:
            t = s.copy()
            t["team"] = [("★ " if o == my_team else "") + ("🛡 " if imm else "") + o for o, imm in zip(t["owner"], t["immune"])]
            t["status"] = ["LOCKED" if lk else ("immune" if imm else "") for lk, imm in zip(t["locked"], t["immune"])]
            t["done"] = t["progress"] * 100
            for c in ("p_in_elim_spot", "p_first", "p_title"):
                t[c] = t[c] * 100
            pct = st.column_config.ProgressColumn
            cols = {
                "rank_now": st.column_config.NumberColumn("Rank now", format="%d", help="Rank by points so far"),
                "team": "Team",
                "current": st.column_config.NumberColumn("Points", format="%.1f"),
                "expected_final": st.column_config.NumberColumn("Projected final", format="%.1f"),
                "sd_remaining": st.column_config.NumberColumn("± (1 sd)", format="%.1f", help="Uncertainty in the points still to come"),
                "done": pct("Game time done", format="%.0f%%", min_value=0, max_value=100, help="Average share of the starters' games already played"),
                "p_in_elim_spot": pct("Finish in elim spot", format="%.1f%%", min_value=0, max_value=100,
                                      help="Chance of finishing among this week's cut spots. For a non-immune team this is the same as its elimination chance; "
                                           "for an immune team this is its chance of losing immunity (and, if that cascades past it, the actual cut still lands on the next non-immune team down)."),
                "p_first": pct("P(first)", format="%.1f%%", min_value=0, max_value=100),
                "p_title": pct("P(title)", format="%.1f%%", min_value=0, max_value=100, help="Chance of winning the league: this week's live odds of each outcome x the rest-of-season title odds in it"),
                "status": "Status",
            }
            show = ["rank_now", "team", "current", "expected_final", "sd_remaining", "done", "p_in_elim_spot", "p_first"] \
                + (["p_title"] if t["p_title"].notna().any() else []) + ["status"]
            st.dataframe(t[show], hide_index=True, width="stretch", column_config={c: cols[c] for c in show}, height=min(880, 40 + 35 * len(t)))

    with tab_detail:
        options = list(s["owner"])
        default = options.index(my_team) if my_team in options else 0
        who = st.selectbox("Team", options, index=default, key="detail_team")
        rid = int(s.loc[s["owner"] == who, "roster_id"].iloc[0])
        d = snap["details"][rid].copy()
        d["fraction_left"] = d["fraction_left"] * 100
        compact = pd.DataFrame({"Player": d["player"] + " (" + d["pos"] + ")", "Pts": d["pts_so_far"], "Exp. final": d["expected_final"], "Game": d["game"]})
        st.dataframe(compact, hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(c, format="%.1f") for c in ("Pts", "Exp. final")})
        for note in d.loc[d["player"].str.endswith("*"), "flag"]:
            st.caption(note.replace("*", "\\*", 1))
        _, stacks = gl.team_stack_covariance(snap["details"][rid], snap.get("variance_model", gl.DEFAULT_VARIANCE_MODEL))
        if stacks:
            tr = s.loc[s["owner"] == who].iloc[0]
            names = ", ".join(f"{q} + {r}" for q, r, _, _ in stacks).replace("*", "\\*")
            st.caption(f"Same-team stack{'s' if len(stacks) > 1 else ''}: {names}. A QB and his teammates tend to score together, so this team's ± is "
                       f"{tr['sd_remaining']:.1f} instead of {tr['sd_independent']:.1f}.")
        with st.expander("All columns"):
            full = d.rename(columns={"player": "Player", "pos": "Pos", "nfl_team": "Team", "game": "Game", "pts_so_far": "Pts", "fraction_left": "% left",
                                     "projection": "Full-game proj", "expected_remaining": "Proj remaining", "expected_final": "Expected final", "flag": "Flag",
                                     "source": "Source", "model_projection": "Model", "sleeper_projection": "Sleeper", "return_pts": "Return pts",
                                     "sleeper_plus_returns": "Sleeper + ret", "sd_game": "Player sd (full game)"})
            st.dataframe(full[["Player", "Pos", "Team", "Game", "Pts", "% left", "Full-game proj", "Source", "Model", "Sleeper", "Return pts", "Sleeper + ret", "Proj remaining", "Expected final", "Player sd (full game)", "Flag"]],
                         hide_index=True, width="stretch",
                         column_config={c: st.column_config.NumberColumn(c, format="%.1f") for c in ("Pts", "% left", "Full-game proj", "Model", "Sleeper", "Return pts", "Sleeper + ret", "Proj remaining", "Expected final", "Player sd (full game)")})

    with tab_games:
        seen, rows = set(), []
        for t_, g in games.items():
            key = frozenset((t_, g["opponent"]))
            if key in seen:
                continue
            seen.add(key)
            away, home = (g["opponent"], t_) if g["home"] else (t_, g["opponent"])
            sc = f"{g['opp_score'] if g['home'] else g['score']}-{g['score'] if g['home'] else g['opp_score']}" if g["score"] is not None else ""
            rows.append({"Game": f"{away} @ {home}", "Status": g["detail"], "Score": sc, "_o": {"in": 0, "pre": 1, "post": 2}[g["state"]], "_k": g["kickoff"] or ""})
        gdf = pd.DataFrame(rows).sort_values(["_o", "_k"]).drop(columns=["_o", "_k"])
        st.dataframe(gdf, hide_index=True, width="stretch", height=min(700, 40 + 35 * len(gdf)))

    with tab_trends:
        hist = gh.load_history(int(season), int(week))
        if hist.empty:
            st.info("No live-game history for this week yet. The server records the odds every ~30 seconds while an NFL game is in "
                    "progress, so this fills in once the first game kicks off.")
            st.caption(recorder_status_text())
        else:
            all_teams = sorted(hist["owner"].unique(), key=str.lower)
            latest = hist[hist["epoch"] == hist["epoch"].max()].set_index("owner")
            breaks = gh.find_breaks(hist)

            # picking (or changing) My team adds it to every already-customized chart selection, on top of whatever teams were already chosen
            if my_team in all_teams and st.session_state.get("trend_my_team_seen") != my_team:
                for metric in ("p_eliminated", "p_in_elim_spot", "p_first"):
                    key = f"trend_teams_{metric}"
                    if key in st.session_state and my_team not in st.session_state[key]:
                        st.session_state[key] = st.session_state[key] + [my_team]
                st.session_state["trend_my_team_seen"] = my_team

            for metric in ("p_eliminated", "p_in_elim_spot", "p_first"):
                title, blurb = live_charts.TITLES[metric]
                st.markdown(f"**{title}**")
                st.caption(blurb)
                ranked = [t for t in latest[metric].sort_values(ascending=False).index if t in all_teams]
                if my_team in all_teams:
                    default = [my_team] + [t for t in ranked if t != my_team][:4]
                else:
                    default = ranked[:5]
                chosen = st.multiselect("Teams to plot", all_teams, default=default, key=f"trend_teams_{metric}")
                if not chosen:
                    st.info("Pick at least one team above.")
                else:
                    show_chart(live_charts.trend_chart(gh.plot_frame(hist, chosen, metric), breaks))
            first, last = hist["epoch"].min(), hist["epoch"].max()
            st.caption(f"Time only runs while an NFL game is on (dotted lines mark breaks, labelled with when play resumed, in Central time). "
                       f"{hist['live_seconds'].max() / 3600:.1f} live hours recorded, {gl.format_central(first, seconds=False, day=True)} to "
                       f"{gl.format_central(last, seconds=False, day=True)}. Uses the shared immune-team / cut settings. "
                       f"History restarts if the server restarts. {recorder_status_text()}")


live_panel()

with st.expander("How this works"):
    st.markdown("**Projected final** = points so far + (fraction of each starter's game still to play × his projection). "
                "There are three projections (sidebar → Projection; the default is set in live_config.json): the **Model**, **Sleeper**'s own "
                "(scored with this league's rules), and **Sleeper + return points** — Sleeper's number with its own return yardage taken out "
                "plus a model of the return points (return yards and return touchdowns) a player will score, from his return yards per game so far "
                "this season and the week. A returner Sleeper doesn't project counts as 0 + his predicted return points. If Sleeper has no projection "
                "for any other starter (a doubtful role or injury), a starred name (*) means 'Sleeper + return points' assumes he is unavailable and "
                "refills his slot from the bench (players can shift between slots such as FLEX / SUPER_FLEX; the team's other starters stay in and "
                "players whose games have started stay put). "
                "Team detail → All columns shows every player's number under each. "
                "A defense that's mid-game is held at its current score. **±** is the uncertainty in the points still to come: a player's uncertainty grows with his projection, a QB moves together with his own WR / TE / RB teammates in the same lineup, and it all shrinks as games finish. "
                "The banner is for **★ My team**: its **safe scores** beat the elimination cut line (the k-th lowest score among the other teams that can be cut) in 50% and 95% of simulations, "
                "and its **winning score** is 0.1 above the best other team's score in the median simulation, so it beats every other team half the time. "
                "An immune team's safe scores are the scores that keep its immunity (finishing above the team that would be cut). Hide the banner in Settings. "
                "**Finish in elim spot** = chance of finishing among this week's cut spots. For a non-immune team that's its elimination chance; for an immune team it's the chance it loses "
                "immunity -- and if two immune teams both land in cut spots, the actual cuts cascade down to the next non-immune teams below them, so e.g. in a 2-cut week a non-immune team in "
                "last with two immune teams 2nd/3rd-to-last means both immune teams lose immunity AND the non-immune team 4th-to-last is the second real cut. **First** = chance of the week's highest score. "
                "**Title** (late season) = chance of winning the league: every way this week can end (who's cut, who earns immunity, who keeps one) has its own "
                "rest-of-season title odds from the season simulator, and the bar adds them up weighted by how likely each ending is in this page's simulations of the week. "
                "Ties in points are shown as T-ranks.")
