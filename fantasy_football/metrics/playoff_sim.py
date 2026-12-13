"""Playoff probability via Monte Carlo simulation (>=10,000 trials per
the spec). Pure/DB-free like the rest of metrics/ - dashboard_data.py
does the DB reads that feed this.

Model: each remaining regular-season game's score is sampled
Normal(expected_score, team's own weekly stdev). A team's STDEV is
FROZEN at its current real value for an entire trial - both its
remaining regular-season games and, if it reaches the playoffs, its
playoff games (a team's own week-to-week volatility is a far more
stable property than its mean scoring level - the one simplifying
assumption left here, stated rather than silently baked in).

expected_score has TWO different sources depending on whether a live
Roster-Strength shrinkage_prior is available (see simulate_season()'s
own docstring for the full story):
- PRIMARY path (shrinkage_prior given - true for every normal in-season
  call once this week's rosters/projections are captured): expected_
  score is the (early-season-dampened, see dampen_prior_spread) Roster
  Strength prior, held FIXED for the whole simulated season - it never
  shifts toward a team's own emerging real-then-simulated record
  (redesigned 2026-09-22, user: "it's the current roster strength that
  impacts odds of winning the next game. Not your historical
  performance"). Real record to date still counts in full toward final
  standings (matchup_wins/losses/points_for), just not toward how
  future games get PROJECTED. The CURRENT (in-progress) week alone also
  gets a small nudge from a real live optimal-lineup projection, if
  given (current_week_live_projection).
- FALLBACK path (shrinkage_prior not given - rare, e.g. very early in a
  new week before rosters are captured): the RAW expected_score for the
  nearest remaining week = 60% season PPG + 40% last-3-week PPG (the
  same formula, and the same win_probability.expected_score()/MIN_STDEV,
  as the Matchups page's single-game win probability), shrunk toward a
  flat league average via shrink_expected_score() - and that shrinkage
  IS recomputed every remaining week using that trial's own running
  (real-then-simulated) season-to-date average, so a real early-season
  outlier's drag on later weeks fades like real accumulating evidence
  would (fixed 2026-09-16 - see simulate_season()'s own docstring for
  the real case that motivated it). This path only matters when no
  team-differentiated prior exists to anchor to at all.

Early-season shrinkage: the raw expected_score above is blended toward
the LEAGUE-WIDE average PPG, weighted by how many real games a team has
played (games_played / (games_played + SHRINKAGE_GAMES) of weight on the
team's own number) - see shrink_expected_score(). Without this, a single
week-1 fluke (one team scores 40+ points more than the field, purely by
matchup luck) got treated as a fully-earned, permanent skill gap: with
zero regression to the mean and a too-tight stdev floor (see MIN_STDEV's
own docstring), that team would show as a near-lock for the championship
after ONE real game (confirmed live 2026-09-15 - a team sat at 97.4%
after week 1). SHRINKAGE_GAMES=8 was calibrated, not guessed: swept K
across this league's 10 real completed seasons (2015-2024), measuring
RMSE between a shrunk projection (using only the first W games) and each
team's ACTUAL rest-of-season PPG, for every team/season/W. K=8 sits at
the RMSE knee (11.79 vs. 14.99 for no shrinkage at all, vs. 11.41-11.39
for K=10-15 - most of the benefit, without discarding real signal a team
has already shown).

Seeding: this league is single-division (see PROJECT_BRIEF), so seeding
is a flat sort by combined win pct (matchup + median-scoring bonus wins
when active, matching metrics_weekly.actual_win_pct's own formula) then
total points scored - this league's real `playoff_seed_tie_rule`
(`TOTAL_POINTS_SCORED`, confirmed live 2026-09-13). Verified by
reproducing the real seed order for 10 completed seasons (2015-2024)
from the same two-key sort used here.

Playoff bracket: HARDCODED to this league's real 6-team/top-2-bye
format (every season 2015-present) - seed1 plays the winner of seed4 vs
seed5, seed2 plays the winner of seed3 vs seed6, seed3-6 do NOT get
reseeded after round 1. This exact fixed (non-reseeding) shape was
confirmed by walking all 10 completed seasons' real bracket results,
including 4 seasons where a lower seed upset a higher seed in round 1
(2017, 2019, 2020, 2023) - in every one of those, the upsetting team
still played the SAME seed (1 or 2) the un-upset bracket would have
predicted, not a re-ranked opponent. Per the spec's "if unsupported,
document the limitation, don't guess" instruction: only
playoff_team_count == 6 is supported; anything else raises rather than
inventing an unverified bracket shape (this league has never used any
other playoff_team_count, so this isn't expected to bite in practice).
"""
from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd

