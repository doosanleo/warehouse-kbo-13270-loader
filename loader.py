#!/usr/bin/env python3
"""KBO cadence lane — staging + evidence loader (generic, per
night). Spec: kbo_backfill v2. Runs as the least-privilege
importer login warehouse_importer_kbo (INSERT + SELECT on the
six imports tables, SELECT on core.external_identity / player /
competition / event; no UPDATE or DELETE anywhere). It never
transitions import_run.status — status flips (reconciled,
quarantined) are owner close-out one-shots under their own
gates, exactly as at K3/R3.

One invocation carries one batch through:
  register -> stage -> read-back verify -> derive -> evidence
  (row_validation + identity_resolution + reconciliation_report)
then stops. Promotion is never part of this tool.

Run-state machine (restart / idempotency contract). The batch
idempotency key is (manifest hash, dataset key, spec name +
version + hash, loader version, staged set digest), resolved
through the source registration at L0. On entry the loader
inspects the run recorded for that key:
  * no run                -> fresh: register, stage, evidence.
  * run 'registered', 0 staged rows, no evidence
                          -> RESUME_STAGE (a crash between
                             registration and the staging
                             commit leaves exactly this state;
                             staging is a single transaction, so
                             a partial staged set is impossible).
  * run 'registered', full staged set, no reconciliation
                          -> RESUME_EVIDENCE (crash between the
                             staging commit and the evidence
                             commit; evidence is likewise a
                             single transaction).
  * run 'registered', full staged set + reconciliation
                          -> ALREADY_PRESENT: verify-only,
                             writes nothing, exit 0.
  * run 'quarantined'     -> REFUSED: a quarantined batch is
                             never retried; corrections arrive
                             only as a superseding batch.
  * anything else (partial staged set, evidence without
    reconciliation, unexpected status) -> FAIL CLOSED.

Superseding batches (payload supersession block present)
additionally require, live at load: the superseded run (found
through the superseded manifest's registration) exists and is
'quarantined'; the staged read-back of that run still digests
to the payload's superseded_set_digest (its evidence was not
touched); the index-by-index diff against the new payload
equals the builder-computed changed set; and every changed row
differs only in cells.Notes and/or the source_file envelope
pointer, where a pointer change must be one of the corrected
manifest's declared artifact replacements.

Modes: payloadcheck (no DB) | selftest (payload + read-only L0
and derivation, writes nothing) | load | verify (read-only
re-verification of a completed run).
Exit codes: 0 pass / already-present, 2 failure.

Rev2 (defensive gates, 2026-12-12 rulings): payloadcheck also
enforces the pinned register set (incl. the
BASELINE_VS_CAPTURE_CONFLICT register, Q6) and, for recovered
batches, the R-GATE pass block + V5_recovery derivation; the
live derivation receives the payload's recovery context so the
read-back must reproduce the builder's amended-rule checks
exactly. Note the reconciliation verdict vocabulary in the
schema is still pass/blocked: the pass_with_exclusions
provenance verdict (BACKLOG_DESIGN §2/§3.4) is NOT implemented
in this revision, so this revision must not be used for a
recovered production load until that representation is pinned
in the pilot step.

Rev3 (partial + quarantine, 2026-12-12 rulings Q1/Q2/Q8/Q12):
payloadcheck additionally enforces the partial-game gate's
payload shape — a run_json_partial batch must carry its
partial_gate block with the distinct partial flag, a stable
dataset lineage (Q12), per-game universe accounting that
closes (staged + verified-existing = declared universe), and
batch totals that close across staged / verified-existing /
excluded; a batch carrying quarantined-game exclusions must
carry the quarantine_gate pass block with every exclusion
counted in the batch totals and staged zero rows. The live
derivation receives the payload's partial context (existing
identity keys + declared sums), so the read-back must
reproduce the V4 union check and the V5 declared-totals leg
exactly, including NOT_CHECKED where the source manifest
supplied no totals (Q8). The reconciliation detail carries
the partial_gate / quarantine_gate blocks and the universe
accounting. The verdict vocabulary is STILL pass/blocked in
this revision: pass_with_exclusions remains a pilot-step
representation item (see STEP3 report), so a partial batch
that loads clean reconciles 'pass' in the schema column with
its partial accounting in the detail — it is never recorded
as a complete night.

Rev4 (source-failure + disputes, 2026-12-12 rulings Q3/Q5/
Q7): payloadcheck additionally enforces (a) the
source-failure return gate's payload block — a batch
carrying returning games must record the pinned return-basis
input, each game's full prior-failure history, and a
governed return basis (later_validated_batch or
recovery_dataset); (b) dispute re-entry — an ACTIVE
register overlap still stops the load, while a RESOLVED
overlap is admissible only with the pinned adjudication
input's hash and a per-game resolutions block recording
which records the adjudication reaches and which it does
not; (c) source-resolved labeling in partial batches —
every source_resolved label must sit on a record the
partial manifest enumerates as verified-existing, carry the
source name and the manifest's workbook pin, and the batch
must carry the pinned exceptions-register block with its
sunset condition. The reconciliation detail carries the
source_failure_return_gate and source_resolved_register
blocks. The verdict vocabulary is STILL pass/blocked in
this revision (pass_with_exclusions remains a pilot-step
representation item).

Rev7 (pcode-aware roster resolution, ChatGPT ruling
2026-12-13 Section 4): the loader's live roster handling is
rebuilt around the payload snapshot's ENTRIES (name, team,
pcode-or-None), kept distinct by pcode. The old global
duplicate-name stop in roster_ids() is GONE: duplicate
player names are reported (ROSTER_DUPLICATE_REPORT) and
never by themselves block a batch. live_roster() verifies
the live registry against the pinned entries (an entry
pcode must be live-linked to exactly one player of that
name; a first-link pcode may be live-linked only to the
determined player; a batch pcode with neither an entry nor
a determination must have no live link — drift stops the
load), reports registry conflicts globally and stops for
any identity they touch, and attributes each entry to its
unique player where the warehouse data allows. Derivation
itself (derive.py, shared with the builder) resolves
pcode-carrying identities through the registry entries,
name-only identities by plausible-player counting, and
records method + evidence + plausible-player count per
identity; write_evidence stores that resolution record and
the uniquely attributed candidate_entity_id.

Rev8 (ambiguity stop, ChatGPT ruling 2026-12-13 Section 4,
gap proven by REV7_AMBIGUITY_TRACE_2026-12-13.md): rev7
recorded a resolution-conflict ambiguity and still loaded
the batch, reconciling pass when the V-gates passed. This
revision stops on it at three layers. (1) Payload stop:
load / selftest / verify refuse (LOADER_STOP, before any
database contact) when the payload's pinned derived block
carries a resolution-conflict ambiguous identity
(multiple_plausible_players, multiply_linked_pcode,
pcode_player_disagreement, pcode_claimed_but_absent),
naming each identity and its conflict — defense in depth
against a payload the rev8 builder would have refused.
(2) Verdict: write_evidence's reconciliation verdict is
'blocked' when such an identity is present, even when
every V-gate passes (reachable only for a run staged
before this stop existed, e.g. a RESUME_EVIDENCE
continuation); do_verify expects exactly the same rule.
(3) The stored evidence basis texts state the implemented
rule per conflict kind. Non-conflict ambiguity kinds keep
their prior behavior: v4_collision still blocks through
the V4 gate, and name_on_other_team remains a recorded
ambiguous outcome that does not by itself block
reconciliation (the drilled Dec 1 partial case).
"""
import hashlib
import json
import os
import subprocess
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from derive import derive, set_digest, row_hash, canon, \
    resolution_conflict_identities  # noqa: E402

LOADER_VERSION = 'kbo_cadence_loader_v8'
PIN_SPEC = '2a41cc5db397e96c259780cf909befa34b9e5967cf699c1a89f3b1afb1cdbbcd'
SPEC_NAME, SPEC_VERSION = 'kbo_backfill', 'v2'
IMPORTER = 'warehouse_importer_kbo'
OFFICIAL_PROVIDER = os.environ.get(
    'KBO_OFFICIAL_PROVIDER_ID',
    'b0000000-0000-4000-8000-000000000009')
PAYLOAD_PATH = os.environ.get('KBO_PAYLOAD', '/app/payload.json')
JQ = '$kbocadence$'
STATUS_MAP = {'matched': 'matched', 'proposed_new': 'unresolved',
              'ambiguous': 'ambiguous'}


