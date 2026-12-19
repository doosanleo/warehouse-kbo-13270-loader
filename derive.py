#!/usr/bin/env python3
"""Shared derivation for the KBO cadence lane (spec kbo_backfill v2).

ONE implementation of the per-row V-gates and the identity
resolution rules, used by BOTH the payload builder (input: the
source CSVs, parsed fresh) and the loader (input: the database
read-back of the staged rows). The two derivations must agree
exactly; the loader stops if they differ — the R3 discipline
("expectations are verified, not forced"), generalized from the
one-batch R3 loader to a per-night lane.

Identity rules (spec v2 section 7; rev7 pcode-aware roster
model — ChatGPT ruling 2026-12-13, Section 4):
  * identity key = the official pcode when the batch's identity
    manifest assigns one to the row, else the romanized name;
    identities are keyed (name, team, pcode-or-None).
  * the roster is a set of ENTRIES (name, team, pcode-or-None)
    kept distinct by pcode: two entries with the same
    (name, team) but different pcodes are two different
    players and are never collapsed; an entry with no pcode
    is a name+team entry. Registry evidence is the entries
    carrying a pcode, merged with any linked_pcodes map the
    caller supplies (in rev7 both callers pass {}: the
    builder's registry evidence IS the pinned snapshot
    entries, and the loader verifies the live registry
    against the entries before deriving).
  * pcode present on the incoming identity (pcode matching is
    used ONLY then — a roster player having a pcode alone
    never proves a name-only row belongs to that player):
      - exactly one registry player for the pcode, agreeing
        with the row's (name, team) -> matched
        (method pcode_registry);
      - more than one registry player for the pcode
        (multiply linked), or the registry player disagreeing
        with the row's (name, team) -> ambiguous, the
        conflict recorded (the batch cannot reconcile);
      - no registry player, but a source-issued first-link
        determination asserts the pcode belongs to an
        existing player -> matched (method first_link; the
        link row itself is created only at promotion); a
        determination naming a different player is a hard
        error (fail closed), never a silent outcome;
      - otherwise -> proposed_new (method pcode_registry).
  * no pcode: plausible players = the distinct roster
    players at the row's (name, team), entries distinguished
    by pcode counting as distinct players. Exactly one ->
    matched (method name_team); more than one -> ambiguous
    (conflict multiple_plausible_players); none, but the
    name is in the roster under another team -> ambiguous
    (the retained name-and-team evidence rule); none at all
    -> proposed_new. An identity the source evidence claims
    a pcode for (a first-link determination names its
    (name, team)) whose rows carry no pcode -> ambiguous
    (conflict pcode_claimed_but_absent).
  * every identity outcome records its method, the evidence
    used, and the plausible-player count considered.
  * an identity whose rows collide on the V4 duplicate key
    (game, team, identity key, row kind) resolves ambiguous:
    the batch itself cannot say which person each row is
    (the K3 Lee Seung-hyun outcome under spec v1 semantics).
  * rev8 (ambiguity stop, ChatGPT ruling 2026-12-13
    Section 4 as clarified by the rev7 trace): derivation
    itself is unchanged from rev7 — ambiguity remains an
    outcome recorded here. The STOP keyed to it lives in
    the callers (builder preflight refusal, loader stop,
    blocked reconciliation verdict) and is keyed to the
    resolution-conflict kinds in RESOLUTION_CONFLICT_KINDS
    below: the kinds where the resolution evidence itself
    is in conflict (more than one plausible player for a
    name-only row, or pcode registry evidence that is
    multiply linked, disagreeing, or claimed-but-absent).
    The other ambiguous kinds (v4_collision,
    name_on_other_team) are NOT in the stop set: the V4
    collision already fails the V4 gate, and the
    name-on-other-team outcome is the retained
    name-and-team evidence rule's recorded ambiguity.
"""
import hashlib
import json
from collections import Counter, defaultdict

CANON_TEAMS = {'KIA', 'LG', 'SAM', 'SSG', 'KT', 'NC', 'DOO', 'HAN',
               'LOT', 'KIW'}
DECISIONS = {'W', 'L', 'S', 'ND'}  # the staged vocabulary (K3-proven)


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False)


def row_hash(raw):
    return hashlib.sha256(canon(raw).encode('utf-8')).hexdigest()