from .win_probability import MIN_STDEV, expected_score

DEFAULT_N_SIMS = 10_000
SUPPORTED_PLAYOFF_TEAM_COUNT = 6
SHRINKAGE_GAMES = 8  # see module docstring's "Early-season shrinkage" - calibrated via RMSE sweep, not guessed

# How much the current week's real live optimal-lineup projection
# nudges that one week's expected score, on top of the normal Roster-
# Strength-driven estimate - see simulate_season()'s current_week_live_
# projection docstring. User, 2026-09-22: "I still want roster strength
# to be the primary indicator. I trust the fantasypros rankings a lot.
# This weeks projected score should only slightly impact playoff odds" -
# deliberately small and NOT the RMSE-calibrated SHRINKAGE_GAMES-style
# constant elsewhere in this module, since there's no real historical
# backtest to calibrate a "correct" value against (this signal didn't
# exist before 2026-09-22) - a small, clearly-documented, easily-
# adjustable fraction instead of a false-precision derived number.
CURRENT_WEEK_LIVE_WEIGHT = 0.15

TEAM_STATE_COLUMNS = [
    "team_pk", "season_ppg", "last3_ppg", "score_stdev",
    "matchup_wins", "matchup_losses", "matchup_ties",
    "median_wins", "median_losses", "median_ties", "points_for",
]


def compute_score_stdev(scores_df: pd.DataFrame) -> pd.DataFrame:
    """scores_df: week, team_pk, score for every completed regular-season
    week so far. Returns team_pk, score_stdev - each team's own sample
    stdev (ddof=1), floored at MIN_STDEV (same floor as the Matchups
    page's win probability) since a team with 0-1 real games has no
    meaningful sample variance yet and would otherwise make the
    simulation falsely overconfident (near-deterministic outcomes from
    a single early-season data point)."""
    if scores_df.empty:
        return pd.DataFrame(columns=["team_pk", "score_stdev"])
    stdev = scores_df.groupby("team_pk")["score"].std(ddof=1).fillna(0.0).clip(lower=MIN_STDEV)
    return stdev.reset_index().rename(columns={"score": "score_stdev"})


def shrink_expected_score(
    raw_expected_score: np.ndarray, games_played: np.ndarray, prior_score: float | np.ndarray,
    shrinkage_games: float = SHRINKAGE_GAMES,
) -> np.ndarray:
    """Blends each team's raw expected_score toward `prior_score`,
    weighted by games_played/(games_played + shrinkage_games) - a
    standard small-sample shrinkage estimator (see module docstring's
    "Early-season shrinkage"). At games_played=0 this returns exactly
    prior_score (no real data yet); as games_played grows, it converges
    toward the team's own raw_expected_score. prior_score is usually the
    flat league-wide average season_ppg (a single float, broadcast to
    every team), but simulate_season()'s shrinkage_prior lets a caller
    pass a per-team array instead - e.g. each team's current Roster
    Strength remapped to real points, a more informative prior than a
    flat average (see simulate_season()'s own docstring)."""
    weight = games_played / (games_played + shrinkage_games)
    return weight * raw_expected_score + (1 - weight) * prior_score