def fail(code, msg):
    print('LOADER_STOP:', msg)
    sys.exit(code)


def psql(sql, check=True):
    env = dict(os.environ)
    for v in ('PGHOST', 'PGPORT', 'PGDATABASE', 'PGUSER'):
        if not env.get(v):
            fail(2, f'environment variable {v} is empty or unset '
                    '— connection reference did not resolve')
    cmd = ['psql', '-h', env['PGHOST'], '-p', env.get('PGPORT',
           '5432'), '-U', env['PGUSER'],
           '-d', env.get('PGDATABASE', 'railway'),
           '-v', 'ON_ERROR_STOP=1', '-A', '-t', '-F', '\t']
    r = subprocess.run(cmd, input=sql, capture_output=True,
                       text=True, env=env)
    if check and r.returncode != 0:
        print(r.stdout)
        print(r.stderr, file=sys.stderr)
        fail(3, f'psql failed rc={r.returncode}')
    return r.stdout


def q1(sql):
    return psql(sql).strip()


def sql_str(s):
    return "'" + str(s).replace("'", "''") + "'"


def sql_json(obj):
    text = canon(obj)
    if JQ in text:
        raise RuntimeError('json delimiter collision')
    return JQ + text + JQ + '::jsonb'


# ----------------------------------------------------------------
# payload
# ----------------------------------------------------------------
def load_payload():
    with open(PAYLOAD_PATH, encoding='utf-8') as f:
        p = json.load(f)
    b = p['batch']
    if b['mapping_spec']['sha256'] != PIN_SPEC \
            or b['mapping_spec']['name'] != SPEC_NAME \
            or b['mapping_spec']['version'] != SPEC_VERSION:
        fail(2, 'payload mapping-spec pin mismatch — the lane '
                'runs spec kbo_backfill v2 only; an unpinned or '
                'unknown spec stops the load')
    if b['loader_version'] != LOADER_VERSION:
        fail(2, 'payload loader_version mismatch')
    if b['league'] != 'KBO':
        fail(2, 'payload league is not KBO')
    rows = p['rows']
    mc = b['manifest_counts']
    if len(rows) != mc['rows']:
        fail(2, f"payload row count {len(rows)} != manifest "
                f"{mc['rows']}")
    kinds = Counter(r['row_kind'] for r in rows)
    if kinds.get('batter_game', 0) != mc['hitters'] \
            or kinds.get('pitcher_game', 0) != mc['pitchers']:
        fail(2, f'payload kind counts wrong: {dict(kinds)}')
    if [r['row_index'] for r in rows] != list(range(len(rows))):
        fail(2, 'payload row_index not 0..n-1 in order')
    for r in rows:
        if row_hash(r['raw_row']) != r['row_hash_sha256']:
            fail(2, f"payload row {r['row_index']} hash mismatch")
    d = set_digest([(r['row_index'], r['row_hash_sha256'])
                    for r in rows])
    if d != b['staged_set_digest']:
        fail(2, 'payload set digest mismatch')
    if 'derived' not in p or 'identities' not in p['derived']:
        fail(2, 'payload carries no derived block')
    # rev2 defensive gates, enforced at payload level so a
    # payload built around them cannot load: (a) the conflict
    # register set must be the pinned input and must include
    # the BASELINE_VS_CAPTURE_CONFLICT register (Q6), with zero
    # recorded overlap; (b) a recovered batch must carry its
    # R-GATE block with a pass result and a passing V5_recovery
    # derivation.
    dg = b.get('dispute_gate') or {}
    rset = dg.get('register_set') or {}
    reg_names = {r.get('name')
                 for r in rset.get('registers') or []}
    if rset.get('schema') != 'kbo_register_set_v1' \
            or 'baseline_vs_capture_conflict' not in reg_names:
        fail(2, 'payload register set is absent or does not '
                'include the baseline_vs_capture_conflict '
                'register — the rev2 lane halts (Q6)')
    # rev4 dispute re-entry (Q5): an ACTIVE overlap stops
    # the load exactly as before; a RESOLVED overlap is
    # admissible only with the pinned adjudication input and
    # a complete per-game resolutions block. Any overlap the
    # payload does not account for in one of the two lists
    # is treated as active and stops the load.
    if dg.get('active_overlap_games'):
        fail(2, 'payload records ACTIVE conflict-register '
                f"overlap {dg['active_overlap_games']} — "
                'refused at build; a payload carrying it '
                'must not exist')
    res_games = [str(g) for g in
                 dg.get('resolved_overlap_games') or []]
    accounted = set(res_games) | {str(g) for g in
                                  dg.get('active_overlap_games')
                                  or []}
    uncovered = {str(g) for g in dg.get('overlap_games') or []} \
        - accounted
    if uncovered:
        fail(2, 'payload records conflict-register overlap '
                f'{sorted(uncovered)} with no active/resolved '
                'accounting — refused (Q5)')
    if res_games:
        res = dg.get('resolutions') or {}
        if not dg.get('adjudication_input_sha256') \
                or set(res) != set(res_games):
            fail(2, 'payload records resolved dispute '
                    'overlap but lacks the pinned '
                    'adjudication input hash or a resolutions '
                    'block covering exactly the resolved '
                    'games (Q5)')
        for gid in res_games:
            ent = res[gid]
            adj = ent.get('adjudication') or {}
            if not adj.get('reason') \
                    or not (adj.get('effective_date')
                            or adj.get('ordering_token')) \
                    or ent.get('records_unaffected') is None \
                    or ent.get('records_unaffected') \
                    != ent.get('records_in_game', 0) \
                    - ent.get('records_covered', 0):
                fail(2, f'payload resolution for game {gid} '
                        'is incomplete: reason, effective '
                        'date/ordering, and exact covered/'
                        'unaffected record accounting are '
                        'required (Q5)')
    # rev5 first-link Leg B, enforced at payload level: a
    # payload whose identity block asserts a SAME_PLAYER
    # first-link must carry a passing first_link_gate block
    # whose entries cover exactly the asserted pcodes, each
    # with a quoted defining line that equals the pinned M4
    # extract's line on every compared field. A payload built
    # around Leg B must not load.
    ident_blk = b.get('identity') or {}
    fl_asserted = {str(k) for k in
                   (ident_blk.get('first_link') or {})}
    flg = b.get('first_link_gate') or {}
    if fl_asserted:
        ents = flg.get('entries') or {}
        if flg.get('schema') != 'kbo_first_link_gate_v1' \
                or not str(flg.get('result', '')).startswith(
                    'pass') \
                or not flg.get('extract_sha256') \
                or set(ents) != fl_asserted:
            fail(2, 'payload asserts a SAME_PLAYER first-link '
                    f'{sorted(fl_asserted)} but carries no '
                    'passing first_link_gate block with the '
                    'pinned M4 extract hash and entries '
                    'covering exactly those pcodes — Leg B '
                    'unverified, refused (rev5)')
        for pc in sorted(fl_asserted):
            ent = ents[pc]
            q = ent.get('quoted_defining_line') or {}
            x = ent.get('extract_defining_line') or {}
            fc = ent.get('fields_compared') or []
            ep = ent.get('existing_player') or {}
            want_nt = list(
                (ident_blk['first_link'])[pc])
            if not fc or set(fc) != set(q) \
                    or any(str(x.get(f)) != str(q[f])
                           for f in fc) \
                    or [ent.get('name'), ent.get('team')] \
                    != want_nt \
                    or [ep.get('name'), ep.get('team')] \
                    != want_nt \
                    or not ent.get('game_id'):
                fail(2, f'payload first_link_gate entry for '
                        f'pcode {pc} is incomplete or its '
                        'quoted defining line differs from '
                        'the extract line on a compared field '
                        '— Leg B refused (rev5)')
    elif flg.get('entries'):
        fail(2, 'payload first_link_gate records verified '
                'entries but its identity block asserts no '
                'first-link — inconsistent payload, refused '
                '(rev5)')
    # rev4 source-failure return gate (Q3), enforced at
    # payload level: a batch carrying returning games must
    # record the pinned return-basis input, each game's full
    # prior-failure history, and a governed return basis.
    sfb = b.get('source_failure_return_gate') or {}
    if sfb.get('games'):
        if sfb.get('schema') != 'kbo_source_failure_return_v1' \
                or not str(sfb.get('result', '')).startswith(
                    'pass') \
                or not sfb.get('input_sha256'):
            fail(2, 'payload source_failure_return_gate '
                    'does not record a pass under the pinned '
                    'return-basis input (Q3)')
        for gid, ent in sfb['games'].items():
            if ent.get('return_basis') not in (
                    'later_validated_batch',
                    'recovery_dataset') \
                    or not ent.get('original_failures') \
                    or ent.get('return_night_run_id') \
                    != b['run_id']:
                fail(2, f'payload return entry for game '
                        f'{gid} lacks the full failure '
                        'history, a governed return basis, '
                        'or the return-batch linkage (Q3)')
    rg = b.get('recovery_gate') or {}
    if rg.get('games'):
        if not str(rg.get('result', '')).startswith('pass'):
            fail(2, 'payload recovery_gate does not record a '
                    'pass result')
        if p['derived']['gates'].get('V5_recovery') != 'pass':
            fail(2, 'payload derived block lacks a passing '
                    'V5_recovery gate for its recovered games')
    # rev3 partial-game gate (Q1/Q2/Q8/Q12), enforced at payload
    # level so a payload built around it cannot load.
    pg = b.get('partial_gate')
    if b.get('manifest_kind') == 'run_json_partial' and not pg:
        fail(2, 'payload is a partial batch (run_json_partial) '
                'but carries no partial_gate block — refused')
    if pg:
        if pg.get('schema') != 'kbo_partial_batch_manifest_v1' \
                or pg.get('partial') is not True \
                or b.get('batch_completeness') != 'partial':
            fail(2, 'payload partial_gate block lacks the '
                    'schema or the distinct partial flag — a '
                    'partial batch must never be mistaken for '
                    'complete (Q1)')
        lin = b.get('dataset_lineage') or {}
        if lin.get('dataset_key') != b['dataset_key'] \
                or not lin.get('partial_manifest_sha256') \
                or not lin.get('coverage_version'):
            fail(2, 'payload partial batch lacks a stable '
                    'dataset lineage (manifest pin + coverage '
                    'version) for its dataset key (Q12)')
        if not str(pg.get('result', '')).startswith('pass'):
            fail(2, 'payload partial_gate does not record a '
                    'pass result')
        tot_s = tot_e = tot_x = tot_u = 0
        for gid, g in (pg.get('games') or {}).items():
            nc, ec, uc = g['new_counts'], g['existing_counts'], \
                g['universe_counts']
            if nc['hitters'] + ec['hitters'] != uc['hitters'] \
                    or nc['pitchers'] + ec['pitchers'] \
                    != uc['pitchers']:
                fail(2, f'payload partial game {gid}: universe '
                        'does not close (staged + verified-'
                        'existing != declared universe)')
            if len(g['existing_records']) \
                    != ec['hitters'] + ec['pitchers']:
                fail(2, f'payload partial game {gid}: existing '
                        'enumeration count != existing_counts')
            tot_s += nc['hitters'] + nc['pitchers']
            tot_e += ec['hitters'] + ec['pitchers']
            tot_u += uc['hitters'] + uc['pitchers']
        qg = b.get('quarantine_gate') or {}
        excl = qg.get('exclusions') or []
        if excl:
            if not str(qg.get('result', '')).startswith('pass'):
                fail(2, 'payload carries quarantined-game '
                        'exclusions but its quarantine_gate '
                        'does not record a pass result (Q2)')
            for e in excl:
                if e.get('reason_code') \
                        != 'EXCLUDED_QUARANTINED' \
                        or e.get('staged_rows') != 0 \
                        or e.get('counted_in_batch_totals') \
                        is not True:
                    fail(2, 'payload exclusion for game '
                            f"{e.get('game_id')} is not a "
                            'counted, zero-staged '
                            'EXCLUDED_QUARANTINED exclusion (Q2)')
                uc = e['declared_universe_counts']
                tot_x += uc['hitters'] + uc['pitchers']
                tot_u += uc['hitters'] + uc['pitchers']
        bt = pg.get('batch_totals') or {}
        if bt.get('records_staged') != tot_s \
                or bt.get('records_verified_existing') != tot_e \
                or bt.get('records_excluded') != tot_x \
                or bt.get('records_universe') != tot_u \
                or tot_s + tot_e + tot_x != tot_u:
            fail(2, 'payload partial batch totals do not '
                    'close (staged + verified-existing + '
                    'excluded != declared universe)')
        if tot_s != len(rows):
            fail(2, 'payload partial batch totals record '
                    f'{tot_s} staged rows but the payload '
                    f'carries {len(rows)}')
        # rev4 source-resolved labels (Q7): every label must
        # sit on a verified-existing record the manifest
        # enumerates, carry the source name and the
        # manifest's workbook pin, and the batch must carry
        # the pinned exceptions-register block with its
        # sunset condition.
        labeled = 0
        wpin = (pg.get('workbook_pin') or {}).get(
            'baseline_sha256')
        for gid, g in (pg.get('games') or {}).items():
            ex_keys = {tuple(k)
                       for k in g['existing_records']}
            for rec in g.get('source_resolved_records') or []:
                labeled += 1
                if (rec.get('name'), rec.get('team'),
                        rec.get('row_kind')) not in ex_keys:
                    fail(2, f'payload partial game {gid}: a '
                            'source-resolved label sits on a '
                            'record the manifest does not '
                            'enumerate as verified-existing '
                            '(Q7)')
                if rec.get('label') != 'source_resolved' \
                        or not rec.get('source_name') \
                        or rec.get('workbook_pin') != wpin:
                    fail(2, f'payload partial game {gid}: a '
                            'source-resolved label lacks the '
                            'source name or carries a '
                            'workbook pin other than the '
                            'manifest pin (Q7)')
        if labeled:
            srb = b.get('source_resolved_register') or {}
            if not srb.get('register_sha256') \
                    or not srb.get('sunset_condition') \
                    or not str(srb.get('result', '')) \
                    .startswith('pass'):
                fail(2, 'payload labels records '
                        'source-resolved but carries no '
                        'pinned exceptions-register block '
                        'with its sunset condition (Q7)')
    print(f'PAYLOAD_OK rows={len(rows)} digest={d[:16]} '
          f"dataset={b['dataset_key']}")
    return p