def set_digest(rows):
    """rows: iterable of (row_index, row_hash)."""
    h = hashlib.sha256()
    for idx, rh in sorted(rows):
        h.update(f'{idx}:{rh}\n'.encode('utf-8'))
    return h.hexdigest()


def num(s):
    return int(s) if s not in ('', None) else None


def identity_label(name, team, pcode):
    return f'{name}|{team}' + (f'|pcode:{pcode}' if pcode else '')


# rev8 ambiguity stop set (ChatGPT ruling 2026-12-13,
# Section 4): the ambiguous-outcome conflict kinds that are
# resolution conflicts — the resolution evidence itself
# cannot pick one player. Callers (builder, loader) refuse /
# stop / block on these; every other ambiguous kind keeps
# its rev7 behavior.
RESOLUTION_CONFLICT_KINDS = frozenset({
    'multiple_plausible_players',
    'multiply_linked_pcode',
    'pcode_player_disagreement',
    'pcode_claimed_but_absent'})


def resolution_conflict_identities(derived):
    """[(label, conflict)] for the derived block's
    identities whose outcome is ambiguous with a
    resolution-conflict kind (the rev8 stop set), sorted
    by label. Empty list when the batch carries none."""
    out = []
    for label, res in sorted(
            (derived.get('identities') or {}).items()):
        if res.get('outcome') == 'ambiguous' \
                and res.get('conflict') \
                in RESOLUTION_CONFLICT_KINDS:
            out.append((label, res['conflict']))
    return out