def dampen_prior_spread(
    prior: np.ndarray, games_played: np.ndarray, shrinkage_games: float = SHRINKAGE_GAMES
) -> np.ndarray:
    """Shrinks a TEAM-DIFFERENTIATED prior (e.g. Roster Strength in
    points) toward the flat LEAGUE AVERAGE of that same prior, using the
    identical games_played/(games_played+shrinkage_games) curve that
    already governs how much a team's own raw_expected_score is trusted
    over its prior in shrink_expected_score(). At games_played=0 this
    returns the flat average for every team (zero spread); it converges
    to the full, undampened prior as games_played grows.

    BUG fixed 2026-09-22 (user: "I don't think there is enough
    variability factored in week to week. No one should have 30+%
    chance at the championship this early on"). Root cause: SHRINKAGE_
    GAMES=8 was calibrated (RMSE sweep, see module docstring) for
    blending a team's own raw number toward a FLAT prior - back then the
    prior was identical for every team, so the weight given to "prior"
    never created any SPREAD between teams; only each team's own
    (shrunk) raw number did. Once simulate_season() started accepting a
    TEAM-DIFFERENTIATED shrinkage_prior (Roster Strength in points,
    2026-09-16), that same 8-game curve started controlling something it
    was never calibrated for: how much of the PRIOR's own team-to-team
    spread bleeds into the simulation. At 2 real games played, the
    curve's ~80% weight on "prior" was injecting ~80% of Roster
    Strength's full spread into every one of the 12 remaining simulated
    weeks - reproduced live: the real top team's championship_pct was
    33% with the Roster Strength prior active vs. 19% for the exact same
    real data run through the OLD flat-average-only prior (same rng
    seed) - a ~1.8x inflation directly attributable to this gap, not
    real signal. Dampening the prior's OWN spread on this same curve
    means "how confident are we in ANY differentiating signal" (a
    team's own results AND Roster Strength's implied gap) grows together
    from real evidence, rather than the prior's spread landing at nearly
    full strength from the very first simulated week. Deliberately reuses
    `games_played` (not a separate ramp constant) so playoff_odds_
    snapshots.compute_week0_snapshot_rows()'s Week-0 override
    (WEEK0_TRUST_GAMES=45, simulating BEFORE any real games exist)
    keeps working exactly as designed - Week 0 explicitly wants full
    trust in the Roster-Strength-implied preseason spread, and this
    dampens on the SAME overridden games_played that already gates the
    raw_expected_score blend for that case."""
    league_avg = float(np.mean(prior))
    weight = games_played / (games_played + shrinkage_games)
    return league_avg + weight * (prior - league_avg)


def rank_teams(team_ids: list, win_pct: dict, points_for: dict) -> list:
    """Seed order (best to worst) - win pct desc, then total points
    scored desc (this league's real playoff_seed_tie_rule)."""
    return sorted(team_ids, key=lambda t: (-win_pct[t], -points_for[t]))


def simulate_bracket_once(seed_order: list, score_sampler: Callable[[object], float]):
    """Plays out one trial of the fixed 6-team/top-2-bye bracket (see
    module docstring for why it's fixed, not reseeded) given a
    score_sampler(team_id) -> float callable (a fresh sampled score each
    time it's called - deterministic for tests, random for real sims).
    Returns the champion's team id."""
    seed1, seed2, seed3, seed4, seed5, seed6 = seed_order[:6]
    r1_a_winner = seed3 if score_sampler(seed3) > score_sampler(seed6) else seed6  # 3 vs 6
    r1_b_winner = seed4 if score_sampler(seed4) > score_sampler(seed5) else seed5  # 4 vs 5
    semi_a_winner = seed1 if score_sampler(seed1) > score_sampler(r1_b_winner) else r1_b_winner
    semi_b_winner = seed2 if score_sampler(seed2) > score_sampler(r1_a_winner) else r1_a_winner
    return semi_a_winner if score_sampler(semi_a_winner) > score_sampler(semi_b_winner) else semi_b_winner