# ----------------------------------------------------------------
# L0 — registration + run-state inspection (read-only)
# ----------------------------------------------------------------
def l0(p):
    user = q1('SELECT current_user')
    print('CURRENT_USER', user)
    if user != IMPORTER:
        fail(2, f'connected as {user}, not the importer login')
    b = p['batch']
    sf = psql('SELECT source_file_id, league, data_class, '
              'origin_kind, notes FROM imports.source_file '
              'WHERE content_hash_sha256 = '
              + sql_str(b['manifest_sha256'])).strip()
    sf_rows = [l.split('\t') for l in sf.splitlines() if l]
    if len(sf_rows) != 1:
        fail(2, f'source registration lookup returned '
                f'{len(sf_rows)} rows — an unregistered source '
                'stops the load')
    sfid, league, dclass, okind, notes_t = sf_rows[0]
    notes = json.loads(notes_t)
    if league != 'KBO' or dclass != 'real_shadow' \
            or okind != 'nightly_backfill':
        fail(2, 'source registration shape mismatch')
    if notes.get('dataset_key') != b['dataset_key'] \
            or notes.get('mapping_spec', {}).get('sha256') \
            != PIN_SPEC \
            or notes.get('staged_set_digest') \
            != b['staged_set_digest']:
        fail(2, 'source registration pins do not match the '
                'payload (dataset key / spec / set digest)')
    print('L0_SOURCE_OK', sfid)
    run = psql('SELECT import_run_id, status FROM '
               'imports.import_run WHERE source_file_id = '
               + sql_str(sfid) + ' AND mapping_spec_hash = '
               + sql_str(PIN_SPEC)).strip()
    run_rows = [l.split('\t') for l in run.splitlines() if l]
    if len(run_rows) > 1:
        fail(2, f'{len(run_rows)} runs exist for this batch key '
                '— at most one is permitted')
    existing = run_rows[0] if run_rows else None
    return sfid, existing


def run_state(run_id, expected_rows):
    staged = int(q1('SELECT count(*) FROM imports.staging_row '
                    'WHERE import_run_id = '
                    + sql_str(run_id) + '::uuid'))
    recon = int(q1('SELECT count(*) FROM '
                   'imports.reconciliation_report WHERE '
                   'import_run_id = ' + sql_str(run_id) + '::uuid'))
    vals = int(q1('SELECT count(*) FROM imports.row_validation '
                  'rv JOIN imports.staging_row sr ON '
                  'sr.staging_row_id = rv.staging_row_id WHERE '
                  'sr.import_run_id = ' + sql_str(run_id)
                  + '::uuid'))
    return staged, recon, vals