def derive(rows, roster_entries, pcode_by_row, first_link_pcodes,
           linked_pcodes, promoted_game_sets, game_key_map,
           recovery_context=None, partial_context=None):
    """rows: [{row_index, sheet_name, row_kind, mykbo_game_id,
    cells}] in row_index order. roster_entries: set of
    (name, team, pcode-or-None) — the rev7 roster entry model
    (entries kept distinct by pcode). pcode_by_row:
    {row_index: pcode}. first_link_pcodes:
    {pcode: (name, team)}. linked_pcodes: {pcode: (name, team)}
    of ADDITIONAL registry evidence, merged with the entries'
    pcodes (rev7 callers pass {} — see the module docstring).
    promoted_game_sets: {dataset_key:
    set(game_ids)}. game_key_map: {game_id: 'YYYY-MM-DD|AWAY@HOME'}.

    recovery_context (rev2 defensive-gates revision, R-GATE R4):
    None for every non-recovered batch — the derived block is
    then byte-for-byte the step-1 derivation. For a recovered
    game it is {game_id: {rule_id, amendment_name,
    amendment_version, innings_completed, final_outs_recorded,
    expected_away_outs, expected_home_outs}} and the amended
    walk-off pitching-outs expectation is checked as the
    V5_recovery game-level gate, keyed as narrowly as the
    evidence allows (Q9): the home team wins in the bottom of
    the 9th with fewer than 3 outs recorded, so away-pitcher
    outs = 3*(innings-1) + final_outs_recorded and home-pitcher
    outs = 3*innings. Any other shape fails the gate; the
    variant never activates for a game not named in the context.

    partial_context (rev3 partial-quarantine revision, Q1/Q2/Q8):
    None for every complete-night batch — the derived block is
    then byte-for-byte the rev2 derivation. For a partial batch
    it is {'games': {game_id: {'existing_keys': [[name, team,
    row_kind], ...], 'existing_count': int,
    'declared_existing_sums': {...} or None,
    'declared_totals': {...} or None}},
    'exclusions': {game_id: {'reason_code': str,
    'declared_universe_records': int}}}. Two checks run:
    (a) V4 union — a staged new row whose (game, team, identity
    name, row kind) key is enumerated as verified-existing is a
    duplicate against the existing half of the universe: the
    row's V4 gate fails, its identity resolves ambiguous, and
    the collision is recorded (BACKLOG_DESIGN §4.4 V4); (b) the
    V5 game-level declared-totals leg — staged sums plus the
    manifest-declared existing sums must equal the declared
    full-game totals (P4); where the manifest supplies no
    totals the leg is recorded NOT_CHECKED for that game,
    never pass (Q8). Provenance counts (partial-new /
    verified-existing / excluded / clean) are recorded
    separately, never blended (§2).

    Returns (derived, hard_errors). hard_errors is a list of
    fail-closed conditions (identity evidence contradictions);
    when non-empty the caller must stop and write nothing.
    """
    hard_errors = []
    out = {'gates': {}, 'row_gates': {}, 'identities': {},
           'counts': {}, 'v4_conflicts': []}
    per_game = Counter((r['mykbo_game_id'], r['row_kind'])
                       for r in rows)
    games = sorted({r['mykbo_game_id'] for r in rows})
    out['counts']['per_game'] = {
        str(g): [per_game[(g, 'batter_game')],
                 per_game[(g, 'pitcher_game')]] for g in games}
    out['counts']['rows'] = len(rows)

    # V4 duplicate key (spec v2 section 7): (game, team, identity
    # key, row kind) must be unique within the batch.
    nat = Counter()
    for r in rows:
        c = r['cells']
        name = c.get('player') or c.get('pitcher')
        ikey = pcode_by_row.get(r['row_index'], name)
        nat[(r['mykbo_game_id'], c.get('team'), ikey,
             r['row_kind'])] += 1
    nat_dups = {k: cnt for k, cnt in nat.items() if cnt > 1}
    out['v4_conflicts'] = [list(k) + [cnt] for k, cnt in
                           sorted(nat_dups.items())]
    out['gates']['V4'] = 'pass' if not nat_dups else 'fail'
    batch_games = set(games)
    overlap = {k: sorted(batch_games & set(v))
               for k, v in promoted_game_sets.items() if batch_games & set(v)}
    out['promoted_overlap'] = overlap
    out['gates']['V4_disjoint'] = 'pass' if not overlap else 'fail'

    # Identities involved in a V4 collision cannot be attributed.
    collided_labels = set()
    for r in rows:
        c = r['cells']
        name = c.get('player') or c.get('pitcher')
        ikey = pcode_by_row.get(r['row_index'], name)
        if nat[(r['mykbo_game_id'], c.get('team'), ikey,
                r['row_kind'])] > 1:
            collided_labels.add(identity_label(
                name, c.get('team'), pcode_by_row.get(r['row_index'])))

    for r in rows:
        c = r['cells']
        g = {}
        name = c.get('player') or c.get('pitcher')
        gkey = game_key_map.get(r['mykbo_game_id'], '|')
        g['V3'] = 'pass' if (
            c.get('mykbo_game_id') and c.get('team') and name
            and c.get('game_date') == gkey.split('|')[0]) else 'fail'
        ikey = pcode_by_row.get(r['row_index'], name)
        key = (r['mykbo_game_id'], c.get('team'), ikey, r['row_kind'])
        g['V4'] = 'fail' if nat[key] > 1 else 'pass'
        if r['row_kind'] == 'batter_game':
            ab, pa, bb, hbp = num(c.get('AB')), num(c.get('PA')), \
                num(c.get('BB')), num(c.get('HBP'))
            h, s, d, t, hr = num(c.get('H')), num(c.get('Singles')), \
                num(c.get('Doubles')), num(c.get('Triples')), \
                num(c.get('HR'))
            tb, hrr = num(c.get('TotalBases')), \
                num(c.get('HitsRunsRBIs'))
            r_, rbi = num(c.get('R')), num(c.get('RBI'))
            ok = (None not in (ab, pa, bb, hbp, h, s, d, t, hr, tb,
                               hrr, r_, rbi)
                  and pa == ab + bb + hbp and h == s + d + t + hr
                  and tb == s + 2 * d + 3 * t + 4 * hr
                  and hrr == h + r_ + rbi)
            g['V5'] = 'pass' if ok else 'fail'
            g['V7'] = 'pass' if (
                c.get('Status') == 'PROPOSED_NOT_APPLIED'
                and c.get('team') in CANON_TEAMS
                and c.get('FantasyVerified') == ''
                and c.get('FantasyCalculated') == '') else 'fail'
        else:
            outs = num(c.get('PitchingOuts'))
            try:
                ip_outs = round(float(c.get('IP')) * 3)
                if abs(float(c.get('IP')) * 3 - ip_outs) > 1e-6:
                    ip_outs = None
            except (TypeError, ValueError):
                ip_outs = None
            g['V5'] = 'pass' if (outs is not None
                                 and ip_outs is not None
                                 and outs == ip_outs) else 'fail'
            g['V7'] = 'pass' if (
                c.get('Status') == 'PROPOSED_NOT_APPLIED'
                and c.get('team') in CANON_TEAMS
                and c.get('FantasyVerified') == ''
                and c.get('FantasyCalculated') == ''
                and c.get('Decision', '') in DECISIONS) else 'fail'
        out['row_gates'][str(r['row_index'])] = g
    out['gates']['V3'] = 'pass' if all(
        v['V3'] == 'pass' for v in out['row_gates'].values()) \
        else 'fail'
    out['gates']['V5_rows'] = 'pass' if all(
        v['V5'] == 'pass' for v in out['row_gates'].values()) \
        else 'fail'
    out['gates']['V7'] = 'pass' if all(
        v['V7'] == 'pass' for v in out['row_gates'].values()) \
        else 'fail'

    # V5_recovery (rev2, R-GATE R4): the amended walk-off
    # pitching-outs expectation, checked only for games named
    # in recovery_context. Activation is recorded per game so
    # the loader's read-back derivation must reproduce it
    # exactly. The narrow keying (Q9): regulation 9 innings,
    # home team wins, final inning ends with 0-2 outs recorded
    # (the walk-off run scores before the third out).
    if recovery_context:
        rec_checks = {}
        for gid_s, ctx in sorted(recovery_context.items()):
            gid = int(gid_s)
            gkey = game_key_map.get(gid, '')
            teams = gkey.split('|', 1)[1] if '|' in gkey else ''
            away, _, home = teams.partition('@')
            outs_by_team = Counter()
            for r in rows:
                if r['mykbo_game_id'] == gid \
                        and r['row_kind'] == 'pitcher_game':
                    o = num(r['cells'].get('PitchingOuts'))
                    if o is not None:
                        outs_by_team[r['cells'].get('team')] += o
            t = ctx.get('innings_completed')
            fo = ctx.get('final_outs_recorded')
            narrow = (
                ctx.get('rule_id') == 'walk_off_pitching_outs'
                and t == 9 and isinstance(fo, int)
                and 0 <= fo <= 2
                and ctx.get('expected_away_outs') == 3 * (t - 1) + fo
                and ctx.get('expected_home_outs') == 3 * t)
            actual = {'away_outs': outs_by_team.get(away),
                      'home_outs': outs_by_team.get(home)}
            ok = bool(narrow) \
                and actual['away_outs'] == ctx.get('expected_away_outs') \
                and actual['home_outs'] == ctx.get('expected_home_outs')
            rec_checks[gid_s] = {
                'rule_id': ctx.get('rule_id'),
                'amendment_name': ctx.get('amendment_name'),
                'amendment_version': ctx.get('amendment_version'),
                'away_team': away, 'home_team': home,
                'innings_completed': t,
                'final_outs_recorded': fo,
                'expected_away_outs': ctx.get('expected_away_outs'),
                'expected_home_outs': ctx.get('expected_home_outs'),
                'actual': actual,
                'result': 'pass' if ok else 'fail'}
        out['recovery_rule_checks'] = rec_checks
        out['gates']['V5_recovery'] = 'pass' if all(
            v['result'] == 'pass' for v in rec_checks.values()) \
            else 'fail'

    # Partial-batch checks (rev3, Q1/Q2/Q8). Runs only when a
    # partial_context is supplied; the loader re-derives with
    # the payload's context so read-back must reproduce these
    # results exactly.
    if partial_context:
        p_games = partial_context.get('games') or {}
        p_excl = partial_context.get('exclusions') or {}
        checks = {}
        prov = {'clean': 0, 'partial_new': 0,
                'verified_existing': 0,
                'excluded_quarantined': 0}
        staged_gids = {r['mykbo_game_id'] for r in rows}
        for gid_s, ctx in sorted(p_games.items()):
            gid = int(gid_s)
            grows = [r for r in rows if r['mykbo_game_id'] == gid]
            ex_keys = {tuple(k) for k in ctx['existing_keys']}
            collisions = []
            for r in grows:
                c = r['cells']
                name = c.get('player') or c.get('pitcher')
                key = (name, c.get('team'), r['row_kind'])
                if key in ex_keys:
                    collisions.append([gid, c.get('team'), name,
                                       r['row_kind']])
                    out['row_gates'][str(r['row_index'])]['V4'] \
                        = 'fail'
                    collided_labels.add(identity_label(
                        name, c.get('team'),
                        pcode_by_row.get(r['row_index'])))
            if collisions:
                out['gates']['V4'] = 'fail'
                out['v4_conflicts'] = sorted(
                    out['v4_conflicts'] + collisions)
            bat_r, bat_h, pit_o = {}, {}, {}
            for r in grows:
                c = r['cells']
                t = c.get('team')
                if r['row_kind'] == 'batter_game':
                    bat_r[t] = bat_r.get(t, 0) + (num(c.get('R'))
                                                  or 0)
                    bat_h[t] = bat_h.get(t, 0) + (num(c.get('H'))
                                                  or 0)
                else:
                    pit_o[t] = pit_o.get(t, 0) + \
                        (num(c.get('PitchingOuts')) or 0)
            staged_sums = {'batting_R_by_team': bat_r,
                           'batting_H_by_team': bat_h,
                           'pitching_outs_by_team': pit_o}
            d_tot = ctx.get('declared_totals')
            d_ex = ctx.get('declared_existing_sums')
            if d_tot and d_ex:
                combined = {}
                tot_ok = True
                for metric, sums in staged_sums.items():
                    comb = {}
                    teams = set(sums) | set(d_ex.get(metric, {})) \
                        | set(d_tot.get(metric, {}))
                    for t in teams:
                        comb[t] = sums.get(t, 0) \
                            + d_ex.get(metric, {}).get(t, 0)
                        if comb[t] != d_tot.get(metric, {}).get(t):
                            tot_ok = False
                    combined[metric] = comb
                leg = 'pass' if tot_ok else 'fail'
            else:
                combined = None
                leg = 'NOT_CHECKED'
            checks[gid_s] = {
                'existing_key_collisions': sorted(collisions),
                'staged_sums': staged_sums,
                'combined_sums': combined,
                'v5_game_level': leg,
                'totals_mode': 'declared' if leg != 'NOT_CHECKED'
                               else 'not_supplied'}
            prov['partial_new'] += len(grows)
            prov['verified_existing'] += int(ctx['existing_count'])
        for gid_s, exc in sorted(p_excl.items()):
            prov['excluded_quarantined'] += int(
                exc['declared_universe_records'])
        for r in rows:
            if str(r['mykbo_game_id']) not in p_games:
                prov['clean'] += 1
        out['partial_checks'] = checks
        legs = [c['v5_game_level'] for c in checks.values()]
        out['gates']['V5_game_level'] = (
            'fail' if 'fail' in legs else
            'NOT_CHECKED' if 'NOT_CHECKED' in legs else 'pass')
        out['counts']['provenance'] = prov

    # Identity resolution (spec v2 section 7; rev7 pcode-aware
    # roster model, ChatGPT ruling 2026-12-13 Section 4). The
    # roster entries are kept distinct by pcode; registry
    # evidence = entry pcodes merged with the caller's
    # linked_pcodes map.
    entries = {(n, t, (pc or None))
               for n, t, pc in roster_entries}
    roster_pairs = {(n, t) for n, t, _pc in entries}
    registry = defaultdict(set)
    for n, t, pc in entries:
        if pc:
            registry[pc].add((n, t))
    for pc, pair in (linked_pcodes or {}).items():
        registry[pc].add(tuple(pair))
    entries_at = defaultdict(list)
    for e in entries:
        entries_at[(e[0], e[1])].append(e)

    def plausible_keys(e_list):
        """Distinct players among roster entries at one
        (name, team): entries distinguished by pcode are
        distinct players; all pcode-less entries at the
        (name, team) are a single player key."""
        keys = set()
        for _n, _t, pc in e_list:
            keys.add(('pcode', pc) if pc else ('noreg',))
        return keys

    ident_rows = defaultdict(list)
    for r in rows:
        c = r['cells']
        name = c.get('player') or c.get('pitcher')
        ident_rows[(name, c.get('team'),
                    pcode_by_row.get(r['row_index']))].append(
                        r['row_index'])
    roster_names = defaultdict(set)
    for n, t in roster_pairs:
        roster_names[n].add(t)
    first_link_by_player = defaultdict(list)
    for pc, pair in first_link_pcodes.items():
        first_link_by_player[tuple(pair)].append(pc)
    for (n, t, pc), idxs in sorted(
            ident_rows.items(),
            key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] or '')):
        label = identity_label(n, t, pc)
        e_list = entries_at.get((n, t), [])
        res = {'rows': sorted(idxs),
               'plausible_players': len(plausible_keys(e_list))}
        if label in collided_labels:
            res.update({'outcome': 'ambiguous',
                        'method': 'v4_collision',
                        'evidence': {'name': n, 'team': t},
                        'conflict':
                            'v4_duplicate_key_collision'})
        elif pc:
            players = registry.get(pc, set())
            if len(players) > 1:
                res.update({
                    'outcome': 'ambiguous',
                    'method': 'pcode_registry',
                    'evidence': {
                        'pcode': pc,
                        'registry_players': sorted(
                            [list(x) for x in players])},
                    'plausible_players': len(players),
                    'conflict': 'multiply_linked_pcode'})
            elif len(players) == 1:
                rp = next(iter(players))
                if rp == (n, t):
                    res.update({
                        'outcome': 'matched',
                        'method': 'pcode_registry',
                        'evidence': {
                            'pcode': pc,
                            'registry_player': [n, t]},
                        'plausible_players': 1})
                else:
                    res.update({
                        'outcome': 'ambiguous',
                        'method': 'pcode_registry',
                        'evidence': {
                            'pcode': pc,
                            'registry_player': list(rp),
                            'row_player': [n, t]},
                        'plausible_players': 1,
                        'conflict':
                            'pcode_player_disagreement'})
            elif pc in first_link_pcodes:
                if tuple(first_link_pcodes[pc]) == (n, t):
                    res.update({
                        'outcome': 'matched',
                        'method': 'first_link',
                        'evidence': {
                            'pcode': pc,
                            'determination': [n, t]},
                        'plausible_players': 1})
                else:
                    hard_errors.append(
                        f'first-link determination for pcode '
                        f'{pc} names {first_link_pcodes[pc]}, '
                        f'batch row says {(n, t)}')
                    res.update({
                        'outcome': 'ambiguous',
                        'method': 'first_link',
                        'evidence': {
                            'pcode': pc,
                            'determination': list(
                                first_link_pcodes[pc]),
                            'row_player': [n, t]},
                        'plausible_players': 1,
                        'conflict': 'first_link_disagreement'})
            else:
                res.update({
                    'outcome': 'proposed_new',
                    'method': 'pcode_registry',
                    'evidence': {'pcode': pc,
                                 'registry': 'absent'},
                    'plausible_players': 0})
        else:
            claimed = sorted(
                first_link_by_player.get((n, t), []))
            if claimed:
                res.update({
                    'outcome': 'ambiguous',
                    'method': 'pcode_registry',
                    'evidence': {
                        'name': n, 'team': t,
                        'claimed_pcodes': claimed},
                    'conflict': 'pcode_claimed_but_absent'})
            elif res['plausible_players'] > 1:
                res.update({
                    'outcome': 'ambiguous',
                    'method': 'name_team',
                    'evidence': {
                        'name': n, 'team': t,
                        'candidate_pcodes': sorted(
                            pc2 for _n, _t, pc2 in e_list
                            if pc2)},
                    'conflict': 'multiple_plausible_players'})
            elif res['plausible_players'] == 1:
                res.update({
                    'outcome': 'matched',
                    'method': 'name_team',
                    'evidence': {'name': n, 'team': t}})
            elif n in roster_names:
                res.update({
                    'outcome': 'ambiguous',
                    'method': 'name_team',
                    'evidence': {
                        'name': n, 'team': t,
                        'roster_teams_for_name': sorted(
                            roster_names[n])},
                    'plausible_players': 0,
                    'conflict': 'name_on_other_team'})
            else:
                res.update({
                    'outcome': 'proposed_new',
                    'method': 'proposed_new',
                    'evidence': {'name': n, 'team': t},
                    'plausible_players': 0})
        out['identities'][label] = res
    oc_counts = Counter(v['outcome']
                        for v in out['identities'].values())
    out['counts']['identities'] = {
        'distinct': len(ident_rows),
        'matched': oc_counts['matched'],
        'proposed_new': oc_counts['proposed_new'],
        'ambiguous': oc_counts['ambiguous']}
    out['counts']['rows_by_outcome'] = dict(Counter(
        out['identities'][identity_label(
            (r['cells'].get('player') or r['cells'].get('pitcher')),
            r['cells'].get('team'),
            pcode_by_row.get(r['row_index']))]['outcome']
        for r in rows))
    return out, hard_errors