def simulate_season(
    team_state: pd.DataFrame,
    remaining_matchups: pd.DataFrame,
    median_scoring: bool,
    reg_season_count: int,
    playoff_team_count: int = SUPPORTED_PLAYOFF_TEAM_COUNT,
    n_sims: int = DEFAULT_N_SIMS,
    rng: np.random.Generator | None = None,
    shrinkage_games_played: np.ndarray | None = None,
    shrinkage_prior: np.ndarray | None = None,
    current_week_live_projection: np.ndarray | None = None,
) -> pd.DataFrame:
    """team_state columns: see TEAM_STATE_COLUMNS - one row per team, all
    REAL cumulative values as of right now (season_ppg/last3_ppg/points_for/
    matchup+median records through the last completed week; score_stdev
    from compute_score_stdev()).
    remaining_matchups columns: week, home_team_pk, away_team_pk - every
    not-yet-completed regular-season matchup (includes an in-progress
    current week, simulated like any other remaining game rather than
    blending in a partial live score - a deliberate v1 simplification).

    shrinkage_games_played: optional override for the "how many real
    games of evidence do we have" signal that ONLY the early-season
    shrinkage step (shrink_expected_score) uses - defaults to the real
    matchup record (matchup_wins+losses+ties) when not given, which is
    correct for every normal in-season call. Exists for
    playoff_odds_snapshots.compute_week0_snapshot_rows()'s "Week 0"
    snapshot, where team_state's real matchup record is genuinely 0-0-0
    (no games played) but season_ppg/last3_ppg already carry real signal
    (each team's optimal Week-1 lineup's ESPN pregame projection) that
    the normal games_played=0 -> "no data yet, use the league average"
    shrinkage rule would otherwise completely discard - see that
    function's own docstring for the RMSE calibration behind the value
    it passes here.

    shrinkage_prior: optional per-team Roster Strength (in points) that,
    when given, becomes the PERMANENT driver of every remaining week's
    expected_score for the whole simulated season - not just an early-
    season prior that fades as a team's own real-then-simulated record
    accumulates. Defaults to None (the flat-league-average/shrink-toward-
    own-record fallback behavior, unchanged - every normal in-season
    call before 2026-09-16). User, 2026-09-16: "Playoff odds should be
    using roster strength in its simulation for future weeks though. A
    higher roster strength for future matchups would indicate a higher
    % chance of winning that matchup" - then, 2026-09-22, after
    confirming the mechanism didn't yet match this intent: "I don't want
    roster strength to fade in importance... it's the current roster
    strength that impacts odds of winning the next game. Not your
    historical performance." A team's real record to date (matchup_wins/
    losses/points_for) still counts in full toward final standings -
    this only changes what PROJECTS each remaining week's score, not how
    real+simulated results get tallied. Must be the same shape as
    shrinkage_games_played/team_state (one value per team_pk, in
    team_state's row order) if given. Its team-to-team SPREAD is itself
    dampened toward the flat average early in the season before use (see
    dampen_prior_spread()) - fixes a real over-concentration bug this
    otherwise caused (2026-09-22) - but that dampening is based on real
    games_played AS OF SIMULATION TIME (fixed, not re-ramped within a
    trial's hypothetical future), consistent with the prior staying
    fixed for the whole season once established.

    current_week_live_projection: optional per-team OPTIMAL-lineup real
    point projection for the CURRENT in-progress week (e.g. dashboard_
    data's metric_loaders.load_optimal_lineup_points() - the same
    optimal-lineup-respecting-eligible-slots real ESPN per-player
    projection Roster Strength itself uses as its points scale, see
    roster_strength_to_points()) - same shape as shrinkage_prior. Added
    2026-09-22 (user: "How much are you factoring in this weeks
    projected score? Or are you just using the roster strength to proxy
    as projected score?" - the honest answer before this was "roster
    strength, diluted": the in-progress week was simulated through the
    exact same season-average-blended-with-a-dampened-Roster-Strength-
    prior mechanism as a distant future week).

    Deliberately a MINOR blend, not a replacement (same user, immediate
    follow-up: "I still want roster strength to be the primary
    indicator. I trust the fantasypros rankings a lot. This weeks
    projected score should only slightly impact playoff odds") - see
    CURRENT_WEEK_LIVE_WEIGHT. When given, the first remaining week's
    week_expected is (1-CURRENT_WEEK_LIVE_WEIGHT) * the normal shrink_
    expected_score()/dampened-Roster-Strength-prior estimate +
    CURRENT_WEEK_LIVE_WEIGHT * this real number - Roster Strength/
    FantasyPros still drive the large majority of even the current
    week's estimate, this just nudges it with real, this-week-specific
    information (an actual bye/injury already visible in this week's
    real per-player projections) that a season-long roster-quality
    signal structurally can't see. Every week after the first still goes
    through the unmodified shrink_expected_score()/dampened-prior
    mechanism, since no live per-player projection exists yet for a week
    ESPN hasn't opened. Using the OPTIMAL lineup (not each team's actual,
    possibly-suboptimal set lineup) means a starter on bye or injured
    (0-point real projection) is correctly modeled as swapped for their
    best real bench replacement, same as Roster Strength's own
    methodology - not silently counted as a zero. Not blending in each
    team's already-scored partial points this week remains a deliberate,
    separate v1 simplification (unchanged).

    Returns team_pk, playoff_pct, bye_pct, seed1_pct, championship_pct.
    """
    if playoff_team_count != SUPPORTED_PLAYOFF_TEAM_COUNT:
        raise NotImplementedError(
            f"Playoff bracket structure is only verified for a "
            f"{SUPPORTED_PLAYOFF_TEAM_COUNT}-team/top-2-bye format (this league's format every "
            f"season since 2015) - got playoff_team_count={playoff_team_count}. Not simulating "
            f"rather than guessing at an unverified bracket shape."
        )
    if team_state.empty:
        return pd.DataFrame(columns=["team_pk", "playoff_pct", "bye_pct", "seed1_pct", "championship_pct"])

    rng = rng if rng is not None else np.random.default_rng()
    team_pks = team_state["team_pk"].tolist()
    n_teams = len(team_pks)
    pos = {pk: i for i, pk in enumerate(team_pks)}

    raw_expected = expected_score(team_state["season_ppg"].to_numpy(), team_state["last3_ppg"].to_numpy())
    real_games_played = (
        team_state["matchup_wins"] + team_state["matchup_losses"] + team_state["matchup_ties"]
    ).to_numpy(dtype=float)
    if shrinkage_games_played is not None:
        games_played = np.asarray(shrinkage_games_played, dtype=float)
    else:
        games_played = real_games_played
    if shrinkage_prior is not None:
        # Dampened toward the flat league average early in the season
        # (see dampen_prior_spread's docstring) before reshaping to
        # (n_teams, 1) so it broadcasts against the (n_teams, n_sims)
        # arrays the per-week shrinkage below now uses.
        dampened_prior = dampen_prior_spread(np.asarray(shrinkage_prior, dtype=float), games_played)
        prior = dampened_prior[:, None]
    else:
        prior = float(team_state["season_ppg"].mean())
    stdev = team_state["score_stdev"].to_numpy()

    matchup_wins = np.tile(team_state["matchup_wins"].to_numpy(dtype=float)[:, None], n_sims)
    matchup_losses = np.tile(team_state["matchup_losses"].to_numpy(dtype=float)[:, None], n_sims)
    matchup_ties = team_state["matchup_ties"].to_numpy(dtype=float)[:, None]
    median_wins = np.tile(team_state["median_wins"].to_numpy(dtype=float)[:, None], n_sims)
    median_losses = np.tile(team_state["median_losses"].to_numpy(dtype=float)[:, None], n_sims)
    median_ties = team_state["median_ties"].to_numpy(dtype=float)[:, None]
    points_for = np.tile(team_state["points_for"].to_numpy(dtype=float)[:, None], n_sims)

    # Running per-trial state, used only by the NO-shrinkage_prior
    # fallback path below (shrink_expected_score() blending toward a
    # flat league average) - starts at each team's real season-to-date
    # average, then evolves week by week as THAT TRIAL's own simulated
    # scores come in, so the team's own (real-then-simulated) average is
    # trusted more with each passing week, same as it would in reality.
    # This is DELIBERATELY NOT how the primary, Roster-Strength-driven
    # path below works - see that path's own comment just below for why
    # (2026-09-22 redesign). Prior to that redesign this same evolving-
    # trust mechanism drove the Roster-Strength path too; the underlying
    # "trust real evidence more as a trial's hypothetical season plays
    # out" fix (2026-09-16, a bad Week 1 shouldn't stay discounted at the
    # same rate through Week 14) is preserved intact for the fallback
    # path, just no longer reachable when a real Roster-Strength prior
    # exists (the normal case).
    #
    # sim_games_played (the shrinkage WEIGHT's games_played) and
    # sim_avg_games_played (the running-average DENOMINATOR) are tracked
    # separately and can diverge: shrinkage_games_played lets a caller
    # override the trust level itself (e.g. playoff_odds_snapshots'
    # Week-0 snapshot treats a real 0-0-0 record as if it were
    # WEEK0_TRUST_GAMES=45 games of evidence, to stop early-season
    # shrinkage discarding real Roster-Strength signal) - but points_for
    # at that point is genuinely real-games_played=0's worth of real
    # points (0.0), not 45's worth, so dividing simulated points_for by
    # the OVERRIDDEN games_played would silently produce a near-zero
    # "running average" (a real bug, caught immediately after shipping:
    # a synthetic 45-game trust level applied as a real per-game-count
    # denominator collapsed Week 0's carefully-computed Roster-Strength
    # spread right back to ~flat odds). sim_avg_games_played always
    # starts at the REAL actual game count, regardless of any override.
    sim_games_played = np.tile(games_played[:, None], n_sims).astype(float)
    sim_avg_games_played = np.tile(real_games_played[:, None], n_sims).astype(float)
    sim_points_for = np.tile(team_state["points_for"].to_numpy(dtype=float)[:, None], n_sims)

    # PRIMARY path (shrinkage_prior given - true for every normal in-
    # season call once this week's rosters/projections are captured):
    # every remaining week's expected score is FIXED at the (early-
    # season-dampened, see dampen_prior_spread) Roster Strength prior for
    # the WHOLE simulated season - it never shifts toward a team's own
    # emerging (real-then-simulated) record as more weeks get simulated.
    # User, 2026-09-22: "I don't want roster strength to fade in
    # importance. The playoff simulation should use roster strength +
    # projected score to simulate the rest of the weeks. Then add in
    # record to date and you get full season expected results. But it's
    # the current roster strength that impacts odds of winning the next
    # game. Not your historical performance." Real record to date still
    # counts in full - matchup_wins/losses/points_for above all start
    # from team_state's REAL values and accumulate every simulated
    # week's outcome exactly as before (see the loop below); this only
    # changes what DRIVES each remaining week's simulated score, not how
    # real+simulated results get tallied into final standings.
    #
    # FALLBACK path (shrinkage_prior not given - rare: e.g. very early in
    # a new week before this week's rosters/projections have been
    # captured yet) keeps the ORIGINAL behavior: shrink_expected_score()
    # blending toward a flat league-average prior, trusting a team's own
    # (real-then-simulated) running average more as games accumulate -
    # there's no team-differentiated prior to anchor to in this case, so
    # some real-evidence-based signal has to drive the estimate.
    if shrinkage_prior is not None:
        base_week_expected = np.tile(dampened_prior[:, None], n_sims)
    else:
        base_week_expected = shrink_expected_score(raw_expected[:, None], sim_games_played, prior)

    # (n_teams, n_sims) throughout, even before any remaining-week loop
    # iteration runs, so it's always a valid, correctly-shaped "current
    # expected score" for playoff-bracket sampling below - both when
    # regular-season games remain (updated each iteration) and when none
    # do (e.g. simulating the playoffs alone after the real regular
    # season already finished).
    week_expected = base_week_expected
    if current_week_live_projection is not None:
        # A small NUDGE toward a real live number for the FIRST
        # remaining (in-progress) week only - see this function's
        # docstring. Roster Strength/the normal estimate above still
        # drives the large majority of week 1's own expected score;
        # every later, genuinely-future week is untouched.
        live = np.asarray(current_week_live_projection, dtype=float)[:, None]
        week_expected = (1 - CURRENT_WEEK_LIVE_WEIGHT) * week_expected + CURRENT_WEEK_LIVE_WEIGHT * live
    first_remaining_week = True

    for week in sorted(remaining_matchups["week"].unique()):
        if not first_remaining_week:
            if shrinkage_prior is not None:
                week_expected = base_week_expected  # Roster Strength stays the anchor all season - never fades
            else:
                running_season_ppg = sim_points_for / sim_avg_games_played
                week_expected = shrink_expected_score(running_season_ppg, sim_games_played, prior)
        first_remaining_week = False

        week_scores = rng.normal(loc=week_expected, scale=stdev[:, None], size=(n_teams, n_sims))
        week_scores = np.clip(week_scores, 0, None)
        points_for += week_scores
        sim_points_for += week_scores
        sim_games_played += 1
        sim_avg_games_played += 1

        if median_scoring:
            week_median = np.median(week_scores, axis=0)
            median_wins += week_scores > week_median[None, :]
            median_losses += week_scores < week_median[None, :]

        for row in remaining_matchups.loc[remaining_matchups["week"] == week].itertuples():
            hi, ai = pos[row.home_team_pk], pos[row.away_team_pk]
            home_win = week_scores[hi] > week_scores[ai]
            matchup_wins[hi] += home_win
            matchup_losses[hi] += ~home_win
            matchup_wins[ai] += ~home_win
            matchup_losses[ai] += home_win

    matchup_win_equiv = matchup_wins + 0.5 * matchup_ties
    if median_scoring:
        combined_win_equiv = matchup_win_equiv + median_wins + 0.5 * median_ties
        win_pct = combined_win_equiv / (reg_season_count * 2)
    else:
        win_pct = matchup_win_equiv / reg_season_count

    playoff_count = np.zeros(n_teams, dtype=int)
    bye_count = np.zeros(n_teams, dtype=int)
    seed1_count = np.zeros(n_teams, dtype=int)
    championship_count = np.zeros(n_teams, dtype=int)

    for s in range(n_sims):
        win_pct_s = {i: win_pct[i, s] for i in range(n_teams)}
        points_for_s = {i: points_for[i, s] for i in range(n_teams)}
        seed_order = rank_teams(list(range(n_teams)), win_pct_s, points_for_s)

        for rank, team_i in enumerate(seed_order[:playoff_team_count]):
            playoff_count[team_i] += 1
            if rank < 2:
                bye_count[team_i] += 1
            if rank == 0:
                seed1_count[team_i] += 1

        def sample_playoff_score(team_i: int) -> float:
            # week_expected here is each team's expected score for the
            # week AFTER the real regular season's last simulated week -
            # i.e. this trial's own fully-evolved end-of-season estimate,
            # not a single frozen value shared across every trial.
            return max(0.0, rng.normal(week_expected[team_i, s], stdev[team_i]))

        champion_i = simulate_bracket_once(seed_order, sample_playoff_score)
        championship_count[champion_i] += 1

    return pd.DataFrame(
        {
            "team_pk": team_pks,
            "playoff_pct": playoff_count / n_sims,
            "bye_pct": bye_count / n_sims,
            "seed1_pct": seed1_count / n_sims,
            "championship_pct": championship_count / n_sims,
        }
    )