def classify(status, staged, recon, vals, expected_rows):
    if status == 'quarantined':
        return 'refused_quarantined'
    if status != 'registered':
        return 'fail_state'
    if staged == 0 and recon == 0 and vals == 0:
        return 'resume_stage'
    if staged == expected_rows and recon == 0 and vals == 0:
        return 'resume_evidence'
    if staged == expected_rows and recon == 1 \
            and vals == expected_rows:
        return 'already_present'
    return 'fail_state'


# ----------------------------------------------------------------
# live derivation inputs
# ----------------------------------------------------------------
def live_roster(p):
    """Live roster state, verified against the payload's
    pinned roster snapshot (rev7, ChatGPT ruling 2026-12-13
    Section 4).

    The snapshot's ENTRIES (name, team, pcode-or-None) are
    the identity evidence; production state enters as
    verification, never as a substitute:
      * every entry name must exist among baseball players
        (snapshot/DB drift is fail-closed, as before);
      * an entry carrying a pcode must be live-linked,
        through core.external_identity under
        official_kbo_registry, to exactly one player of that
        name — a missing, multiplied or name-disagreeing
        link stops the load;
      * a batch pcode with a first-link determination may be
        live-linked only to the determined player; a batch
        pcode with neither a snapshot entry nor a first-link
        determination must have NO live link (the snapshot
        the payload was built against resolved it
        proposed_new; a link that appeared since is drift,
        and the batch must be rebuilt against a fresh
        snapshot);
      * registry conflicts (a pcode linked to more than one
        player; a player linked to more than one pcode) are
        reported globally and stop the load for any identity
        they touch (batch pcodes, first-link pcodes, entry
        pcodes);
      * duplicate player names are REPORTED
        (ROSTER_DUPLICATE_REPORT) and never by themselves
        block the batch.

    Returns (entries, entry_player, by_name, by_pcode).
    entry_player maps an entry to its uniquely attributable
    player_id, or None when attribution is not unique; only
    an identity that resolves matched against such an entry
    stops, at candidate attribution in derive_live."""
    b = p['batch']
    entries = set()
    for x in b['roster']:
        pc = x[2] if len(x) > 2 else None
        entries.add((x[0], x[1], pc or None))
    out = psql("SELECT player_id, canonical_full_name FROM "
               "core.player WHERE sport_key = 'baseball' "
               "ORDER BY canonical_full_name")
    by_name = {}
    by_id = {}
    for line in out.strip().splitlines():
        if not line:
            continue
        pid, name = line.split('\t')
        by_name.setdefault(name, []).append(pid)
        by_id[pid] = name
    out = psql('SELECT external_id, entity_id FROM '
               'core.external_identity WHERE provider_id = '
               + sql_str(OFFICIAL_PROVIDER) + "::uuid AND "
               "entity_kind = 'player'")
    by_pcode = {}
    by_player = {}
    for line in out.strip().splitlines():
        if not line:
            continue
        ext, ent = line.split('\t')
        if ent not in by_id:
            fail(2, f'registry pcode {ext} is linked to an '
                    'entity that is not a known baseball '
                    'player')
        by_pcode.setdefault(ext, []).append(ent)
        by_player.setdefault(ent, []).append(ext)
    conflicts = []
    for pc in sorted(by_pcode):
        ids = sorted(set(by_pcode[pc]))
        if len(ids) > 1:
            conflicts.append({'kind': 'pcode_multiply_linked',
                              'pcode': pc, 'players': ids})
    for pid in sorted(by_player):
        pcs = sorted(set(by_player[pid]))
        if len(pcs) > 1:
            conflicts.append({'kind': 'player_multiply_linked',
                              'player_id': pid,
                              'player': by_id[pid],
                              'pcodes': pcs})
    for c in conflicts:
        print('ROSTER_REGISTRY_CONFLICT', canon(c))
    dup_names = {n: ids for n, ids in by_name.items()
                 if len(ids) > 1}
    for n in sorted(dup_names):
        print('ROSTER_DUPLICATE_REPORT', canon({
            'name': n,
            'players': [{'player_id': pid,
                         'pcodes': sorted(
                             set(by_player.get(pid, [])))}
                        for pid in sorted(dup_names[n])]}))
    print(f'ROSTER_DUPLICATE_NAMES {len(dup_names)} '
          '(reported; not by itself blocking)')
    ident = b.get('identity') or {}
    batch_pcodes = set(
        (ident.get('pcode_by_row') or {}).values())
    first_link = {k: tuple(v) for k, v in
                  (ident.get('first_link') or {}).items()}
    entry_pcodes = {pc for _n, _t, pc in entries if pc}
    relevant = batch_pcodes | set(first_link) | entry_pcodes
    for c in conflicts:
        keys = {c['pcode']} if 'pcode' in c \
            else set(c['pcodes'])
        if keys & relevant:
            fail(2, 'registry conflict touches this batch: '
                    + canon(c))
    entry_player = {}
    for n, t, pc in sorted(
            entries, key=lambda e: (e[0], e[1], e[2] or '')):
        if n not in by_name:
            fail(2, f'roster snapshot name {n!r} has no '
                    'core.player — snapshot/DB drift')
        if pc:
            ids = sorted(set(by_pcode.get(pc, [])))
            if len(ids) != 1:
                fail(2, f'roster entry pcode {pc} ({n}, {t}): '
                        f'the live registry links it to '
                        f'{len(ids)} players — snapshot/DB '
                        'drift or a multiply linked pcode')
            if by_id[ids[0]] != n:
                fail(2, f'roster entry pcode {pc}: the live '
                        f'registry links it to '
                        f'{by_id[ids[0]]!r}, the snapshot entry '
                        f'says {n!r} — snapshot/DB drift')
            entry_player[(n, t, pc)] = ids[0]
    claimed = set(entry_player.values())
    for n, t, pc in sorted(
            entries, key=lambda e: (e[0], e[1], e[2] or '')):
        if pc:
            continue
        pool = [pid for pid in by_name[n] if pid not in claimed]
        entry_player[(n, t, None)] = pool[0] \
            if len(pool) == 1 else None
    for pc in sorted(batch_pcodes | set(first_link)):
        if pc in entry_pcodes:
            continue
        ids = sorted(set(by_pcode.get(pc, [])))
        if pc in first_link:
            if ids and (len(ids) != 1
                        or by_id[ids[0]] != first_link[pc][0]):
                fail(2, f'first-link pcode {pc}: the live '
                        'registry links it to '
                        f'{[by_id[i] for i in ids]} — not the '
                        'determined player '
                        f'{first_link[pc][0]!r}')
        elif ids:
            fail(2, f'batch pcode {pc} is live-linked to '
                    f'{by_id[ids[0]]!r} but the pinned '
                    'snapshot carries no registry entry or '
                    'first-link determination for it — '
                    'snapshot/DB drift; rebuild the batch '
                    'against a fresh snapshot')
    return entries, entry_player, by_name, by_pcode


def promoted_game_sets(p):
    """Promoted-dataset game sets, from the payload's pinned
    batch-preparation snapshot. The importer login has NO
    SELECT on imports.dataset_promotion (the M4-A grant pattern
    excludes it deliberately), so the loader must never query
    it: like the roster snapshot, the promoted-pool state is an
    owner-side fact that enters through the pinned payload and
    is verified for consistency, not reached for live. (The
    first version of this loader queried dataset_promotion
    directly and died on the grant — the same defect class the
    K2 loader hit in production.)"""
    sets = {k: set(v) for k, v in
            (p['batch'].get('promoted_game_sets') or {}).items()}
    sets.pop(p['batch']['dataset_key'], None)
    return sets


def readback_rows(run_id):
    out = psql('SELECT staging_row_id, row_index, sheet_name, '
               'row_kind, raw_row, row_hash_sha256 FROM '
               'imports.staging_row WHERE import_run_id = '
               + sql_str(run_id) + '::uuid ORDER BY row_index')
    rows = []
    for line in out.strip().splitlines():
        if not line:
            continue
        parts = line.split('\t')
        raw = json.loads(parts[4])
        rows.append({'staging_row_id': parts[0],
                     'row_index': int(parts[1]),
                     'sheet_name': parts[2],
                     'row_kind': parts[3], 'raw_row': raw,
                     'cells': raw['cells'],
                     'mykbo_game_id': int(raw['mykbo_game_id']),
                     'row_hash_sha256': parts[5]})
    return rows


def derive_live(p, rows, live):
    entries, entry_player, by_name, by_pcode = live
    b = p['batch']
    ident = b.get('identity') or {}
    pcode_by_row = {int(k): v for k, v in
                    (ident.get('pcode_by_row') or {}).items()}
    first_link = {k: tuple(v) for k, v in
                  (ident.get('first_link') or {}).items()}
    promoted = promoted_game_sets(p)
    game_key_map = {int(k): v for k, v in b['game_keys'].items()}
    recovery_context = None
    rg = b.get('recovery_gate') or {}
    if rg.get('games'):
        recovery_context = {
            gid: spec['r4_variant']
            for gid, spec in rg['games'].items()}
    # rev4: a recovery-dataset source-failure return carries
    # its R-GATE block (and the R4 variant) inside the
    # source_failure_return_gate block instead.
    sfb = b.get('source_failure_return_gate') or {}
    for gid, ent in (sfb.get('games') or {}).items():
        rg2 = ent.get('recovery_gate') or {}
        if rg2.get('r4_variant'):
            recovery_context = {
                **(recovery_context or {}),
                gid: rg2['r4_variant']}
    partial_context = None
    pg = b.get('partial_gate') or {}
    if pg.get('games'):
        partial_context = {'games': {}, 'exclusions': {}}
        for gid, g in pg['games'].items():
            partial_context['games'][gid] = {
                'existing_keys': g['existing_records'],
                'existing_count': len(g['existing_records']),
                'declared_existing_sums':
                    g.get('declared_existing_sums'),
                'declared_totals': g.get('declared_totals')}
        qg = b.get('quarantine_gate') or {}
        for e in qg.get('exclusions') or []:
            uc = e['declared_universe_counts']
            partial_context['exclusions'][str(e['game_id'])] = {
                'reason_code': e['reason_code'],
                'declared_universe_records':
                    uc['hitters'] + uc['pitchers']}
    derived, hard = derive(rows, entries, pcode_by_row,
                           first_link, {}, promoted,
                           game_key_map, recovery_context,
                           partial_context)
    if hard:
        fail(2, 'identity hard errors: ' + '; '.join(hard))
    # Candidate attribution (rev7): every matched identity
    # must name the ONE warehouse player it resolved to. The
    # attribution follows the recorded method — the registry
    # link for a pcode match, the determined/live-linked
    # player for a first-link match, the single plausible
    # entry's player for a name+team match — and stops the
    # load when the warehouse data cannot attribute uniquely.
    candidates = {}
    for label, idn in derived['identities'].items():
        if idn['outcome'] != 'matched':
            continue
        parts = label.split('|')
        n, t = parts[0], parts[1]
        pc = parts[2][len('pcode:'):] if len(parts) > 2 \
            else None
        method = idn['method']
        cand = None
        if method == 'pcode_registry':
            cand = entry_player.get((n, t, pc))
        elif method == 'first_link':
            ids = sorted(set(by_pcode.get(pc, [])))
            if len(ids) == 1:
                cand = ids[0]
            elif len(by_name.get(n, [])) == 1:
                cand = by_name[n][0]
            else:
                cand = entry_player.get((n, t, None))
        else:  # name_team: the single plausible entry
            for e in entries:
                if e[0] == n and e[1] == t:
                    cand = entry_player.get(e)
                    break
        if not cand:
            fail(2, f'matched identity {label} (method '
                    f'{method}) has no uniquely attributable '
                    'candidate player — stopping')
        candidates[label] = cand
    return derived, pcode_by_row, first_link, candidates


def check_derived(p, derived):
    if canon(derived) != canon(p['derived']):
        fail(2, 'live re-derivation differs from the payload '
                'derived block — expectations are verified, '
                'not forced; stopping')
    print('DERIVED_MATCHES_PAYLOAD gates:', derived['gates'])
    print('IDENTITY_OUTCOMES', derived['counts']['identities'],
          'rows_by_outcome', derived['counts']['rows_by_outcome'])


# ----------------------------------------------------------------
# supersession (live, against the quarantined run)
# ----------------------------------------------------------------
def supersession_checks(p, new_rows):
    b = p['batch']
    sup = b['supersession']
    sf = psql('SELECT source_file_id FROM imports.source_file '
              'WHERE content_hash_sha256 = '
              + sql_str(sup['supersedes_manifest_sha256'])).strip()
    if not sf:
        fail(2, 'superseded source registration not found')
    sup_source = sf.splitlines()[0]
    run = psql('SELECT import_run_id, status FROM '
               'imports.import_run WHERE source_file_id = '
               + sql_str(sup_source) + ' AND mapping_spec_hash = '
               + sql_str(PIN_SPEC)).strip()
    run_rows = [l.split('\t') for l in run.splitlines() if l]
    if len(run_rows) != 1:
        fail(2, f'superseded run lookup returned '
                f'{len(run_rows)} rows')
    sup_run, sup_status = run_rows[0]
    if sup_status != 'quarantined':
        fail(2, f'superseded run status is {sup_status}, not '
                'quarantined — a superseding batch may only '
                'follow a quarantined run')
    print('SUPERSEDED_RUN', sup_run, 'quarantined')
    old = readback_rows(sup_run)
    if len(old) != len(new_rows):
        fail(2, 'superseded run row count differs from the '
                'superseding payload')
    d = set_digest([(r['row_index'], r['row_hash_sha256'])
                    for r in old])
    if d != sup['superseded_set_digest']:
        fail(2, 'superseded run read-back digest mismatch — '
                'its evidence is not in the expected state')
    print('SUPERSEDED_DIGEST_OK', d[:16])
    changed_pairs = set()
    for entry in sup.get('changed_artifacts', []):
        pair = entry.split(' -> ')
        if len(pair) == 2:
            changed_pairs.add((pair[0], pair[1]))
    diff = []
    for o, n in zip(old, new_rows):
        if o['row_hash_sha256'] == n['row_hash_sha256']:
            continue
        diff.append(o['row_index'])
        oc, nc = o['raw_row'], n['raw_row']
        for k in set(oc) | set(nc):
            if k == 'cells':
                continue
            if oc.get(k) != nc.get(k):
                if k != 'source_file' or \
                        (o['sheet_name'], n['sheet_name']) \
                        not in changed_pairs:
                    fail(2, f"row {o['row_index']}: unapproved "
                            f'envelope change in {k}')
        celldiff = {k for k in set(oc['cells']) | set(nc['cells'])
                    if oc['cells'].get(k) != nc['cells'].get(k)}
        if not celldiff <= {'Notes'}:
            fail(2, f"row {o['row_index']}: unapproved cell "
                    f'changes {sorted(celldiff)}')
    if diff != sup['changed_row_indexes']:
        fail(2, f'supersession live diff {diff} != payload '
                f"changed set {sup['changed_row_indexes']}")
    print(f'SUPERSESSION_DIFF_OK changed={diff} '
          f'identical={len(new_rows) - len(diff)} '
          '(envelope: declared artifact pointers only; '
          'cells: Notes only)')
    return sup_run, old


def supersession_accounting(old_derived, new_derived):
    """Mechanical identity accounting between the superseded
    run's outcomes and the superseding run's: every identity
    added, removed, or outcome-changed is listed; the count
    arithmetic must close exactly."""
    old_i = old_derived['identities']
    new_i = new_derived['identities']
    changes = []
    for label in sorted(set(old_i) | set(new_i)):
        o = old_i.get(label, {}).get('outcome')
        n = new_i.get(label, {}).get('outcome')
        if o != n:
            changes.append({'identity': label, 'from': o,
                            'to': n})
    oc, nc = old_derived['counts']['identities'], \
        new_derived['counts']['identities']
    arith = {
        'distinct': nc['distinct'] - oc['distinct'],
        'matched': nc['matched'] - oc['matched'],
        'proposed_new': nc['proposed_new'] - oc['proposed_new'],
        'ambiguous': nc['ambiguous'] - oc['ambiguous']}
    net = Counter()
    for c in changes:
        if c['from'] is None:
            net['distinct'] += 1
            net[c['to']] += 1
        elif c['to'] is None:
            net['distinct'] -= 1
            net[c['from']] -= 1
        else:
            net[c['from']] -= 1
            net[c['to']] += 1
    explained = all(net[k] == arith[k] for k in arith)
    return {'changes': changes, 'arithmetic': arith,
            'fully_explained': explained}