def simulate_pf_race(
    team_state: pd.DataFrame,
    remaining_matchups: pd.DataFrame,
    n_sims: int = DEFAULT_N_SIMS,
    rng: np.random.Generator | None = None,
    shrinkage_games_played: np.ndarray | None = None,
    shrinkage_prior: np.ndarray | None = None,
    current_week_live_projection: np.ndarray | None = None,
) -> pd.DataFrame:
    """Sibling to simulate_season() for a single question that function
    doesn't answer: who ends the REGULAR SEASON with the most total
    points scored (the "points-for race" - a common separate league side
    bet, orthogonal to who makes the playoffs). Reuses the identical
    score-projection methodology (Roster-Strength-driven shrinkage_prior
    held fixed all season, the same small current-week live nudge, the
    same early-season dampening) - just without simulate_season()'s
    matchup win/loss tracking or playoff-bracket simulation, neither of
    which this question needs. Kept as a separate function rather than
    extending simulate_season()'s return shape, so every existing caller
    of that function (Playoff Odds page, Weekly Recap) is untouched.

    Returns team_pk, current_points_for (team_state's real value as of
    right now), mean_final_points_for (average simulated end-of-regular-
    season total), pf_race_win_pct (fraction of trials where this team
    has the single highest final total - ties split credit equally)."""
    rng = rng if rng is not None else np.random.default_rng()
    team_pks = team_state["team_pk"].tolist()
    n_teams = len(team_pks)

    raw_expected = expected_score(team_state["season_ppg"].to_numpy(), team_state["last3_ppg"].to_numpy())
    real_games_played = (
        team_state["matchup_wins"] + team_state["matchup_losses"] + team_state["matchup_ties"]
    ).to_numpy(dtype=float)
    games_played = (
        np.asarray(shrinkage_games_played, dtype=float) if shrinkage_games_played is not None else real_games_played
    )
    if shrinkage_prior is not None:
        dampened_prior = dampen_prior_spread(np.asarray(shrinkage_prior, dtype=float), games_played)
        prior = dampened_prior[:, None]
    else:
        prior = float(team_state["season_ppg"].mean())
    stdev = team_state["score_stdev"].to_numpy()

    current_points_for = team_state["points_for"].to_numpy(dtype=float)
    points_for = np.tile(current_points_for[:, None], n_sims)
    sim_games_played = np.tile(games_played[:, None], n_sims).astype(float)
    sim_avg_games_played = np.tile(real_games_played[:, None], n_sims).astype(float)
    sim_points_for = np.tile(current_points_for[:, None], n_sims)

    if shrinkage_prior is not None:
        base_week_expected = np.tile(dampened_prior[:, None], n_sims)
    else:
        base_week_expected = shrink_expected_score(raw_expected[:, None], sim_games_played, prior)

    week_expected = base_week_expected
    if current_week_live_projection is not None:
        live = np.asarray(current_week_live_projection, dtype=float)[:, None]
        week_expected = (1 - CURRENT_WEEK_LIVE_WEIGHT) * week_expected + CURRENT_WEEK_LIVE_WEIGHT * live
    first_remaining_week = True

    for week in sorted(remaining_matchups["week"].unique()):
        if not first_remaining_week:
            if shrinkage_prior is not None:
                week_expected = base_week_expected
            else:
                running_season_ppg = sim_points_for / sim_avg_games_played
                week_expected = shrink_expected_score(running_season_ppg, sim_games_played, prior)
        first_remaining_week = False

        week_scores = rng.normal(loc=week_expected, scale=stdev[:, None], size=(n_teams, n_sims))
        week_scores = np.clip(week_scores, 0, None)
        points_for += week_scores
        sim_points_for += week_scores
        sim_games_played += 1
        sim_avg_games_played += 1

    max_per_trial = points_for.max(axis=0)
    is_winner = points_for == max_per_trial[None, :]
    win_credit = is_winner / is_winner.sum(axis=0)  # split a tied trial's credit evenly

    return pd.DataFrame(
        {
            "team_pk": team_pks,
            "current_points_for": current_points_for,
            "mean_final_points_for": points_for.mean(axis=1),
            "pf_race_win_pct": win_credit.sum(axis=1) / n_sims,
        }
    )