# ----------------------------------------------------------------
# writes
# ----------------------------------------------------------------
def register_run(p, sfid):
    b = p['batch']
    run_id = str(uuid.uuid4())
    notes = {'dataset_key': b['dataset_key'],
             'approval': 'KBO cadence lane step 1 drill '
                         '(isolated); production runs carry '
                         'their gate approval here',
             'research_only': True, 'research_eligible': False,
             'restriction': b['restriction'],
             'batch_key': {
                 'manifest_sha256': b['manifest_sha256'],
                 'manifest_kind': b['manifest_kind'],
                 'games': b['games'],
                 'counts': b['manifest_counts'],
                 'staged_set_digest': b['staged_set_digest'],
                 'mapping_spec': 'kbo_backfill v2',
                 'mapping_spec_sha256': PIN_SPEC,
                 'loader_version': LOADER_VERSION}}
    if b.get('supersession'):
        notes['supersedes_manifest_sha256'] = \
            b['supersession']['supersedes_manifest_sha256']
    psql('INSERT INTO imports.import_run (import_run_id, '
         'source_file_id, league, mapping_spec_name, '
         'mapping_spec_version, mapping_spec_hash, status, '
         'started_at_utc, notes) VALUES ('
         + sql_str(run_id) + '::uuid, ' + sql_str(sfid)
         + "::uuid, 'KBO', 'kbo_backfill', 'v2', "
         + sql_str(PIN_SPEC) + ", 'registered', now(), "
         + sql_json(notes) + ')')
    print('L1_RUN_REGISTERED', run_id)
    return run_id


def stage_rows(p, run_id):
    stmts = ['BEGIN;']
    for r in p['rows']:
        stmts.append(
            'INSERT INTO imports.staging_row (staging_row_id, '
            'import_run_id, row_index, sheet_name, row_kind, '
            'raw_row, row_hash_sha256, data_class, '
            'staged_at_utc) VALUES ('
            + sql_str(str(uuid.uuid4())) + '::uuid, '
            + sql_str(run_id) + '::uuid, ' + str(r['row_index'])
            + ', ' + sql_str(r['sheet_name']) + ', '
            + sql_str(r['row_kind']) + ', '
            + sql_json(r['raw_row']) + ', '
            + sql_str(r['row_hash_sha256'])
            + ", 'real_shadow', now());")
    stmts.append('COMMIT;')
    psql('\n'.join(stmts))
    print(f'L2_STAGED {len(p["rows"])} rows (single transaction)')


def verify_staged(p, run_id):
    rb = readback_rows(run_id)
    if len(rb) != len(p['rows']):
        fail(2, f'read-back returned {len(rb)} rows')
    exp = {r['row_index']: r for r in p['rows']}
    for x in rb:
        e = exp[x['row_index']]
        if x['row_hash_sha256'] != e['row_hash_sha256'] \
                or row_hash(x['raw_row']) != x['row_hash_sha256'] \
                or canon(x['raw_row']) != canon(e['raw_row']) \
                or x['sheet_name'] != e['sheet_name'] \
                or x['row_kind'] != e['row_kind']:
            fail(2, f"read-back mismatch at row_index "
                    f"{x['row_index']}")
    d = set_digest([(x['row_index'], x['row_hash_sha256'])
                    for x in rb])
    if d != p['batch']['staged_set_digest']:
        fail(2, 'read-back set digest mismatch')
    print(f'READBACK_VERIFIED {len(rb)} rows, set digest {d[:16]}')
    return rb


def ambiguity_stop(p):
    """rev8 ambiguity stop, payload layer (ChatGPT ruling
    2026-12-13, Section 4): refuse before any database
    contact when the payload's pinned derived block
    carries a resolution-conflict ambiguous identity —
    the rev8 builder refuses such a batch, so a payload
    carrying one was built around the stop. Names each
    identity and its conflict."""
    stop = resolution_conflict_identities(p['derived'])
    if stop:
        fail(2, 'AMBIGUITY_STOP: payload carries '
                'resolution-conflict ambiguous identities '
                '(rev8 ambiguity stop): ' + '; '.join(
                    f'identity {label} ({conflict})'
                    for label, conflict in stop))


def reconciliation_verdict(gates_map, derived):
    """The reconciliation verdict rule (rev8): 'blocked'
    when any gate in gates_map fails OR the derived block
    carries a resolution-conflict ambiguous identity;
    else 'pass'. write_evidence and do_verify share this
    one implementation so the written row and the
    read-back expectation cannot drift."""
    if any(v == 'fail' for v in gates_map.values()):
        return 'blocked'
    if resolution_conflict_identities(derived):
        return 'blocked'
    return 'pass'


def write_evidence(p, run_id, rows, derived, candidates,
                   pcode_by_row, first_link, sup_info):
    b = p['batch']
    flg = b.get('first_link_gate') or {}
    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    gates_all = {'V0': 'pass', 'V1': 'pass', 'V2': 'pass',
                  'V3': derived['gates']['V3'],
                  'V4': derived['gates']['V4'],
                  'V4_disjoint': derived['gates']['V4_disjoint'],
                  'V5': derived['gates']['V5_rows'],
                  'V6': 'pass', 'V7': derived['gates']['V7']}
    if 'V5_game_level' in derived['gates']:
        gates_all['V5_game_level'] = \
            derived['gates']['V5_game_level']
    # NOT_CHECKED (Q8) is recorded, never counted as pass and
    # never silently dropped: it does not block the load, but
    # it is listed in the reconciliation detail. A 'fail'
    # anywhere blocks, exactly as before.
    not_checked = sorted(k for k, v in gates_all.items()
                         if v == 'NOT_CHECKED')
    for gid, g in (b.get('partial_gate') or {}) \
            .get('games', {}).items():
        for ck, val in (g.get('checks') or {}).items():
            if str(val).startswith('NOT_CHECKED'):
                not_checked.append(f'partial game {gid}: {ck}')
    all_pass = all(v != 'fail' for v in gates_all.values())
    # rev8: a resolution-conflict ambiguous identity blocks
    # the verdict even when every V-gate passes (the ruling's
    # stop at the verdict layer; reachable only for a run
    # staged before the stop existed — the payload-layer
    # stop in do_load refuses such payloads before staging).
    amb_stop = resolution_conflict_identities(derived)
    verdict = reconciliation_verdict(gates_all, derived)
    stmts = ['BEGIN;']
    vals = []
    for r in rows:
        g = derived['row_gates'][str(r['row_index'])]
        ok = all(v == 'pass' for v in g.values())
        detail = {'spec': 'kbo_backfill v2', 'row_gates': g,
                  'batch_gates': gates_all,
                  'lane': 'kbo_cadence',
                  'run_disposition': 'evidence_complete_pending_'
                                     'owner_closeout'}
        vals.append('(' + ', '.join([
            sql_str(str(uuid.uuid4())) + '::uuid',
            sql_str(r['staging_row_id']) + '::uuid',
            sql_str('result_consistency'),
            sql_str('pass' if ok else 'fail'),
            sql_str('accepted' if ok else 'quarantined'),
            sql_json(detail),
            sql_str(now) + '::timestamptz']) + ')')
    stmts.append(
        'INSERT INTO imports.row_validation (validation_id, '
        'staging_row_id, check_kind, status, disposition, '
        'detail, checked_at_utc) VALUES ' + ', '.join(vals) + ';')
    vals = []
    for r in rows:
        c = r['cells']
        name = c.get('player') or c.get('pitcher')
        pc = pcode_by_row.get(r['row_index'])
        label = f'{name}|{c["team"]}' + (f'|pcode:{pc}' if pc
                                         else '')
        ident = derived['identities'][label]
        oc = ident['outcome']
        cand = 'NULL'
        # rev7: the stored evidence IS the derivation's
        # resolution record — method, the evidence used, and
        # the plausible-player count — plus the narrative
        # basis for the method that produced the outcome.
        ev = {'identity_key': label,
              'method': ident['method'],
              'evidence': ident['evidence'],
              'plausible_players': ident['plausible_players'],
              'identity_rows': len(ident['rows'])}
        if 'conflict' in ident:
            ev['conflict'] = ident['conflict']
        if pc:
            ev['pcode'] = pc
        if oc == 'matched':
            cand = sql_str(candidates[label]) + '::uuid'
            ev['outcome'] = 'matched'
            if ident['method'] == 'first_link':
                ev['basis'] = ('spec v2 first-link determination '
                               '(source identity manifest): the '
                               'manifest asserts this pcode '
                               'belongs to the existing roster '
                               'player on name-independent '
                               'official-record evidence; the '
                               'staged-line fingerprint was '
                               'verified against the staged row '
                               '(Leg A); Leg B (rev5): the '
                               'determination\'s quoted '
                               'game-13988 defining line was '
                               'verified field by field against '
                               'the pinned M4 defining-line '
                               'extract (sha256 '
                               + str(flg.get('extract_sha256'))
                               + ') recorded in the payload '
                               'first_link_gate block; the link '
                               'row is created only at promotion')
            elif ident['method'] == 'pcode_registry':
                ev['basis'] = ('official pcode on the staged '
                               'rows resolves through the '
                               'registry entries (roster '
                               'snapshot, verified live against '
                               'core.external_identity under '
                               'official_kbo_registry) to '
                               'exactly one player whose '
                               '(name, team) evidence agrees '
                               '(rev8 pcode resolution); '
                               'candidate_entity_id recorded')
            else:
                ev['basis'] = ('exact (name, team) match '
                               'against the batch roster '
                               'snapshot; exactly one plausible '
                               'player for that (name, team) '
                               'in the rev8 roster entry model '
                               '(entries distinguished by '
                               'pcode are distinct players); '
                               'candidate_entity_id recorded; '
                               'the external-identity link is '
                               'created only at promotion')
        elif oc == 'proposed_new':
            ev['outcome'] = 'proposed_new_player'
            if pc:
                ev['basis'] = ('official pcode assigned by the '
                               'source identity manifest; no '
                               'registry entry, no live link '
                               'and no first-link determination '
                               '— proposed new player to be '
                               'created with this pcode link '
                               'at promotion')
            else:
                ev['basis'] = ('no roster player with this '
                               'identity key; proposed new '
                               'player, created only at '
                               'promotion (recorded as '
                               'unresolved per the '
                               'identity_resolution status '
                               'vocabulary)')
        else:
            ev['outcome'] = 'ambiguous'
            conflict = ident.get('conflict')
            if conflict == 'multiple_plausible_players':
                ev['basis'] = ('identity cannot be attributed '
                               'uniquely: more than one '
                               'plausible roster player for '
                               'this (name, team) in the rev8 '
                               'roster entry model; under the '
                               'rev8 ambiguity stop the batch '
                               'is refused at build and stopped '
                               'at load, and a run carrying '
                               'this identity cannot reconcile '
                               'to a pass (verdict blocked)')
            elif conflict in ('multiply_linked_pcode',
                              'pcode_player_disagreement'):
                ev['basis'] = ('identity cannot be attributed '
                               'uniquely: the pcode registry '
                               'evidence conflicts (see the '
                               'recorded conflict and evidence); '
                               'under the rev8 ambiguity stop '
                               'the batch is refused at build '
                               'and stopped at load, and a run '
                               'carrying this identity cannot '
                               'reconcile to a pass (verdict '
                               'blocked)')
            elif conflict == 'first_link_disagreement':
                ev['basis'] = ('identity cannot be attributed '
                               'uniquely: the first-link '
                               'determination names a different '
                               'player than the staged rows '
                               '(see the recorded conflict and '
                               'evidence); the disagreement is '
                               'a derive hard error, which stops '
                               'the load at live re-derivation; '
                               'the identity is never '
                               'attributed')
            elif conflict == 'pcode_claimed_but_absent':
                ev['basis'] = ('identity cannot be attributed '
                               'uniquely: the source evidence '
                               'claims a pcode for this player '
                               'but the staged rows carry none; '
                               'under the rev8 ambiguity stop '
                               'the batch is refused at build '
                               'and stopped at load, and a run '
                               'carrying this identity cannot '
                               'reconcile to a pass (verdict '
                               'blocked)')
            elif conflict == 'v4_duplicate_key_collision':
                ev['basis'] = ('identity cannot be attributed '
                               'uniquely: its rows collide on '
                               'the spec v2 duplicate key '
                               '(game, team, identity key, row '
                               'kind), so the batch itself '
                               'cannot say which person each '
                               'row is; the V4 gate fails on '
                               'the collided rows and the run '
                               'cannot reconcile to a pass')
            else:
                ev['basis'] = ('identity cannot be attributed '
                               'uniquely: the roster carries '
                               'this name under another team '
                               '(the retained name-and-team '
                               'evidence rule); the identity is '
                               'recorded ambiguous and is never '
                               'attributed; this ambiguity '
                               'alone does not block '
                               'reconciliation — the run\'s '
                               'verdict is governed by the '
                               'batch gates')
        vals.append('(' + ', '.join([
            sql_str(str(uuid.uuid4())) + '::uuid',
            sql_str(r['staging_row_id']) + '::uuid',
            sql_str('player'), sql_str(name),
            sql_str(STATUS_MAP[oc]), cand, sql_json(ev),
            sql_str(now) + '::timestamptz',
            sql_str(LOADER_VERSION)]) + ')')
    stmts.append(
        'INSERT INTO imports.identity_resolution (resolution_id, '
        'staging_row_id, entity_kind, source_name, '
        'resolution_status, candidate_entity_id, evidence, '
        'resolved_at_utc, resolved_by) VALUES '
        + ', '.join(vals) + ';')
    counts = derived['counts']
    accepted = sum(1 for r in rows
                   if all(v == 'pass' for v in
                          derived['row_gates']
                          [str(r['row_index'])].values()))
    detail = {
        'dataset_key': b['dataset_key'], 'lane': 'kbo_cadence',
        'run_outcome': (
            'reconciled' if verdict == 'pass'
            else 'blocked_ambiguity_stop' if all_pass
            else 'blocked_gate_failure'),
        'gates': gates_all,
        'batch_gate_evidence': b['batch_gate_evidence'],
        'dispute_gate': b['dispute_gate'],
        'recovery_gate': b.get('recovery_gate'),
        'partial_gate': b.get('partial_gate'),
        'quarantine_gate': b.get('quarantine_gate'),
        'source_failure_return_gate': b.get(
            'source_failure_return_gate'),
        'source_resolved_register': b.get(
            'source_resolved_register'),
        'roster_duplicate_report': b.get(
            'roster_duplicate_report'),
        'identity_resolution_model': (
            'rev8 pcode-aware roster entries (kept distinct '
            'by pcode); method, evidence and plausible-player '
            'count recorded per identity in the '
            'identity_resolution evidence'),
        'batch_completeness': b.get('batch_completeness',
                                    'complete'),
        'checks_not_checked': not_checked,
        'provenance_counts': derived['counts'].get(
            'provenance'),
        'v5_game_crosscheck': b['v5_game_crosscheck'],
        'identity_accounting': {
            'distinct': counts['identities']['distinct'],
            'matched': counts['identities']['matched'],
            'proposed_new': counts['identities']['proposed_new'],
            'ambiguous': counts['identities']['ambiguous'],
            'note': 'identities_unresolved column carries the '
                    'proposed_new count (schema vocabulary); '
                    'proposed-new is a resolved outcome — the '
                    'player is created only at promotion'},
        'counts': {'source': len(rows), 'staged': len(rows),
                   'validated': len(rows), 'accepted': accepted,
                   'rejected': 0,
                   'quarantined': len(rows) - accepted},
        'restriction': b['restriction']}
    if amb_stop:
        detail['ambiguity_stop'] = {
            'rule': 'rev8 ambiguity stop (ChatGPT ruling '
                    '2026-12-13, Section 4): a '
                    'resolution-conflict ambiguous identity '
                    'blocks reconciliation even when every '
                    'V-gate passes',
            'identities': [{'identity': label,
                            'conflict': conflict}
                           for label, conflict in amb_stop]}
    if sup_info:
        detail['supersession'] = sup_info
    stmts.append(
        'INSERT INTO imports.reconciliation_report (report_id, '
        'import_run_id, source_manifest_counts, staged_count, '
        'validated_count, accepted_count, rejected_count, '
        'quarantined_count, identities_matched, '
        'identities_ambiguous, identities_unresolved, '
        'unexplained_delta, verdict, detail, created_at_utc) '
        'VALUES (' + ', '.join([
            sql_str(str(uuid.uuid4())) + '::uuid',
            sql_str(run_id) + '::uuid',
            sql_json({'hitters': b['manifest_counts']['hitters'],
                      'pitchers': b['manifest_counts']
                      ['pitchers'],
                      'rows': b['manifest_counts']['rows'],
                      'identities': counts['identities']
                      ['distinct'],
                      'games': len(b['games'])}),
            str(len(rows)), str(len(rows)), str(accepted), '0',
            str(len(rows) - accepted),
            str(counts['identities']['matched']),
            str(counts['identities']['ambiguous']),
            str(counts['identities']['proposed_new']), '0',
            sql_str(verdict), sql_json(detail),
            sql_str(now) + '::timestamptz']) + ');')
    stmts.append('COMMIT;')
    psql('\n'.join(stmts))
    print(f'VALIDATION_WRITTEN {len(rows)} '
          f'(accepted {accepted} / quarantined '
          f'{len(rows) - accepted})')
    print(f'IDENTITY_WRITTEN {len(rows)} '
          f"(matched rows {counts['rows_by_outcome'].get('matched', 0)}"
          f" / proposed-new rows "
          f"{counts['rows_by_outcome'].get('proposed_new', 0)}"
          f" / ambiguous rows "
          f"{counts['rows_by_outcome'].get('ambiguous', 0)})")
    print(f'RECONCILIATION_WRITTEN verdict={verdict} '
          'unexplained_delta=0')
    print('RUN_OUTCOME EVIDENCE_COMPLETE (status transitions '
          'are owner close-outs, not the importer)')


def evidence_phase(p, run_id, rows):
    live = live_roster(p)
    derived, pcode_by_row, first_link, candidates = \
        derive_live(p, rows, live)
    check_derived(p, derived)
    sup_info = None
    if p['batch'].get('supersession'):
        sup_run, old_rows = supersession_checks(p, rows)
        old_derived, _h = derive(
            old_rows, {tuple(x) for x in p['batch']['roster']},
            {}, {}, {}, {},
            {int(k): v for k, v in
             p['batch']['game_keys'].items()})
        acct = supersession_accounting(old_derived, derived)
        if not acct['fully_explained']:
            fail(2, 'supersession identity accounting does not '
                    'close: ' + json.dumps(acct['arithmetic']))
        sup_info = {
            'supersedes_run': sup_run,
            'superseded_set_digest': p['batch']['supersession']
            ['superseded_set_digest'],
            'changed_row_indexes': p['batch']['supersession']
            ['changed_row_indexes'],
            'identity_accounting_vs_superseded': acct}
        print('SUPERSESSION_ACCOUNTING_OK',
              json.dumps(acct['arithmetic']))
    # fingerprint verification for pcode rows (spec v2: the
    # loader verifies the manifest's asserted evidence fields
    # against the pinned artifacts it can check — here, the
    # staged read-back itself).
    ident = p['batch'].get('identity') or {}
    fps = ident.get('fingerprints') or {}
    by_index = {r['row_index']: r for r in rows}
    for idx_s, fp in fps.items():
        cells = by_index[int(idx_s)]['cells']
        for field, want in fp.items():
            if str(cells.get(field)) != want:
                fail(2, f'fingerprint mismatch at read-back row '
                        f'{idx_s} field {field}')
    if fps:
        print(f'FINGERPRINTS_OK {len(fps)} pcode rows verified '
              'against the staged read-back')
    write_evidence(p, run_id, rows, derived, candidates,
                   pcode_by_row, first_link, sup_info)


# ----------------------------------------------------------------
# modes
# ----------------------------------------------------------------
def do_load():
    p = load_payload()
    ambiguity_stop(p)
    sfid, existing = l0(p)
    expected = len(p['rows'])
    if existing:
        run_id, status = existing
        staged, recon, vals = run_state(run_id, expected)
        state = classify(status, staged, recon, vals, expected)
        print(f'EXISTING_RUN {run_id} status={status} '
              f'staged={staged} evidence={vals} recon={recon} '
              f'-> {state}')
        if state == 'already_present':
            verify_staged(p, run_id)
            print('LOAD_RESULT ALREADY_PRESENT')
            return 0
        if state == 'refused_quarantined':
            fail(2, 'the recorded run for this batch is '
                    'quarantined — it is never retried; '
                    'corrections arrive only as a superseding '
                    'batch')
        if state == 'fail_state':
            fail(2, f'unexpected run state: status={status} '
                    f'staged={staged} evidence={vals} '
                    f'recon={recon}')
        if state == 'resume_stage':
            print('RESUME_STAGE staging into the existing run')
            stage_rows(p, run_id)
            rows = verify_staged(p, run_id)
            evidence_phase(p, run_id, rows)
            print('LOAD_RESULT PASS (resumed)')
            return 0
        if state == 'resume_evidence':
            print('RESUME_EVIDENCE run already staged; writing '
                  'evidence only')
            rows = verify_staged(p, run_id)
            evidence_phase(p, run_id, rows)
            print('LOAD_RESULT PASS (resumed)')
            return 0
    # fresh: at most one non-quarantined run per dataset key
    others = psql('SELECT ir.import_run_id, ir.status FROM '
                  'imports.import_run ir JOIN '
                  'imports.source_file sf ON sf.source_file_id '
                  '= ir.source_file_id WHERE sf.notes->>'
                  "'dataset_key' = "
                  + sql_str(p['batch']['dataset_key'])
                  + ' AND ir.status <> ' + "'quarantined'").strip()
    if others:
        fail(2, 'a non-quarantined run already exists for this '
                f'dataset key: {others}')
    run_id = register_run(p, sfid)
    stage_rows(p, run_id)
    rows = verify_staged(p, run_id)
    evidence_phase(p, run_id, rows)
    print('LOAD_RESULT PASS')
    return 0


def do_selftest():
    p = load_payload()
    ambiguity_stop(p)
    sfid, existing = l0(p)
    if existing:
        run_id, status = existing
        staged, recon, vals = run_state(run_id, len(p['rows']))
        print(f'EXISTING_RUN {run_id} status={status} '
              f'staged={staged} evidence={vals} recon={recon} '
              f'-> {classify(status, staged, recon, vals, len(p["rows"]))}')
    live = live_roster(p)
    rows = [{'staging_row_id': None, 'row_index': r['row_index'],
             'sheet_name': r['sheet_name'],
             'row_kind': r['row_kind'], 'raw_row': r['raw_row'],
             'cells': r['raw_row']['cells'],
             'mykbo_game_id': r['mykbo_game_id'],
             'row_hash_sha256': r['row_hash_sha256']}
            for r in p['rows']]
    derived, _pc, _fl, _cand = derive_live(p, rows, live)
    check_derived(p, derived)
    print('SELFTEST_OK (read-only; nothing written)')
    return 0


def do_verify():
    p = load_payload()
    ambiguity_stop(p)
    sfid, existing = l0(p)
    if not existing:
        fail(2, 'no run found for this batch')
    run_id, status = existing
    print('VERIFY_RUN', run_id, 'status', status)
    rows = verify_staged(p, run_id)
    live = live_roster(p)
    derived, _pc, _fl, _cand = derive_live(p, rows, live)
    check_derived(p, derived)
    staged, recon, vals = run_state(run_id, len(p['rows']))
    rec = psql('SELECT verdict, unexplained_delta, '
               'identities_matched, identities_ambiguous, '
               'identities_unresolved FROM '
               'imports.reconciliation_report WHERE '
               'import_run_id = ' + sql_str(run_id)
               + '::uuid').strip()
    print('EVIDENCE_COUNTS validations', vals, 'reconciliations',
          recon)
    print('RECONCILIATION_ROW', rec.replace('\t', ' '))
    ic = derived['counts']['identities']
    want = f"{reconciliation_verdict(derived['gates'], derived)} 0 {ic['matched']} {ic['ambiguous']} {ic['proposed_new']}"
    if vals != len(p['rows']) or recon != 1 \
            or rec.replace('\t', ' ') != want:
        fail(4, f'evidence read-back mismatch: want [{want}]')
    print('VERIFY_OK')
    return 0


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    if mode == 'payloadcheck':
        load_payload()
        print('PAYLOADCHECK_OK')
        return 0
    if mode == 'selftest':
        return do_selftest()
    if mode == 'load':
        return do_load()
    if mode == 'verify':
        return do_verify()
    print('usage: loader.py payloadcheck|selftest|load|verify')
    return 2


if __name__ == '__main__':
    sys.exit(main())
