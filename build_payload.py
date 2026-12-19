#!/usr/bin/env python3
"""KBO cadence lane — payload builder (generic, per night).

Local, read-only against the source artifacts. Consumes ONE
nightly artifact set from the KBO backfill project
(runs/nightly-<YYYY-MM-DD>/) under spec kbo_backfill v2 and
emits the payload the lane loader stages from, plus a
registration record (the would-be imports.source_file notes
content) that the registration step pins and the loader
cross-checks — the K1/K2 pattern, generalized from one pinned
night to any eligible night.

Two batch kinds:
  * original  — manifest of record is run.json; the active
    artifact set is resolved per spec v2 section 5
    (supersession_<id>.json records are authoritative).
  * corrected — manifest of record is run.corrected-v2.json, a
    source-issued corrected manifest superseding a quarantined
    batch (spec v2 sections 2/5). Artifact files are located in
    the night directory first, then in any --extra-artifact-dir
    (the 2026-11-24 identity package lives outside the night
    directory; the corrected manifest pins every hash, so the
    location is transport, never authority).

Fail-closed discipline (nothing is written on any failure):
  * PREFLIGHT_FAIL (exit 1): hash mismatch, count mismatch,
    harness not PASS, unexplained dual artifact versions,
    closed-vocabulary violations, lineage breaks.
  * ELIGIBILITY_REFUSAL (exit 3): the night is outside the
    lane's proven scope — a priority-2 (partial) game, a
    staged_new_* artifact, a source failure, a quarantined
    game (game-level exclusion is a later build step, not
    this revision), or any overlap with the pinned conflict
    register set. Per ChatGPT's 2026-11-29 phased ruling,
    partials and disputed nights are NOT proven yet and the
    lane refuses them rather than improvising.
  * REGISTER_SET_HALT (exit 1, a PREFLIGHT_FAIL): the pinned
    register-set input is absent, does not name every required
    register (disputed_values, adjudications,
    baseline_vs_capture_conflict), or a register file is
    missing, hash-mismatched, or has no usable machine-readable
    form (Q6 ruling, 2026-12-12). The manual BVC check is an
    independent desk procedure, never a replacement for this
    gate.
  * R-GATE (rev2 defensive revision, BACKLOG_DESIGN §3.3): a
    night carrying recovery markers is REFUSED (exit 3) unless
    a pinned recovery-evidence input (--recovery-evidence)
    verifies R1-R8 for every recovered game: source-issued
    recovery record, BOTH harness logs (original FAIL and
    revalidation PASS), the named/versioned/pinned amendment
    with its approval reference, the amended outs rule encoded
    in derive.py as a narrowly keyed variant (R4), structured
    corroboration checked against the staged rows (R5),
    hash-continuous retained artifacts with no recollection
    (R6), queue corroboration (R7), and the one-recovered-game
    night cap (R8). The refusal names the missing or failing
    input. Step 1's builder had NO such gate (policy docstring
    only); this revision closes that hole.
  * R-GATE AMENDMENTS (rev6, ChatGPT ruling 2026-12-13,
    GAP-1 option (iii) + GAP-2): R1 and R3 no longer require
    lane-invented text inside the source records. R1 verifies
    the recovery FROM THE PINNED SOURCE ARTIFACTS: the
    recovery record must name the game and reference the
    original FAIL log by the reference form the record itself
    uses (its filename); the referenced FAIL log, hash-pinned,
    must record the harness FAIL (its own verdict line and
    the original fault); the revalidation PASS log,
    hash-pinned, must record a clean PASS for the game; and
    the run's quarantine history (or, on the return path, the
    return gate's verbatim citations) plus the queue row must
    corroborate the quarantine and its disposition. The
    evidence block is an index pointing to and quoting the
    pinned sources; the checks run against the sources, not
    the index's assertions. R3 identifies the amendment by
    its recorded name, its approval as recorded (approver,
    date, and the verbatim recorded statement, which must
    appear in the pinned recovery record), and the SHA-256 of
    its pinned evidence file(s). NO version string is
    required — the source supplied none and none may be
    invented (GAP-2) — and no rule_id string is required
    inside any source file: a rule identifier lives in the
    evidence block as a lane-side label, explicitly marked
    rule_label_origin='lane_side', pinned to the amendment
    hash, and keys the derive variant. If the approval or
    the rule cannot be established from the source evidence,
    the gate refuses, naming the broken link.
  * HISTORY SHAPE (rev6, ChatGPT ruling 2026-12-13):
    quarantine_history is shape-validated BEFORE any
    classification, on every build path. The source
    convention is a prose string (exactly one occurrence in
    the source tree, game 13995) or the field absent. A
    present field of any other type (list, dict, number,
    bool), or a recovery-marked game whose history is
    missing or empty, refuses with HISTORY_SHAPE_REFUSAL —
    never a silent clean classification. A history string
    carrying quarantine/recovery content routes its game
    through R-GATE detection exactly as before.
  * PCODE-AWARE ROSTER MODEL (rev7, ChatGPT ruling
    2026-12-13, Section 4): the roster snapshot is parsed as
    ENTRIES (name, team, pcode-or-None) — the CSV may carry a
    pcode column (the production snapshot does, from
    core.external_identity under official_kbo_registry);
    entries are kept distinct by pcode and never collapsed
    to (name, team) pairs. Identity resolution (derive.py,
    shared with the loader) uses pcode matching ONLY when
    the incoming identity itself carries a source-supported
    pcode, resolving through the registry entries and
    requiring exactly one player; name-only identities keep
    the name-and-team evidence rule, but count DISTINCT
    plausible players (entries distinguished by pcode are
    distinct players) and resolve ambiguous when more than
    one is plausible. Every outcome records its method, the
    evidence used, and the plausible-player count. The
    payload's roster block carries the entries (name, team,
    pcode-or-null) plus a roster_duplicate_report naming the
    entries that provably refer to more than one player —
    reported, never by itself blocking.
  * PARTIAL-GAME GATE (rev3, Q1 ruling 2026-12-12): a
    priority-2 validate-partial night is admitted ONLY through
    this gate, which has its own pinned input
    (--partial-manifest, schema kbo_partial_batch_manifest_v1)
    and a distinct partial flag, and is never shared with the
    complete-night path: without the input the rev2 refusals
    stand unchanged. The manifest is source-issued (the lane
    never constructs one) and must enumerate, per game, the
    full known record universe — the new records it names for
    staging AND the already-staged verified-existing records
    (identity keys) — with version and coverage fields. A
    missing, unpinned, or universe-incomplete manifest refuses
    the batch. The payload carries the honest-partial
    representation (BACKLOG_DESIGN §2): each game's universe
    partitioned STAGED / VERIFIED_EXISTING / EXCLUDED with
    reason codes, provenance classes counted separately, and
    the batch flagged partial so it can never be mistaken for
    complete. Declared full-game totals are accepted only when
    their meaning and source evidence are explicit in the
    manifest (Q8); a game without them records its V5
    game-level leg NOT_CHECKED, never pass.
  * QUARANTINED-GAME EXCLUSION (rev3, Q2 ruling 2026-12-12):
    inside the partial gate only, a night may proceed with a
    QUARANTINED game EXCLUDED when the source partial manifest
    identifies the exclusion (reason EXCLUDED_QUARANTINED,
    the conflict citation verbatim from the source record, and
    the pinned harness FAIL log). The excluded game is counted
    in the batch totals with its disposition, is staged zero
    rows, and stays out of the trusted path entirely —
    quarantine is never overridden. Without the
    manifest-identified exclusion the rev2 whole-night refusal
    stands. A staged_new_* artifact appearing for an excluded
    game violates the source's nothing-staged invariant and
    refuses the whole night.
  * CHRONOLOGY (rev3, Q4): every payload records a chronology
    block — each game's original position in the source queue
    and the batch's eligibility with its basis — preserving
    original queue position; the lane never reorders.
    (Recording only; no scheduler is built in this revision.)
  * SOURCE-FAILURE RETURN PATH (rev4, Q3 ruling 2026-12-12):
    a game recorded SOURCE_FAILURE / RELEASED_UNATTEMPTED in
    an earlier night is never staged from the failed attempt.
    When a LATER batch contains such a game as a normal
    record, the builder scans the source nights' own records
    for the game's prior failure history and requires a
    pinned return-basis input (--return-basis, schema
    kbo_source_failure_return_v1) declaring, per game, EVERY
    prior failure record (night + outcome + a citation
    verbatim in the original night's game detail) and the
    return basis: either (a) later_validated_batch — the game
    rides this later batch as a normal record and passes
    this batch's applicable gate — or (b) recovery_dataset —
    an independently validated recovery dataset for the
    game, which must additionally pass the rev2 R-GATE
    recovery evidence requirements (R1-R8) via
    --recovery-evidence (complete-night path only in this
    revision). A return package consisting only of source
    logs is NOT validation and refuses, naming the missing
    validation. The original failed night's record is never
    modified (the builder is read-only against the source);
    the payload's chronology block carries the return
    linkage (original position preserved, return batch
    identified).
  * DISPUTE RE-ENTRY (rev4, Q5 ruling 2026-12-12): the rev2
    register set stays the machine-readable source. A batch
    game overlapping a register is classified per register
    row: a row is resolved only on the register's own
    resolution evidence (disputed_values status in the
    resolved vocabulary, an adjudications row, or a BVC
    resolution recorded as RESOLVED*). ANY active
    (unresolved) row keeps the rev2/rev3 night-level refusal.
    A fully resolved overlap re-enters ONLY with a
    source-issued adjudication input pinned into the payload
    (--dispute-adjudication, schema
    kbo_dispute_adjudication_v1, hash-verified): per game the
    adjudication record itself, the corrected/superseding
    assignment it directs (verified against the staged rows:
    the batch must already carry the adjudicated values), a
    reason, and an effective date or ordering token. The
    outcome applies ONLY to the affected records named in
    the adjudication; whole-game coverage applies only when
    the adjudication explicitly states it — a coverage claim
    without the explicit statement is scoped down to the
    named records and the downgrade is recorded. A resolved
    dispute presented WITHOUT the adjudication input refuses,
    naming the missing adjudication.
  * SOURCE-RESOLVED EXCEPTIONS REGISTER (rev4, Q7 ruling
    2026-12-12): inside the partial gate, a verified-existing
    record is labeled source-resolved in the payload evidence
    ONLY when it is enumerated in the pinned exceptions
    register (--source-resolved-register, schema
    kbo_source_resolved_exceptions_v1): keyed narrowly by
    (game, record identity key), carrying the source name and
    the workbook pin (which must equal the partial manifest's
    workbook pin). The label states explicitly that it is NOT
    an independently verified warehouse identity. A record
    claiming source-resolved treatment without a register
    enumeration refuses. The register carries a sunset
    condition in its header: the exception lapses when a
    warehouse identity check becomes available; a register
    without the sunset condition refuses.

The derived block (V3/V4/V5/V7 row gates + identity outcomes)
is computed here from the source CSVs via derive.py, and the
loader re-derives it from the database read-back; the two must
agree exactly or the load stops.

Rev8 (ambiguity stop, ChatGPT ruling 2026-12-13 Section 4,
gap proven by REV7_AMBIGUITY_TRACE_2026-12-13.md): rev7
recorded a resolution-conflict ambiguity (a name-only row
with more than one plausible player, or pcode registry
evidence multiply linked / disagreeing / claimed-but-absent)
and still emitted the payload. This revision refuses at
preflight (AMBIGUITY_STOP, exit 3, no payload written) when
any identity in the batch carries a resolution-conflict
ambiguity, naming each identity and its conflict. The stop
applies uniformly on all three build paths (complete-night
original, corrected, and the rev3 partial gate): the
inventory in STEP8_AMBIGUITY_STOP_REPORT.md shows no
approved partial case (Dec 1 allowed case, Nov 30) carries
a resolution-conflict kind — the Dec 1 partial's ambiguous
identities are name_on_other_team, which is NOT in the stop
set — so the uniform stop changes no drilled verdict; the
partial interaction is untested-by-history and governed by
the same rule. Non-conflict ambiguity kinds keep their
prior behavior (v4_collision still fails the V4 gate;
name_on_other_team stays a recorded ambiguous outcome).
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from derive import derive, set_digest, row_hash, \
    resolution_conflict_identities  # noqa: E402

BUILDER_VERSION = 'kbo_cadence_builder_v8'
LOADER_VERSION = 'kbo_cadence_loader_v8'
REGISTER_SET_SCHEMA = 'kbo_register_set_v1'
RECOVERY_EVIDENCE_SCHEMA = 'kbo_recovery_evidence_v1'
PARTIAL_MANIFEST_SCHEMA = 'kbo_partial_batch_manifest_v1'
RETURN_BASIS_SCHEMA = 'kbo_source_failure_return_v1'
ADJUDICATION_SCHEMA = 'kbo_dispute_adjudication_v1'
SOURCE_RESOLVED_SCHEMA = 'kbo_source_resolved_exceptions_v1'
RETURN_FAILURE_OUTCOMES = ('SOURCE_FAILURE',
                           'RELEASED_UNATTEMPTED')
RETURN_BASIS_KINDS = ('later_validated_batch',
                      'recovery_dataset')
# disputed_values rows whose status is one of these are
# RESOLVED on the register's own evidence (Q5); any other
# status is an ACTIVE dispute. The vocabulary is the source
# register's current one, verified 2026-12-12: 10 rows
# STAT_VALUE_OFFICIALLY_CORROBORATED + 1 row
# STAT_VALUE_CORRECTED_TO_OFFICIAL, no other statuses.
DISPUTED_RESOLVED_STATUSES = {
    'STAT_VALUE_OFFICIALLY_CORROBORATED',
    'STAT_VALUE_CORRECTED_TO_OFFICIAL'}
EXCLUDED_QUARANTINED = 'EXCLUDED_QUARANTINED'
REQUIRED_REGISTERS = ('disputed_values', 'adjudications',
                      'baseline_vs_capture_conflict')
BVC_REGISTER = 'baseline_vs_capture_conflict'
BVC_CLASSIFICATION = 'BASELINE_VS_CAPTURE_CONFLICT'
SPEC_NAME, SPEC_VERSION = 'kbo_backfill', 'v2'
RESTRICTION = ('Research-only: no betting application, no '
               'prediction-engine connection, no redistribution '
               '(MyKBO Terms §6).')
CANON_TEAMS = {'KIA', 'LG', 'SAM', 'SSG', 'KT', 'NC', 'DOO', 'HAN',
               'LOT', 'KIW'}
DEFAULT_SPEC = os.path.expanduser(
    '~/workspace/railway-research-warehouse/'
    'KBO_BACKFILL_SPEC_V2_2026-11-24.md')
DEFAULT_SOURCE = os.path.expanduser('~/workspace/kbo-backfill')


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def roster_duplicate_report(entries):
    """Names the roster snapshot PROVES refer to more than
    one player (rev7, ChatGPT ruling 2026-12-13 Section 4):
    two or more distinct pcodes under one name, or one
    (name, team) carrying both a pcode entry and a pcode-less
    entry. Recorded in the payload batch block and reported
    by the loader; never by itself blocking."""
    by_name = {}
    for n, t, pc in entries:
        by_name.setdefault(n, []).append((t, pc))
    report = []
    for n, lst in sorted(by_name.items()):
        pcodes = {pc for _t, pc in lst if pc}
        multi = len(pcodes) > 1
        if not multi:
            shapes = {}
            for t, pc in lst:
                shapes.setdefault(t, set()).add(pc)
            multi = any(len(v) > 1 for v in shapes.values())
        if multi:
            report.append({
                'name': n,
                'players': [
                    {'team': t, 'pcode': pc}
                    for t, pc in sorted(
                        lst, key=lambda x: (x[0], x[1] or ''))]})
    return report


def fail(msg):
    print('PREFLIGHT_FAIL:', msg)
    sys.exit(1)


def refuse(msg):
    print('ELIGIBILITY_REFUSAL:', msg)
    sys.exit(3)


def ambiguity_stop_refusal(derived):
    """rev8 ambiguity stop (ChatGPT ruling 2026-12-13,
    Section 4): refuse (exit 3, no payload) when any
    identity in the derived block carries a
    resolution-conflict ambiguity, naming each identity
    and its conflict. Applied uniformly on all three
    build paths immediately after derivation. Non-conflict
    ambiguity kinds (v4_collision, name_on_other_team) do
    not refuse here — they keep their prior behavior."""
    stop = resolution_conflict_identities(derived)
    if stop:
        refuse('AMBIGUITY_STOP: resolution-conflict '
               'ambiguous identities refuse the batch '
               '(rev8 ambiguity stop): ' + '; '.join(
                   f'identity {label} ({conflict})'
                   for label, conflict in stop))


def locate(fname, search_dirs):
    for d in search_dirs:
        p = os.path.join(d, fname)
        if os.path.isfile(p):
            return p
    return None


def dataset_key_for(run_id):
    if not run_id.startswith('nightly-'):
        fail(f'run_id {run_id!r} does not follow the nightly-* '
             'convention; dataset key undefined')
    return 'kbo_backfill_2026_night_' + run_id[len('nightly-'):]


# ----------------------------------------------------------------
# artifact-set resolution (original batches)
# ----------------------------------------------------------------
def resolve_active_original(night_dir, gid):
    """Returns (hitters_file, pitchers_file, harness_file,
    artifact_hashes, superseded_hashes)."""
    sup_path = os.path.join(night_dir, f'supersession_{gid}.json')
    hashes = {}
    superseded = {}
    if os.path.isfile(sup_path):
        sup = json.load(open(sup_path, encoding='utf-8'))
        hashes[os.path.basename(sup_path)] = sha256_file(sup_path)
        active = sup.get('corrected_artifacts_active') or {}
        preserved = sup.get('original_artifacts_preserved') or {}
        hit = [f for f in active if f.startswith('staged_hitters')]
        pit = [f for f in active if f.startswith('staged_pitchers')]
        if len(hit) != 1 or len(pit) != 1:
            fail(f'supersession_{gid}.json does not name exactly '
                 'one active hitter/pitcher artifact')
        for fname, pin in list(active.items()):
            p = os.path.join(night_dir, fname)
            if not os.path.isfile(p):
                fail(f'supersession-active artifact missing: {fname}')
            got = sha256_file(p)
            if got != pin:
                fail(f'supersession-active hash mismatch: {fname}')
            hashes[fname] = got
        for fname, pin in preserved.items():
            p = os.path.join(night_dir, fname)
            if not os.path.isfile(p):
                fail(f'superseded artifact missing (lineage '
                     f'broken): {fname}')
            got = sha256_file(p)
            if got != pin:
                fail(f'superseded artifact hash mismatch: {fname}')
            superseded[fname] = got
            # A superseded artifact whose content DIFFERS from
            # its active successor must not be in the active
            # set. (The byte-identical successor case — game
            # 14010's pitcher manifest, identical in v1 and v2 —
            # is legitimate and proven by the K2 package.)
            kind = ('staged_hitters' if 'hitters' in fname
                    else 'staged_pitchers')
            successor = [f for f in active if f.startswith(kind)]
            if successor and active[successor[0]] != got \
                    and got in hashes.values():
                fail(f'superseded hash for {fname} is in the '
                     'active set')
        suffix = ''
        m = re.search(r'(\.v\d+)\.csv$', hit[0])
        if m:
            suffix = m.group(1)
        harness = f'harness_{gid}{suffix}.log'
        if not os.path.isfile(os.path.join(night_dir, harness)):
            harness = f'harness_{gid}.log'
        return hit[0], pit[0], harness, hashes, superseded
    hit = f'staged_hitters_{gid}.csv'
    pit = f'staged_pitchers_{gid}.csv'
    for f in (hit, pit):
        if not os.path.isfile(os.path.join(night_dir, f)):
            fail(f'expected artifact missing: {f}')
    variants = [f for f in os.listdir(night_dir)
                if re.match(rf'staged_(hitters|pitchers)_{gid}\.v'
                            rf'\d+\.csv$', f)]
    if variants:
        fail(f'game {gid} has versioned artifacts {variants} but '
             'no supersession record explains them')
    return hit, pit, f'harness_{gid}.log', hashes, superseded


def read_csv_rows(search_dirs, fname, kind, gid, game_key):
    path = locate(fname, search_dirs)
    if path is None:
        fail(f'artifact not found in search dirs: {fname}')
    with open(path, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames
        data = list(reader)
    want_cols = 33 if kind == 'batter_game' else 30
    if len(headers) != want_cols:
        fail(f'{fname}: {len(headers)} columns, expected {want_cols}')
    gdate = game_key.split('|')[0]
    rows = []
    for i, r in enumerate(data, start=1):
        if None in r.values() or None in r:
            fail(f'{fname} row {i}: ragged row (field count '
                 'mismatch)')
        if r['mykbo_game_id'] != gid:
            fail(f'{fname} row {i}: mykbo_game_id '
                 f'{r["mykbo_game_id"]} != {gid}')
        if r['game_date'] != gdate:
            fail(f'{fname} row {i}: game_date {r["game_date"]} '
                 f'!= game_key date {gdate}')
        if r['Status'] != 'PROPOSED_NOT_APPLIED':
            fail(f'{fname} row {i}: Status {r["Status"]!r} '
                 '!= PROPOSED_NOT_APPLIED')
        if r['FantasyVerified'] != '' or r['FantasyCalculated'] != '':
            fail(f'{fname} row {i}: non-blank fantasy cell')
        for col in ('team', 'TeamCode', 'OpponentCode'):
            if r[col] not in CANON_TEAMS:
                fail(f'{fname} row {i}: non-canonical team code '
                     f'{col}={r[col]!r}')
        rows.append((fname, i, r, headers))
    return rows


def rows_from_games(search_dirs, games, resolver):
    """games: [(gid, game_key, want_h, want_p)]. resolver(gid)
    -> (hit_file, pit_file, harness_file, hashes, superseded).
    Returns (rows, artifact_hashes, harness_files)."""
    rows = []
    artifact_hashes = {}
    harness_files = {}
    idx = 0
    for gid, game_key, want_h, want_p in games:
        hit_f, pit_f, harness_f, hashes, _sup = resolver(gid)
        artifact_hashes.update(hashes)
        harness_files[gid] = harness_f
        for kind, fname, want in (
                ('batter_game', hit_f, want_h),
                ('pitcher_game', pit_f, want_p)):
            data = read_csv_rows(search_dirs, fname, kind, gid,
                                 game_key)
            if len(data) != want:
                fail(f'{fname}: {len(data)} data rows, manifest '
                     f'says {want}')
            for _f, i, r, headers in data:
                raw = {'payload_kind': kind + '_row',
                       'source_file': fname,
                       'source_row': i,
                       'mykbo_game_id': int(gid),
                       'cells': {h: r[h] for h in headers}}
                rows.append({'row_index': idx, 'sheet_name': fname,
                             'source_row': i, 'row_kind': kind,
                             'mykbo_game_id': int(gid),
                             'raw_row': raw,
                             'row_hash_sha256': row_hash(raw)})
                idx += 1
    return rows, artifact_hashes, harness_files


def harness_check(night_dir, harness_files, search_dirs):
    for gid, fname in harness_files.items():
        p = locate(fname, search_dirs)
        if p is None:
            fail(f'harness log missing for game {gid}: {fname}')
        text = open(p, encoding='utf-8').read()
        if 'HARNESS PASS' not in text or 'HARNESS FAIL' in text:
            fail(f'harness not PASS for game {gid} ({fname})')


def dispute_gate(source_dir, game_ids):
    """Step-1 two-register gate, retained for reference only.
    The rev2 lane never calls this: the register set is a
    pinned payload input (register_set_gate below, Q6)."""
    reg = {}
    games = set()
    for fname, col in (('disputed_values.csv', 'mykbo_id'),
                       ('adjudications.csv', 'mykbo_game_id')):
        p = os.path.join(source_dir, fname)
        with open(p, newline='', encoding='utf-8') as f:
            drows = list(csv.DictReader(f))
        reg[fname] = {'sha256': sha256_file(p), 'rows': len(drows)}
        games |= {str(r[col]).strip() for r in drows}
    overlap = sorted(games & {str(g) for g in game_ids})
    return reg, overlap


# ----------------------------------------------------------------
# register-set gate (rev2, Q6): the set of conflict registers the
# gate reads is a pinned payload input. The manifest names every
# register (file, sha256, game-id column, version); the builder
# recomputes each register at build. Absence of the input, of a
# required register, or of a usable machine-readable form HALTS
# the build (PREFLIGHT_FAIL) — the manual eligibility-scan BVC
# check is an independent desk procedure, not a replacement.
# At this defensive step EVERY row of the BVC register blocks
# its game: resolved-dispute / source-resolved exception
# handling is a later build step and is NOT implemented here.
# ----------------------------------------------------------------
def load_register_set_manifest(path):
    if not path:
        fail('REGISTER_SET_HALT: --register-set is required '
             '(the conflict register set is a pinned payload '
             'input in this revision); no register set, no build')
    if not os.path.isfile(path):
        fail(f'REGISTER_SET_HALT: register set manifest not '
             f'found: {path}')
    try:
        man = json.load(open(path, encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        fail(f'REGISTER_SET_HALT: register set manifest is not '
             f'usable JSON: {e}')
    if man.get('schema') != REGISTER_SET_SCHEMA:
        fail('REGISTER_SET_HALT: register set manifest schema '
             f"is {man.get('schema')!r}, expected "
             f'{REGISTER_SET_SCHEMA}')
    regs = man.get('registers')
    if not isinstance(regs, list) or not regs:
        fail('REGISTER_SET_HALT: register set manifest carries '
             'no registers list')
    by_name = {}
    for ent in regs:
        name = ent.get('name')
        if name in by_name:
            fail(f'REGISTER_SET_HALT: register {name!r} named '
                 'twice in the register set manifest')
        by_name[name] = ent
    missing = [n for n in REQUIRED_REGISTERS if n not in by_name]
    if missing:
        fail('REGISTER_SET_HALT: register set does not name '
             f'required register(s) {missing} — the '
             'BASELINE_VS_CAPTURE_CONFLICT register must be in '
             'the pinned set (Q6); the build halts rather than '
             'run a gate that cannot see it')
    for name, ent in by_name.items():
        for k in ('file', 'sha256', 'game_id_column', 'version'):
            if not ent.get(k):
                fail(f'REGISTER_SET_HALT: register {name!r} '
                     f'manifest entry lacks {k!r} — no usable '
                     'pinned form')
    return man, by_name


def register_set_gate(man, by_name, source_dir, game_ids):
    registers = []
    overlaps = {}
    all_games = set()
    for ent in man['registers']:
        name = ent['name']
        p = os.path.join(source_dir, ent['file'])
        if not os.path.isfile(p):
            fail(f'REGISTER_SET_HALT: register file missing: '
                 f"{ent['file']} (register {name})")
        got = sha256_file(p)
        if got != ent['sha256']:
            fail(f'REGISTER_SET_HALT: register {name} hash '
                 f'mismatch: {ent["file"]} recomputes {got}, '
                 f"manifest pins {ent['sha256']}")
        with open(p, newline='', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames or []
            drows = list(reader)
        col = ent['game_id_column']
        if col not in fields:
            fail(f'REGISTER_SET_HALT: register {name} has no '
                 f'game-id column {col!r} — no usable '
                 'machine-readable form')
        if name == BVC_REGISTER:
            if 'classification' not in fields:
                fail('REGISTER_SET_HALT: BVC register has no '
                     'classification column — no usable '
                     'machine-readable form')
            bad = [r for r in drows
                   if r.get('classification') != BVC_CLASSIFICATION]
            if bad:
                fail('REGISTER_SET_HALT: BVC register carries '
                     f'{len(bad)} row(s) whose classification '
                     f'is not {BVC_CLASSIFICATION} — the '
                     'register form is not the governed one')
        games = {str(r[col]).strip() for r in drows
                 if str(r.get(col) or '').strip()}
        if name == BVC_REGISTER and not games:
            fail('REGISTER_SET_HALT: BVC register parses to '
                 'zero game ids — no usable machine-readable '
                 'form')
        ov = sorted(games & {str(g) for g in game_ids})
        if ov:
            overlaps[name] = ov
        all_games |= games
        registers.append({
            'name': name, 'file': ent['file'], 'sha256': got,
            'version': ent['version'],
            'game_id_column': col, 'rows': len(drows),
            'distinct_games': len(games)})
    overlap = sorted(all_games & {str(g) for g in game_ids})
    return {'schema': REGISTER_SET_SCHEMA,
            'manifest_sha256': man['_manifest_sha256'],
            'registers': registers}, overlaps, overlap


# ----------------------------------------------------------------
# R-GATE (rev2, BACKLOG_DESIGN §3.3, R1-R8). Detection is by
# recovery markers on a game entry (quarantine_history, or a
# RECOVERED detail). Verification runs only when a pinned
# recovery-evidence input is supplied; every missing input is
# named in the refusal. Hash mismatches on pinned evidence are
# PREFLIGHT_FAIL (exit 1); missing/inconsistent evidence is an
# ELIGIBILITY_REFUSAL (exit 3). Nothing is written either way.
# ----------------------------------------------------------------
def game_recovery_markers(g):
    markers = []
    if g.get('quarantine_history'):
        markers.append('quarantine_history')
    detail = str(g.get('detail') or '')
    if 'RECOVERED' in detail or 'recovered' in detail.lower():
        markers.append('detail_recovered')
    return markers


def validate_history_shape(run, label, detail_markers=True):
    """Rev6 (ChatGPT ruling 2026-12-13): quarantine_history
    shape validation, run BEFORE any classification on every
    build path. The source convention is a prose string
    (exactly one occurrence in the source tree: game 13995 in
    nightly-2026-11-16) or the field absent. A present field
    of any other type (list, dict, number, bool), or a
    recovery-marked game whose history is missing or empty,
    refuses with HISTORY_SHAPE_REFUSAL — never a silent clean
    classification. detail_markers=False on the partial path,
    whose recovery marking keys on quarantine_history alone
    (rev3: every partial detail uses the word "recovered"
    for extra-cells recovery, which is not an R-GATE
    recovery)."""
    for g in run.get('games') or []:
        gid = str(g.get('mykbo_id'))
        hist = g.get('quarantine_history')
        present = 'quarantine_history' in g and hist is not None
        if present and (isinstance(hist, bool)
                        or not isinstance(hist, str)):
            refuse(f'HISTORY_SHAPE_REFUSAL: game {gid} '
                   f'({label}): quarantine_history has type '
                   f'{type(hist).__name__} — the source '
                   'convention is a prose string (or the '
                   'field absent); any other shape is refused '
                   'before classification, never read as '
                   'clean (rev6)')
        has_content = present and bool(hist.strip())
        if detail_markers and game_recovery_markers(g) \
                and not has_content:
            refuse(f'HISTORY_SHAPE_REFUSAL: game {gid} '
                   f'({label}): the game is recovery-marked '
                   f'({game_recovery_markers(g)}) but its '
                   'quarantine_history is missing or empty — '
                   'a recovered game without its quarantine '
                   'history is refused, never classified '
                   'clean (rev6)')


def _pinned_evidence_file(spec, search_dirs, gid, label):
    if not isinstance(spec, dict) or not spec.get('file') \
            or not spec.get('sha256'):
        refuse(f'R-GATE game {gid}: missing pinned input '
               f'{label} (the recovery-evidence block must name '
               'file + sha256 for it)')
    p = locate(spec['file'], search_dirs)
    if p is None:
        refuse(f'R-GATE game {gid}: missing pinned input '
               f"{label} — file not found: {spec['file']}")
    got = sha256_file(p)
    if got != spec['sha256']:
        fail(f'R-GATE game {gid}: {label} hash mismatch: '
             f"{spec['file']} recomputes {got}, evidence pins "
             f"{spec['sha256']}")
    return p, got


def _read_text(path):
    return open(path, encoding='utf-8').read()


def verify_recovery_gate(args, night_dir, run, recovered, rows,
                         artifact_hashes, game_files):
    """recovered: {gid_str: game_dict}. Returns (block, context)
    where block is pinned into the payload and context is the
    derive.py recovery_context (R4)."""
    if len(recovered) > 1:
        refuse('R-GATE R8: night carries '
               f'{len(recovered)} recovered games '
               f'{sorted(recovered)} — the pilot-era cap is one '
               'recovered game per night (Q11); refused and '
               'escalated, not staged')
    if not args.recovery_evidence:
        gid = next(iter(recovered))
        refuse(f'R-GATE game {gid}: missing pinned input '
               'recovery_evidence (--recovery-evidence) — a '
               'recovered night is refused unless the full '
               'R1-R8 evidence block is present and pinned; '
               'the step-1 builder had no such gate and this '
               'revision adds it defensively')
    ev_path = args.recovery_evidence
    if not os.path.isfile(ev_path):
        refuse('R-GATE: missing pinned input recovery_evidence '
               f'— file not found: {ev_path}')
    try:
        ev = json.load(open(ev_path, encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        refuse(f'R-GATE: recovery_evidence is not usable JSON: '
               f'{e}')
    if ev.get('schema') != RECOVERY_EVIDENCE_SCHEMA:
        refuse('R-GATE: recovery_evidence schema is '
               f"{ev.get('schema')!r}, expected "
               f'{RECOVERY_EVIDENCE_SCHEMA}')
    if ev.get('night_run_id') != run.get('run_id'):
        refuse('R-GATE: recovery_evidence night_run_id '
               f"{ev.get('night_run_id')!r} != run "
               f"{run.get('run_id')!r}")
    ev_games = ev.get('games')
    if not isinstance(ev_games, dict):
        refuse('R-GATE: recovery_evidence carries no games '
               'object')
    extra = sorted(set(ev_games) - set(recovered))
    if extra:
        refuse(f'R-GATE: recovery_evidence names game(s) '
               f'{extra} that carry no recovery markers in '
               'this night — evidence is game-keyed and may '
               'not be attached to clean games')
    search_dirs = [night_dir] + args.extra_artifact_dir
    block_games = {}
    context = {}
    for gid, g in sorted(recovered.items()):
        spec = ev_games.get(gid)
        if spec is None:
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'recovery_evidence.games entry for this '
                   'recovered game')
        fault = spec.get('original_failure_text')
        if not fault:
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'original_failure_text (R1: the evidence '
                   'must name the original quarantine fault)')
        # R1 (AMENDED, ChatGPT ruling 2026-12-13, GAP-1
        # option (iii)): the recovery is verified FROM THE
        # PINNED SOURCE ARTIFACTS THEMSELVES. No lane-invented
        # text is required inside the source recovery record:
        # the evidence block is an index pointing to and
        # quoting the pinned sources, and every check below
        # runs against the sources, not the index's
        # assertions.
        rec_p, rec_sha = _pinned_evidence_file(
            spec.get('recovery_record'), search_dirs, gid,
            'recovery_record (R1)')
        rec_text = _read_text(rec_p)
        if gid not in rec_text:
            refuse(f'R-GATE game {gid}: recovery_record does '
                   'not name the game (R1)')
        # R1(a) — the record references the original FAIL
        # log, by the reference form the record itself uses:
        # its filename (recovery_13995.md points at
        # harness_13995.log). Keyed narrowly to that form.
        fail_spec = spec.get('original_fail_log')
        if not isinstance(fail_spec, dict) \
                or not fail_spec.get('file'):
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'original_fail_log (R1/R2)')
        if fail_spec['file'] not in rec_text:
            refuse(f'R-GATE game {gid}: recovery_record does '
                   'not reference the original fail log '
                   f"{fail_spec['file']} (R1) — the record "
                   'must point at the pinned FAIL log the '
                   'recovery relies on; the broken link is '
                   'the record-to-log reference')
        # R1(b) / R2 — the referenced FAIL log itself
        # records the harness FAIL: its own verdict line and
        # the original fault text, both read from the log,
        # not from the block's quotation of them.
        fail_p, fail_sha = _pinned_evidence_file(
            fail_spec, search_dirs, gid,
            'original_fail_log (R2)')
        fail_text = _read_text(fail_p)
        if 'HARNESS FAIL' not in fail_text \
                or fault not in fail_text:
            refuse(f'R-GATE game {gid}: original_fail_log '
                   'does not record the original HARNESS '
                   'FAIL fault (R1/R2) — the log the record '
                   'references does not contain what the '
                   'recovery claims')
        # R1(c) / R2 — the revalidation PASS log records a
        # clean PASS for this game.
        pass_p, pass_sha = _pinned_evidence_file(
            spec.get('revalidation_pass_log'), search_dirs, gid,
            'revalidation_pass_log (R2)')
        pass_text = _read_text(pass_p)
        if 'HARNESS PASS' not in pass_text \
                or 'HARNESS FAIL' in pass_text \
                or gid not in pass_text:
            refuse(f'R-GATE game {gid}: revalidation_pass_log '
                   'is not a clean HARNESS PASS for this game '
                   '(R1/R2)')
        # R1(d) — the quarantine history and queue records
        # corroborate the quarantine and its disposition.
        # On the presented night the game's own
        # quarantine_history (shape already validated) must
        # carry the original fault; on the source-failure
        # return path the presented entry may carry no
        # history, and the disposition leg is the return
        # gate's verbatim-citation verification of the
        # original nights' records. R7 below checks the
        # queue row either way.
        hist = g.get('quarantine_history')
        if isinstance(hist, str) and hist.strip():
            if fault not in hist \
                    and 'HARNESS FAIL' not in hist:
                refuse(f'R-GATE game {gid}: run.json '
                       'quarantine_history does not '
                       'corroborate the original quarantine '
                       '(the fault is absent from the '
                       'history) (R1)')
            history_check = 'run_json_quarantine_history'
        else:
            history_check = ('return_gate_verbatim_citations'
                             ' — no quarantine_history on '
                             'the presented game entry')
        # R3 (AMENDED, ChatGPT ruling 2026-12-13, GAP-1
        # option (iii) + GAP-2): the amendment is identified
        # by its recorded name, its approval as recorded
        # (approver + date + the verbatim recorded
        # statement), and the SHA-256 of its pinned evidence
        # file(s). NO version string is required — the
        # source supplied none and none may be invented —
        # and no rule_id string is required inside any
        # source file. A rule identifier lives in the block
        # as a lane-side label, explicitly marked as such,
        # pinned to the amendment hash, and keys the derive
        # variant. If the approval or the rule cannot be
        # established from the source evidence, the gate
        # refuses here, naming the broken link.
        amd = spec.get('amendment')
        if not isinstance(amd, dict) or not amd.get('name'):
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'amendment identity (R3 amended: the '
                   'recorded amendment name is required)')
        appr = amd.get('approval')
        if not isinstance(appr, dict) \
                or not appr.get('approver') \
                or not appr.get('date') \
                or not appr.get('as_recorded'):
            refuse(f'R-GATE game {gid}: amendment approval '
                   'cannot be established from the source '
                   'evidence (R3): the block must carry the '
                   'approval as recorded (approver, date, and '
                   'the verbatim recorded statement)')
        amd_label = amd.get('rule_label')
        if not amd_label \
                or amd.get('rule_label_origin') != 'lane_side':
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'amendment rule_label (R3 amended: the '
                   'rule identifier must ride in the block '
                   'as a lane-side label, explicitly marked '
                   "rule_label_origin='lane_side'; it is "
                   'never a string required inside a source '
                   'file)')
        amd_p, amd_sha = _pinned_evidence_file(
            amd, search_dirs, gid, 'amendment (R3)')
        amd_extra = []
        for ent in amd.get('evidence_files') or []:
            ep, esha = _pinned_evidence_file(
                ent, search_dirs, gid,
                'amendment evidence_files (R3)')
            amd_extra.append({'file': ent['file'],
                              'sha256': esha,
                              'role': ent.get('role')})
        # Establishment from the source evidence: the
        # pinned recovery record itself names the amendment
        # and carries the approval statement verbatim. A
        # name or approval found only in the block's own
        # assertions establishes nothing.
        if amd['name'] not in rec_text:
            refuse(f'R-GATE game {gid}: amendment name '
                   f"{amd['name']!r} cannot be established "
                   'from the source evidence (R3): it does '
                   'not appear in the pinned recovery record')
        if appr['as_recorded'] not in rec_text:
            refuse(f'R-GATE game {gid}: amendment approval '
                   'cannot be established from the source '
                   'evidence (R3): the recorded approval '
                   'statement does not appear verbatim in '
                   'the pinned recovery record')
        # R6 — retained artifacts, hash-continuous with the
        # batch's active artifacts; no recollection.
        if spec.get('no_recollection') is not True:
            refuse(f'R-GATE game {gid}: no_recollection is not '
                   'attested true (R6)')
        retained = spec.get('retained_artifacts')
        if not isinstance(retained, list) or not retained:
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'retained_artifacts (R6)')
        ret_by_role = {}
        for ent in retained:
            role = ent.get('role')
            if role in ret_by_role:
                refuse(f'R-GATE game {gid}: retained_artifacts '
                       f'names role {role!r} twice (R6)')
            rp, rsha = _pinned_evidence_file(
                ent, search_dirs, gid,
                f'retained_artifacts[{role}] (R6)')
            ret_by_role[role] = {'file': ent['file'],
                                 'sha256': rsha}
        hit_f, pit_f = game_files[gid]
        for role, active_f in (('hitters', hit_f),
                               ('pitchers', pit_f)):
            if role not in ret_by_role:
                refuse(f'R-GATE game {gid}: retained_artifacts '
                       f'lacks the {role} manifest (R6)')
            active_p = locate(active_f, search_dirs)
            active_sha = sha256_file(active_p) \
                if active_p else None
            if ret_by_role[role]['sha256'] != active_sha:
                refuse(f'R-GATE game {gid}: retained {role} '
                       'manifest hash is not continuous with '
                       'the batch active artifact '
                       f'{active_f} (R6 — a recollected variant '
                       'is not a recovery)')
        if 'raw_capture' not in ret_by_role:
            refuse(f'R-GATE game {gid}: retained_artifacts '
                   'lacks the raw_capture (R6)')
        # R7 — queue consistency: the queue row corroborates
        # the recovery (STAGED, original error preserved).
        qs = spec.get('queue_snapshot')
        if not isinstance(qs, dict) or not qs.get('file') \
                or not qs.get('sha256'):
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'queue_snapshot (R7)')
        q_path = os.path.join(args.source_dir, qs['file'])
        if not os.path.isfile(q_path):
            refuse(f'R-GATE game {gid}: queue_snapshot file '
                   f"not found: {qs['file']} (R7)")
        q_sha = sha256_file(q_path)
        if q_sha != qs['sha256']:
            fail(f'R-GATE game {gid}: queue_snapshot hash '
                 f'mismatch: recomputes {q_sha}, evidence pins '
                 f"{qs['sha256']} (R7)")
        with open(q_path, newline='', encoding='utf-8') as f:
            qrows = [r for r in csv.DictReader(f)
                     if str(r.get('mykbo_id')) == gid]
        if len(qrows) != 1:
            refuse(f'R-GATE game {gid}: queue carries '
                   f'{len(qrows)} rows for this game (R7)')
        qrow = qrows[0]
        if qrow.get('status') != 'STAGED' \
                or 'HARNESS FAIL' not in \
                str(qrow.get('last_error') or ''):
            refuse(f'R-GATE game {gid}: queue row does not '
                   'corroborate the recovery (status STAGED '
                   'with the original HARNESS FAIL preserved '
                   'in last_error required) (R7)')
        # R5 — structured corroboration, checked against the
        # staged rows (never merely restating them).
        cor = spec.get('corroboration')
        if not isinstance(cor, dict):
            refuse(f'R-GATE game {gid}: missing pinned input '
                   'corroboration (R5)')
        grows = [r for r in rows
                 if r['mykbo_game_id'] == int(gid)]
        bat_r, pit_outs = {}, {}
        for r in grows:
            c = r['raw_row']['cells']
            t = c['team']
            if r['row_kind'] == 'batter_game':
                bat_r[t] = bat_r.get(t, 0) + int(c['R'] or 0)
            else:
                nm = c.get('pitcher')
                pit_outs.setdefault(t, {})[nm] = \
                    pit_outs.setdefault(t, {}).get(nm, 0) \
                    + int(c['PitchingOuts'] or 0)
        gkey = g['game_key']
        away, _, home = gkey.split('|', 1)[1].partition('@')
        fin = cor.get('official_final') or {}
        if fin.get('away_team') != away \
                or fin.get('home_team') != home \
                or bat_r.get(away) != fin.get('away_runs') \
                or bat_r.get(home) != fin.get('home_runs'):
            refuse(f'R-GATE game {gid}: corroboration '
                   'official_final disagrees with the staged '
                   'batting run sums (R5)')
        if not (fin.get('home_runs', 0) > fin.get('away_runs', 0)
                and cor.get('home_winner') is True
                and cor.get('walk_off') is True):
            refuse(f'R-GATE game {gid}: corroboration does '
                   'not establish a home walk-off win (R4/R5 '
                   'narrow keying)')
        ls = cor.get('linescore') or {}
        inn = cor.get('decisive_inning')
        home_by = ls.get('home_runs_by_inning') or []
        away_by = ls.get('away_runs_by_inning') or []
        if inn != 9 or len(home_by) != 9 or len(away_by) != 9 \
                or sum(home_by) != fin['home_runs'] \
                or sum(away_by) != fin['away_runs'] \
                or home_by[8] <= 0 \
                or sum(home_by[:8]) > fin['away_runs']:
            refuse(f'R-GATE game {gid}: corroboration '
                   'linescore does not close on a bottom-9th '
                   'walk-off (R5)')
        fo = cor.get('final_outs_recorded')
        dec = cor.get('outs_decomposition') or {}
        away_dec = {d['pitcher']: d['outs']
                    for d in dec.get('away') or []}
        if away_dec != pit_outs.get(away, {}):
            refuse(f'R-GATE game {gid}: corroboration outs '
                   'decomposition for the away pitchers '
                   'disagrees with the staged pitching lines '
                   '(R5)')
        away_total = sum(away_dec.values())
        home_total = sum(pit_outs.get(home, {}).values())
        if dec.get('away_total') != away_total \
                or dec.get('home_total') != home_total \
                or away_total != 3 * (inn - 1) + (fo or -1) \
                or home_total != 3 * inn:
            refuse(f'R-GATE game {gid}: corroboration outs '
                   'totals do not satisfy the amended rule '
                   'arithmetic (R4/R5)')
        # R4 — the derive.py variant context for this game.
        # The variant is keyed by the lane-side rule label
        # (R3 amended); derive.py's narrow keying checks the
        # label value exactly as before.
        context[gid] = {
            'rule_id': amd_label,
            'amendment_name': amd['name'],
            'amendment_version': amd.get('version'),
            'innings_completed': inn,
            'final_outs_recorded': fo,
            'expected_away_outs': away_total,
            'expected_home_outs': home_total}
        block_games[gid] = {
            'game_key': gkey,
            'markers': game_recovery_markers(g),
            'history_check': history_check,
            'recovery_record': {'file': spec[
                'recovery_record']['file'], 'sha256': rec_sha},
            'original_fail_log': {'file': spec[
                'original_fail_log']['file'], 'sha256': fail_sha},
            'revalidation_pass_log': {'file': spec[
                'revalidation_pass_log']['file'],
                'sha256': pass_sha},
            'amendment': {'name': amd['name'],
                          'version': amd.get('version'),
                          'version_note': amd.get(
                              'version_note'),
                          'rule_label': amd_label,
                          'rule_label_origin': 'lane_side',
                          'approval': {
                              'approver': appr['approver'],
                              'date': appr['date'],
                              'as_recorded':
                                  appr['as_recorded']},
                          'file': amd['file'], 'sha256': amd_sha,
                          'evidence_files': amd_extra},
            'retained_artifacts': [ret_by_role[r] | {'role': r}
                                   for r in
                                   sorted(ret_by_role)],
            'queue_snapshot': {'file': qs['file'],
                               'sha256': q_sha},
            'corroboration': cor,
            'r4_variant': context[gid]}
        for label, sha in (
                ('recovery_record', rec_sha),
                ('original_fail_log', fail_sha),
                ('revalidation_pass_log', pass_sha),
                ('amendment', amd_sha)):
            artifact_hashes[f'recovery:{gid}:{label}'] = sha
    block = {'schema': RECOVERY_EVIDENCE_SCHEMA,
             'evidence_sha256': sha256_file(ev_path),
             'result': 'pass — R1-R8 verified at build for '
                       'every recovered game (R1/R3 as '
                       'amended by the ChatGPT ruling '
                       '2026-12-13)',
             'games': block_games}
    return block, context


# ----------------------------------------------------------------
# SOURCE-FAILURE RETURN PATH (rev4, Q3). Detection is a scan of
# the source project's own night records (runs/*/run.json):
# any game of the presented batch that an EARLIER night
# recorded as SOURCE_FAILURE / RELEASED_UNATTEMPTED has a
# prior failure history, and the failed attempt itself is
# never a staging source. Verification runs only when the
# pinned return-basis input is supplied; every missing input
# is named in the refusal. The builder is read-only against
# the source: the original failed night's record is never
# modified.
# ----------------------------------------------------------------
def prior_failure_scan(source_dir, game_ids, current_run_id):
    """Returns {gid_str: [{'night_run_id', 'outcome',
    'game_key', 'detail'}]} over every OTHER night in the
    source project that recorded the game SOURCE_FAILURE or
    RELEASED_UNATTEMPTED."""
    found = {}
    runs_dir = os.path.join(source_dir, 'runs')
    if not os.path.isdir(runs_dir):
        return found
    want = {str(g) for g in game_ids}
    for name in sorted(os.listdir(runs_dir)):
        rp = os.path.join(runs_dir, name, 'run.json')
        if not os.path.isfile(rp):
            continue
        try:
            run = json.load(open(rp, encoding='utf-8'))
        except Exception:  # noqa: BLE001
            continue
        rid = run.get('run_id')
        if not rid or rid == current_run_id:
            continue
        for g in run.get('games') or []:
            gid = str(g.get('mykbo_id'))
            if gid in want \
                    and g.get('outcome') in RETURN_FAILURE_OUTCOMES:
                found.setdefault(gid, []).append({
                    'night_run_id': rid,
                    'outcome': g['outcome'],
                    'game_key': g.get('game_key'),
                    'detail': str(g.get('detail') or '')})
    return found


def load_return_input(args):
    """Parses the --return-basis input's shape. Returns
    (obj, sha256) or (None, None) when not presented."""
    if not args.return_basis:
        return None, None
    if not os.path.isfile(args.return_basis):
        refuse('SOURCE_FAILURE_RETURN: missing pinned input '
               'return_basis — file not found: '
               f'{args.return_basis}')
    try:
        obj = json.load(open(args.return_basis,
                             encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        refuse(f'SOURCE_FAILURE_RETURN: return_basis is not '
               f'usable JSON: {e}')
    if obj.get('schema') != RETURN_BASIS_SCHEMA:
        refuse('SOURCE_FAILURE_RETURN: return_basis schema is '
               f"{obj.get('schema')!r}, expected "
               f'{RETURN_BASIS_SCHEMA}')
    return obj, sha256_file(args.return_basis)


def verify_source_failure_returns(args, night_dir, run,
                                  game_entries, rows,
                                  artifact_hashes, game_files,
                                  allow_recovery):
    """game_entries: {gid_str: game dict} for the batch's
    staged games. Returns (block, recovery_context) — block is
    None when no game carries a prior failure record and no
    return input was presented."""
    run_id = run['run_id']
    found = prior_failure_scan(args.source_dir,
                               list(game_entries), run_id)
    robj, rsha = load_return_input(args)
    if not found:
        if robj is not None:
            refuse('SOURCE_FAILURE_RETURN: a return-basis '
                   'input was presented but no game in this '
                   'batch carries a prior SOURCE_FAILURE / '
                   'RELEASED_UNATTEMPTED record in the source '
                   'nights — return evidence may not attach '
                   'to games without a failure history')
        return None, {}
    if robj is None:
        gid = sorted(found)[0]
        nights = [r['night_run_id'] for r in found[gid]]
        refuse(f'SOURCE_FAILURE_RETURN game {gid}: missing '
               'pinned input return_basis '
               '(--return-basis) — the game carries prior '
               f'source-failure record(s) in night(s) '
               f'{nights} and a failed attempt is never a '
               'staging source; it may return only under a '
               'declared, pinned return basis (Q3)')
    if robj.get('night_run_id') != run_id:
        refuse('SOURCE_FAILURE_RETURN: return_basis '
               f"night_run_id {robj.get('night_run_id')!r} "
               f'!= the presented batch {run_id!r} — a return '
               'basis is declared for the return batch, not '
               'for the failed night')
    declared = robj.get('games')
    if not isinstance(declared, dict) or not declared:
        refuse('SOURCE_FAILURE_RETURN: return_basis carries '
               'no games object')
    extra = sorted(set(declared) - set(found))
    if extra:
        refuse(f'SOURCE_FAILURE_RETURN: return_basis names '
               f'game(s) {extra} that carry no prior '
               'source-failure record — return evidence is '
               'keyed to the failure history and may not '
               'attach to other games')
    block_games = {}
    recovery_context = {}
    recovery_set = {}
    for gid, records in sorted(found.items()):
        spec = declared.get(gid)
        if spec is None:
            nights = [r['night_run_id'] for r in records]
            refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                   'missing pinned input return_basis.games '
                   f'entry — the game carries prior '
                   f'source-failure record(s) in night(s) '
                   f'{nights} with no declared return basis '
                   '(Q3)')
        decl = spec.get('original_failures')
        if not isinstance(decl, list) or not decl:
            refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                   'return_basis entry declares no '
                   'original_failures — every prior failure '
                   'record must be declared (night + outcome '
                   '+ verbatim citation)')
        want = sorted((r['night_run_id'], r['outcome'])
                      for r in records)
        got = sorted((str(d.get('night_run_id')),
                      str(d.get('outcome'))) for d in decl)
        if got != want:
            refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                   f'declared original failures {got} != the '
                   f'source record {want} — the return basis '
                   'must account for the game\'s full failure '
                   'history, no more and no less')
        for d in decl:
            rec = next(r for r in records
                       if r['night_run_id']
                       == d['night_run_id']
                       and r['outcome'] == d['outcome'])
            cit = d.get('citation')
            if not cit or cit not in rec['detail']:
                refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                       'the declared citation for night '
                       f"{d['night_run_id']} is absent or is "
                       'not verbatim in the original night\'s '
                       'game detail — the return linkage must '
                       'cite the failed attempt\'s own record')
        basis = spec.get('return_basis')
        if basis not in RETURN_BASIS_KINDS:
            refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                   f'return_basis is {basis!r} — a source '
                   'log alone is not validation (Q3): the '
                   'missing validation is either a later '
                   'fully validated batch carrying the game '
                   'as a normal record, or an independently '
                   'validated recovery dataset passing the '
                   'R-GATE evidence requirements; no other '
                   'return basis exists')
        entry = {
            'game_key': game_entries[gid].get('game_key'),
            'original_failures': [
                {'night_run_id': d['night_run_id'],
                 'outcome': d['outcome'],
                 'citation': d['citation']} for d in decl],
            'return_basis': basis,
            'return_night_run_id': run_id,
            'original_record_disposition': 'untouched — the '
                'builder is read-only against the source; '
                'the failed night\'s record stands as issued'}
        if basis == 'later_validated_batch':
            stmt = spec.get('validation_statement')
            if not stmt:
                refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                       'missing pinned input validation_'
                       'statement — the later-validated-batch '
                       'basis must state how this batch '
                       'validates the game (Q3)')
            entry['validation'] = {
                'form': 'later_validated_batch',
                'statement': stmt,
                'gate': 'the game is staged as a normal '
                        'record of this batch and passed '
                        'this batch\'s applicable gate at '
                        'build (the gate of the category '
                        'this batch belongs to)'}
        else:  # recovery_dataset
            if not allow_recovery:
                refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                       'the recovery_dataset return basis '
                       'runs through the R-GATE on the '
                       'complete-night path only in this '
                       'revision — this batch path carries '
                       'no recovery-evidence gate; refused '
                       'rather than admitted around it')
            recovery_set[gid] = game_entries[gid]
            entry['validation'] = {
                'form': 'recovery_dataset',
                'gate': 'independently validated recovery '
                        'dataset: the rev2 R-GATE evidence '
                        'requirements (R1-R8) verified at '
                        'build via the pinned '
                        'recovery-evidence input'}
        block_games[gid] = entry
    if recovery_set:
        if not args.recovery_evidence:
            gid = sorted(recovery_set)[0]
            refuse(f'SOURCE_FAILURE_RETURN game {gid}: '
                   'missing pinned input recovery_evidence '
                   '(--recovery-evidence) — the '
                   'recovery_dataset return basis requires '
                   'the full R1-R8 evidence block for the '
                   'game (Q3(b)); a recovery claim without '
                   'passing harness evidence is not '
                   'validation')
        rg_block, rg_context = verify_recovery_gate(
            args, night_dir, run, recovery_set, rows,
            artifact_hashes, game_files)
        recovery_context.update(rg_context)
        for gid in recovery_set:
            block_games[gid]['recovery_gate'] = \
                rg_block['games'][gid]
    block = {'schema': RETURN_BASIS_SCHEMA,
             'input_sha256': rsha,
             'result': 'pass — every game in this batch with '
                       'a prior source-failure record '
                       'carries a declared, verified return '
                       'basis (Q3); no game is staged from '
                       'its failed attempt',
             'games': block_games}
    return block, recovery_context


# ----------------------------------------------------------------
# DISPUTE RE-ENTRY (rev4, Q5). The rev2 register set stays the
# machine-readable source: register_set_gate above recomputes
# the registers and reports overlap as game sets. This section
# re-reads the (already hash-verified) register files to
# classify each overlapped game row by row, and verifies the
# pinned adjudication input for fully resolved games.
# ----------------------------------------------------------------
def register_rows_by_game(source_dir, man):
    """{gid_str: [{'register', 'player', 'team', 'statistic',
    'status'}]} from the pinned register set's files. BVC rows
    report their resolution field as the status; adjudications
    rows are resolutions by construction (status
    'ADJUDICATION_RECORD')."""
    out = {}
    for ent in man['registers']:
        name = ent['name']
        p = os.path.join(source_dir, ent['file'])
        with open(p, newline='', encoding='utf-8') as f:
            drows = list(csv.DictReader(f))
        col = ent['game_id_column']
        for r in drows:
            gid = str(r.get(col) or '').strip()
            if not gid:
                continue
            if name == 'disputed_values':
                row = {'register': name,
                       'player': r.get('player'),
                       'team': r.get('team'),
                       'statistic': r.get('statistic'),
                       'status': r.get('status')}
            elif name == 'adjudications':
                row = {'register': name,
                       'player': r.get('player'),
                       'team': None,
                       'statistic': r.get('field'),
                       'status': 'ADJUDICATION_RECORD'}
            elif name == BVC_REGISTER:
                row = {'register': name,
                       'player': r.get('player'),
                       'team': r.get('team'),
                       'statistic': r.get('statistic'),
                       'status': r.get('resolution')}
            else:
                row = {'register': name, 'player': None,
                       'team': None, 'statistic': None,
                       'status': None}
            out.setdefault(gid, []).append(row)
    return out


def dispute_row_resolved(row):
    if row['register'] == 'disputed_values':
        return row['status'] in DISPUTED_RESOLVED_STATUSES
    if row['register'] == 'adjudications':
        return True
    if row['register'] == BVC_REGISTER:
        return str(row['status'] or '').startswith('RESOLVED')
    return False


def verify_dispute_adjudications(args, resolved_games,
                                 rows_by_game, rows):
    """resolved_games: {gid_str: [register rows]}. Verifies
    the pinned --dispute-adjudication input and returns
    (resolutions_block, input_sha256). Every refusal names
    the missing or failing input."""
    if not args.dispute_adjudication:
        gid = sorted(resolved_games)[0]
        refuse(f'DISPUTE_REENTRY game {gid}: missing pinned '
               'input dispute_adjudication '
               '(--dispute-adjudication) — the game\'s '
               'dispute is RESOLVED in the pinned registers '
               'but a resolved dispute re-enters only with '
               'the source-issued adjudication record pinned '
               'in the payload (Q5); missing adjudication '
               f'for game(s) {sorted(resolved_games)}')
    path = args.dispute_adjudication
    if not os.path.isfile(path):
        refuse('DISPUTE_REENTRY: missing pinned input '
               f'dispute_adjudication — file not found: {path}')
    try:
        obj = json.load(open(path, encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        refuse(f'DISPUTE_REENTRY: dispute_adjudication is '
               f'not usable JSON: {e}')
    if obj.get('schema') != ADJUDICATION_SCHEMA:
        refuse('DISPUTE_REENTRY: dispute_adjudication schema '
               f"is {obj.get('schema')!r}, expected "
               f'{ADJUDICATION_SCHEMA}')
    if not obj.get('issued_by'):
        refuse('DISPUTE_REENTRY: dispute_adjudication lacks '
               'issued_by — the adjudication must be '
               'source-issued')
    entries = {}
    for ent in obj.get('adjudications') or []:
        gid = str(ent.get('game_id'))
        if gid in entries:
            refuse(f'DISPUTE_REENTRY game {gid}: the '
                   'adjudication input names the game twice')
        entries[gid] = ent
    extra = sorted(set(entries) - set(resolved_games))
    if extra:
        refuse(f'DISPUTE_REENTRY: adjudication input names '
               f'game(s) {extra} that carry no resolved '
               'dispute-register entries in this batch — an '
               'adjudication may not attach to undisputed '
               'games')
    resolutions = {}
    for gid, reg_rows in sorted(resolved_games.items()):
        ent = entries.get(gid)
        if ent is None:
            refuse(f'DISPUTE_REENTRY game {gid}: missing '
                   'adjudication — the dispute is resolved '
                   'in the registers but the adjudication '
                   'input names no adjudication for this '
                   'game (Q5)')
        if not ent.get('reason'):
            refuse(f'DISPUTE_REENTRY game {gid}: missing '
                   'pinned input adjudication reason — a '
                   're-entry adjudication must carry its '
                   'reason (Q5)')
        if not ent.get('effective_date') \
                and not ent.get('ordering_token'):
            refuse(f'DISPUTE_REENTRY game {gid}: missing '
                   'pinned input adjudication effective '
                   'date / ordering token — a re-entry '
                   'adjudication must carry an effective '
                   'date or an ordering token (Q5)')
        refs = ent.get('register_refs')
        if not isinstance(refs, list) or not refs:
            refuse(f'DISPUTE_REENTRY game {gid}: missing '
                   'pinned input register_refs — the '
                   'adjudication must cite the register '
                   'rows it resolves')
        ref_keys = {(r.get('register'), r.get('player'),
                     r.get('statistic')) for r in refs}
        for rr in reg_rows:
            if (rr['register'], rr['player'],
                    rr['statistic']) not in ref_keys:
                refuse(f'DISPUTE_REENTRY game {gid}: the '
                       'adjudication does not cite register '
                       f"row {rr['register']} / "
                       f"{rr['player']} / {rr['statistic']} "
                       '— every resolved register row for '
                       'the game must be cited by the '
                       'adjudication that re-enters it')
        grows = [r for r in rows
                 if r['mykbo_game_id'] == int(gid)]
        named_rows = set()
        recs = []
        for rec in ent.get('affected_records') or []:
            name, team = rec.get('name'), rec.get('team')
            kind, field = rec.get('row_kind'), rec.get('field')
            want = rec.get('adjudicated_value')
            if not name or not team or not kind or not field \
                    or want is None:
                refuse(f'DISPUTE_REENTRY game {gid}: '
                       f'affected record {rec!r} lacks name '
                       '/ team / row_kind / field / '
                       'adjudicated_value — the directed '
                       'assignment must name its records '
                       'exactly (Q5)')
            cands = [r for r in grows
                     if r['row_kind'] == kind
                     and (r['raw_row']['cells'].get('player')
                          or r['raw_row']['cells'].get(
                              'pitcher')) == name
                     and r['raw_row']['cells'].get('team')
                     == team]
            if len(cands) != 1:
                refuse(f'DISPUTE_REENTRY game {gid}: '
                       f'adjudicated record {name} ({team}, '
                       f'{kind}) matches {len(cands)} staged '
                       'rows — the assignment must land on '
                       'exactly one record')
            r0 = cands[0]
            got = r0['raw_row']['cells'].get(field)
            if str(got) != str(want):
                refuse(f'DISPUTE_REENTRY game {gid}: '
                       f'staged {field} for {name} is '
                       f'{got!r} but the adjudication directs '
                       f'{want!r} — the batch does not carry '
                       'the corrected/superseding assignment '
                       'the adjudication directs (Q5)')
            named_rows.add(r0['row_index'])
            recs.append({
                'name': name, 'team': team, 'row_kind': kind,
                'field': field, 'adjudicated_value': want,
                'disposition': 'adjudicated — the directed '
                               'assignment is confirmed in '
                               'the staged rows'})
        cov = ent.get('coverage') or {}
        scope = cov.get('scope', 'named_records')
        downgraded = False
        if scope == 'all_records':
            if cov.get('explicit_statement'):
                applied = 'all_records'
            else:
                applied = 'named_records'
                downgraded = True
        elif scope == 'named_records':
            applied = 'named_records'
        else:
            refuse(f'DISPUTE_REENTRY game {gid}: coverage '
                   f'scope {scope!r} is not a governed value '
                   '(named_records | all_records)')
        resolutions[gid] = {
            'game_id': int(gid),
            'registers': sorted({rr['register']
                                 for rr in reg_rows}),
            'register_rows': reg_rows,
            'resolution_basis': 'every register row for '
                'this game is resolved on the register\'s '
                'own evidence; re-entry under the pinned '
                'adjudication input (Q5)',
            'adjudication': {
                'reason': ent['reason'],
                'effective_date': ent.get('effective_date'),
                'ordering_token': ent.get('ordering_token'),
                'coverage_declared': scope,
                'coverage_applied': applied,
                'coverage_downgraded': downgraded,
                'explicit_statement':
                    cov.get('explicit_statement'),
                'coverage_note': (
                    'whole-game coverage applies only on '
                    'the adjudication\'s explicit statement '
                    '(Q5); a claim without the statement is '
                    'scoped to the named records'
                    if downgraded else
                    'the outcome applies to the affected '
                    'records named in the adjudication '
                    '(Q5)' if applied == 'named_records'
                    else 'the adjudication explicitly '
                         'states whole-game coverage (Q5)')},
            'records': recs,
            'records_named': len(named_rows),
            'records_covered': len(grows)
                if applied == 'all_records'
                else len(named_rows),
            'records_in_game': len(grows),
            'records_unaffected': len(grows)
                - (len(grows) if applied == 'all_records'
                   else len(named_rows)),
            'unaffected_disposition': 'staged as issued by '
                'the source; the adjudication does not '
                'reach them (Q5)'}
    return resolutions, sha256_file(path)


# ----------------------------------------------------------------
# SOURCE-RESOLVED EXCEPTIONS REGISTER (rev4, Q7). The register
# is a pinned, append-only payload input: header (schema,
# version, sunset condition) + entries keyed narrowly by
# (game, name, team, row_kind). The exception lapses when a
# warehouse identity check becomes available — that sunset
# condition must be stated in the register header or the
# register is not usable.
# ----------------------------------------------------------------
def load_source_resolved_register(args):
    """Returns (register_obj, sha256, index) or
    (None, None, None) when the input is not presented.
    index: {(gid, name, team, row_kind): entry}."""
    if not args.source_resolved_register:
        return None, None, None
    path = args.source_resolved_register
    if not os.path.isfile(path):
        refuse('SOURCE_RESOLVED: missing pinned input '
               'source_resolved_register — file not found: '
               f'{path}')
    try:
        obj = json.load(open(path, encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        refuse(f'SOURCE_RESOLVED: exceptions register is '
               f'not usable JSON: {e}')
    if obj.get('schema') != SOURCE_RESOLVED_SCHEMA:
        refuse('SOURCE_RESOLVED: exceptions register schema '
               f"is {obj.get('schema')!r}, expected "
               f'{SOURCE_RESOLVED_SCHEMA}')
    sunset = obj.get('sunset_condition')
    if not sunset \
            or 'warehouse identity check' not in sunset:
        refuse('SOURCE_RESOLVED: the exceptions register '
               'carries no sunset condition stating that the '
               'exception lapses when a warehouse identity '
               'check becomes available (Q7) — a register '
               'without the sunset condition is not usable')
    if not obj.get('register_version'):
        refuse('SOURCE_RESOLVED: the exceptions register '
               'lacks register_version (it is a pinned, '
               'append-only register; versions are how its '
               'growth is recorded)')
    index = {}
    for ent in obj.get('entries') or []:
        key = (str(ent.get('game_id')), ent.get('name'),
               ent.get('team'), ent.get('row_kind'))
        if None in key or '' in key:
            refuse(f'SOURCE_RESOLVED: register entry '
                   f'{ent!r} is not keyed narrowly by (game, '
                   'name, team, row_kind) (Q7)')
        if key in index:
            refuse(f'SOURCE_RESOLVED: register entry '
                   f'{key} appears twice — the register is '
                   'append-only and each exception is '
                   'enumerated once')
        if not ent.get('source_name') \
                or not ent.get('workbook_pin'):
            refuse(f'SOURCE_RESOLVED: register entry '
                   f'{key} lacks source_name / workbook_pin '
                   '— a source-resolved label must carry the '
                   'source and the workbook pin (Q7)')
        index[key] = ent
    return obj, sha256_file(path), index


def game_crosscheck(rows):
    out = {}
    by_game = {}
    for r in rows:
        by_game.setdefault(r['mykbo_game_id'], []).append(r)
    for gid, rs in sorted(by_game.items()):
        runs, hits, outs = {}, {}, {}
        for r in rs:
            c = r['raw_row']['cells']
            t = c['team']
            if r['row_kind'] == 'batter_game':
                runs[t] = runs.get(t, 0) + int(c['R'] or 0)
                hits[t] = hits.get(t, 0) + int(c['H'] or 0)
            else:
                outs[t] = outs.get(t, 0) + int(c['PitchingOuts']
                                               or 0)
        out[str(gid)] = {'batting_R_by_team': runs,
                         'batting_H_by_team': hits,
                         'pitching_outs_by_team': outs}
    return out


FP_KEYS = {'IP': 'IP', 'PitchingOuts': 'PitchingOuts',
           'K': 'Strikeouts', 'HitsAllowed': 'HitsAllowed',
           'WalksAllowed': 'WalksAllowed', 'ER': 'EarnedRuns',
           'Pitches': 'Pitches', 'Decision': 'Decision'}


def parse_fingerprint(text):
    out = {}
    for tok in text.split(', '):
        parts = tok.split(' ', 1)
        if len(parts) != 2 or parts[0] not in FP_KEYS:
            break
        out[FP_KEYS[parts[0]]] = parts[1]
    return out


# ----------------------------------------------------------------
# first-link Leg B (rev5): the game-13988 defining-line check.
# Leg A (the staged-line fingerprint + derive.py's (name, team)
# consistency) exists since step 1. Leg B anchors a SAME_PLAYER
# first-link assertion to the warehouse's own record: the
# determination's QUOTED defining line (parsed from the source
# identity manifest's mapping text) must equal, field by field,
# the pinned owner-side extract of the M4 run's staged
# game-13988 row for that pcode, and the extract must tie the
# pcode to the existing player it names. The extract is a
# pinned payload input (schema kbo_m4_defining_line_extract_v1),
# never a live cross-run query (DESIGN_NOTES §1 pattern; the
# gap record is ../FIRST_LINK_CHECK_GAP.md). Exemption keying
# stays narrow: pcode + name + team.
# ----------------------------------------------------------------
FIRST_LINK_EXTRACT_SCHEMA = 'kbo_m4_defining_line_extract_v1'
QUOTED_KEYS = {'IP': 'IP', 'H': 'HitsAllowed', 'BB': 'WalksAllowed',
               'ER': 'EarnedRuns'}


def parse_quoted_defining_line(mapping_text, pcode):
    """The defining line quoted in a SAME_PLAYER mapping, e.g.
    '... defined by CAND-794 game 13988 (2026-09-29 vs HANWHA:
    IP 1/3, H 1, BB 1, ER 2), which ...'. Fail-closed: an
    assertion whose quote cannot be parsed cannot be verified
    on Leg B and must not stage."""
    g = re.search(r'game (\d+)', mapping_text or '')
    m = re.search(r'IP ([0-9]+/[0-9]+|[0-9]+(?:\.[0-9]+)?), '
                  r'H (\d+), BB (\d+), ER (\d+)',
                  mapping_text or '')
    if not g or not m:
        refuse(f'first-link Leg B: the SAME_PLAYER determination '
             f'for pcode {pcode} quotes no parseable defining '
             f'line (expected "game <id> ... IP <x>, H <n>, '
             f'BB <n>, ER <n>") — Leg B cannot be exercised, '
             f'refusing')
    quoted = {'IP': m.group(1), 'HitsAllowed': m.group(2),
              'WalksAllowed': m.group(3), 'EarnedRuns': m.group(4)}
    return int(g.group(1)), quoted


def verify_first_link_leg_b(args, first_link, idrows_by_pcode):
    """Returns the first_link_gate block for the payload.
    first_link: {pcode: (name, team)} from SAME_PLAYER mappings
    (Leg A already verified by the caller). idrows_by_pcode:
    {pcode: identity-manifest row}."""
    if not first_link:
        return {'schema': 'kbo_first_link_gate_v1',
                'result': 'not_applicable — no SAME_PLAYER '
                          'first-link asserted in this batch',
                'legs': {'A': 'not_applicable',
                         'B': 'not_applicable'}}
    if not args.first_link_extract:
        refuse('first-link Leg B: this batch asserts a '
             'SAME_PLAYER first-link for pcode(s) '
             + ', '.join(sorted(first_link))
             + ' but no pinned M4 defining-line extract was '
               'supplied — the missing input is '
               '--first-link-extract (schema '
               'kbo_m4_defining_line_extract_v1, the '
               'owner-extracted game-13988 staged read-back '
               'from the M4 run); a first-link batch cannot '
               'stage on Leg A alone (FIRST_LINK_CHECK_GAP.md)')
    ext_path = args.first_link_extract
    if not os.path.isfile(ext_path):
        refuse(f'first-link Leg B: extract file not found: '
             f'{ext_path}')
    ext = json.load(open(ext_path, encoding='utf-8'))
    if ext.get('schema') != FIRST_LINK_EXTRACT_SCHEMA:
        refuse('first-link Leg B: extract schema is '
             f"{ext.get('schema')!r}, expected "
             f'{FIRST_LINK_EXTRACT_SCHEMA!r}')
    ext_sha = sha256_file(ext_path)
    entries = {}
    for ent in ext.get('entries') or []:
        entries[str(ent.get('pcode'))] = ent
    out = {}
    for pc, (name, team) in sorted(first_link.items()):
        ir = idrows_by_pcode[pc]
        gid_q, quoted = parse_quoted_defining_line(
            ir['m5_promoted_identity_mapping'], pc)
        ent = entries.get(pc)
        if ent is None:
            refuse(f'first-link Leg B: the pinned extract has '
                 f'no entry for pcode {pc} — the assertion is '
                 f'not anchored to the M4 record, refusing')
        if ent.get('defining_line') is None:
            refuse(f'first-link Leg B: the pinned extract '
                 f'records NO defining line for pcode {pc} '
                 f'(no game-{ent.get("game_id")} appearance; '
                 f'{ent.get("note", "distinct player")}) — a '
                 f'first-link for this pcode would merge a '
                 f'distinct player into the existing identity, '
                 f'refusing')
        if int(ent.get('game_id', -1)) != gid_q:
            refuse(f'first-link Leg B: extract entry for pcode '
                 f'{pc} is for game {ent.get("game_id")} but '
                 f'the determination quotes game {gid_q} — '
                 f'refusing')
        ep = ent.get('existing_player') or {}
        if (ent.get('player_name'), ent.get('team')) != \
                (name, team) or (ep.get('name'), ep.get('team')) \
                != (name, team):
            refuse(f'first-link Leg B: extract entry for pcode '
                 f'{pc} ties it to '
                 f"({ent.get('player_name')}, {ent.get('team')})"
                 f' / existing player ({ep.get("name")}, '
                 f'{ep.get("team")}), but the batch asserts '
                 f'({name}, {team}) — refusing')
        dl = ent['defining_line']
        compared = sorted(quoted)
        for field in compared:
            if str(dl.get(field)) != quoted[field]:
                refuse(f'first-link Leg B: defining-line '
                     f'mismatch for pcode {pc} on field '
                     f'{field}: determination quotes '
                     f'{quoted[field]!r}, the pinned M4 '
                     f'extract records {dl.get(field)!r} — '
                     f'refusing')
        out[pc] = {
            'name': name, 'team': team, 'game_id': gid_q,
            'quoted_defining_line': quoted,
            'extract_defining_line': dl,
            'fields_compared': compared,
            'existing_player': {'name': ep.get('name'),
                                'team': ep.get('team')},
            'leg_a': 'staged-line fingerprint verified '
                     'against the batch staged row; derive '
                     '(name, team) consistency enforced',
            'leg_b': 'quoted defining line equals the pinned '
                     'M4 extract field by field on '
                     + ', '.join(compared)
                     + '; extract ties the pcode to the '
                       'existing player'}
    return {'schema': 'kbo_first_link_gate_v1',
            'result': 'pass — Leg A and Leg B both verified '
                      'for every asserted first-link',
            'extract_schema': FIRST_LINK_EXTRACT_SCHEMA,
            'extract_sha256': ext_sha,
            'extract_source': ext.get('provenance'),
            'entries': out}


# ----------------------------------------------------------------
# chronology (rev3, Q4): original queue positions + eligibility
# are recorded in every payload. Recording only — the lane
# never reorders, and no scheduler is built in this revision.
# ----------------------------------------------------------------
def queue_chronology(source_dir, game_ids, eligible, basis):
    block = {'eligible': eligible, 'basis': basis,
             'ordering': 'original queue positions recorded '
                         'per game; the batch keeps its '
                         'original position and the lane never '
                         'reorders (Q4)',
             'queue_file': 'queue/queue.csv',
             'queue_file_sha256': None, 'games': {},
             'batch_queue_position': None}
    qpath = os.path.join(source_dir, 'queue', 'queue.csv')
    if os.path.isfile(qpath):
        block['queue_file_sha256'] = sha256_file(qpath)
        pos = {}
        with open(qpath, newline='', encoding='utf-8') as f:
            for i, r in enumerate(csv.DictReader(f)):
                pos.setdefault(str(r.get('mykbo_id')), i)
        block['games'] = {str(g): pos.get(str(g))
                          for g in game_ids}
        vals = [v for v in block['games'].values()
                if v is not None]
        block['batch_queue_position'] = min(vals) if vals else None
    return block


# ----------------------------------------------------------------
# PARTIAL-GAME GATE + QUARANTINED-GAME EXCLUSION (rev3, Q1/Q2/
# Q8/Q12; BACKLOG_DESIGN §2/§4/§5.1). A separate gate with its
# own pinned input (--partial-manifest); the complete-night
# path above is never shared. The lane never constructs the
# manifest: it is issued by the source project or not at all.
# ----------------------------------------------------------------
def _partial_pinned_file(spec, night_dir, gid, label):
    if not isinstance(spec, dict) or not spec.get('file') \
            or not spec.get('sha256'):
        refuse(f'PARTIAL_GATE game {gid}: manifest entry for '
               f'{label} lacks file + sha256 — the partial '
               'manifest must pin every artifact it names')
    p = os.path.join(night_dir, spec['file'])
    if not os.path.isfile(p):
        refuse(f'PARTIAL_GATE game {gid}: manifest-named '
               f"{label} file not found: {spec['file']}")
    got = sha256_file(p)
    if got != spec['sha256']:
        fail(f'PARTIAL_GATE game {gid}: {label} hash mismatch: '
             f"{spec['file']} recomputes {got}, manifest pins "
             f"{spec['sha256']}")
    return p, got


def _sums_from_rows(rows):
    bat_r, bat_h, pit_o = {}, {}, {}
    for r in rows:
        c = r['raw_row']['cells']
        t = c['team']
        if r['row_kind'] == 'batter_game':
            bat_r[t] = bat_r.get(t, 0) + int(c['R'] or 0)
            bat_h[t] = bat_h.get(t, 0) + int(c['H'] or 0)
        else:
            pit_o[t] = pit_o.get(t, 0) + int(c['PitchingOuts']
                                             or 0)
    return {'batting_R_by_team': bat_r,
            'batting_H_by_team': bat_h,
            'pitching_outs_by_team': pit_o}


def build_partial(args, night_dir, roster_entries, promoted_sets):
    # --- the pinned input itself ------------------------------
    man_path = args.partial_manifest
    if not os.path.isfile(man_path):
        refuse('PARTIAL_GATE: missing pinned input '
               f'--partial-manifest — file not found: {man_path}')
    try:
        man = json.load(open(man_path, encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        refuse(f'PARTIAL_GATE: partial manifest is not usable '
               f'JSON: {e}')
    man_sha = sha256_file(man_path)
    if man.get('schema') != PARTIAL_MANIFEST_SCHEMA:
        refuse('PARTIAL_GATE: partial manifest schema is '
               f"{man.get('schema')!r}, expected "
               f'{PARTIAL_MANIFEST_SCHEMA}')
    if not man.get('manifest_version') \
            or not man.get('issued_by'):
        refuse('PARTIAL_GATE: partial manifest lacks '
               'manifest_version / issued_by — a partial batch '
               'manifest must be versioned and source-issued '
               '(the lane never constructs one)')
    coverage = man.get('coverage')
    if not isinstance(coverage, dict) \
            or not coverage.get('version') \
            or not coverage.get('scope'):
        refuse('PARTIAL_GATE: partial manifest lacks coverage '
               'version/scope (Q1: version and coverage fields '
               'are required)')
    wpin = man.get('workbook_pin')
    if not isinstance(wpin, dict) \
            or not wpin.get('baseline_sha256') \
            or not wpin.get('meaning'):
        refuse('PARTIAL_GATE: partial manifest lacks the '
               'workbook-state pin (P1: the identity of the '
               'workbook state the existing records were '
               'verified against, with its meaning stated)')
    run = json.load(open(os.path.join(night_dir, 'run.json'),
                         encoding='utf-8'))
    run_id = run['run_id']
    # Rev6: history shape validated before classification;
    # the partial path's recovery marking keys on
    # quarantine_history alone (rev3), so detail markers do
    # not mark a game recovered here.
    validate_history_shape(run, 'partial-gate path',
                           detail_markers=False)
    if man.get('night_run_id') != run_id:
        refuse('PARTIAL_GATE: partial manifest night_run_id '
               f"{man.get('night_run_id')!r} != run {run_id!r} "
               '— a manifest is issued for one night only')
    base_pin = str(run.get('baseline_sha256_verified') or '')
    base_hash = base_pin.split()[0] if base_pin else ''
    if wpin['baseline_sha256'] != base_hash:
        refuse('PARTIAL_GATE: workbook pin in the manifest '
               f"({wpin['baseline_sha256']}) does not match "
               f'the pin the night itself verified '
               f'({base_hash}) — the batch is stale and '
               'returns to the source desk (P-F6 shape)')
    if run.get('source_failures') not in (0, [], None):
        refuse('PARTIAL_GATE: source_failures = '
               f"{run.get('source_failures')} — this night "
               'IS a failed attempt: its SOURCE_FAILURE games '
               'stage nothing from it, ever, and this gate '
               'builds no in-night exclusion for them; such '
               'a game may return only in a LATER batch under '
               'the source-failure return path (Q3, rev4)')
    # Recovery detection here keys on quarantine_history ONLY,
    # deliberately narrower than the complete-night path's
    # marker set: every partial game's detail uses the word
    # "recovered" for extra-cells recovery on existing
    # records, so the rev2 detail-text marker would flag every
    # partial game (found by the rev3 tests, P-H1). A game
    # that was actually recovered was quarantined first, and
    # quarantine_history is the structural record of that.
    recovered = [str(g['mykbo_id']) for g in run['games']
                 if g.get('quarantine_history')]
    if recovered:
        refuse(f'PARTIAL_GATE: game(s) {recovered} carry a '
               'quarantine_history (recovered games) — a '
               'recovered game inside a partial night is '
               'outside this gate (R-GATE handles recovered '
               'games on the complete-night path only in '
               'this revision)')
    # --- classify the night's games ---------------------------
    partial_games, excluded_games, other = {}, {}, []
    sf_other = []
    for g in run['games']:
        gid = str(g['mykbo_id'])
        if g.get('outcome') == 'QUARANTINED':
            excluded_games[gid] = g
        elif g.get('outcome') == 'STAGED' \
                and g.get('priority') == 2 \
                and 'partial' in str(g.get('detail') or '').lower():
            partial_games[gid] = g
        elif g.get('outcome') in RETURN_FAILURE_OUTCOMES:
            sf_other.append(gid)
        else:
            other.append(gid)
    if sf_other:
        refuse('PARTIAL_GATE: game(s) '
               f'{sf_other} are recorded SOURCE_FAILURE / '
               'RELEASED_UNATTEMPTED in THIS night — the '
               'failed attempt itself stages nothing for '
               'them and this gate builds no in-night '
               'exclusion for source failures; the game may '
               'return only in a LATER batch under the '
               'source-failure return path (Q3, rev4)')
    if other:
        refuse('PARTIAL_GATE: game(s) '
               f'{other} are neither priority-2 validate-'
               'partial STAGED games nor QUARANTINED games — '
               'this gate admits partial nights only; clean, '
               'mixed, and source-failure nights stay on their '
               'own paths (or refused, where no path is built)')
    if not partial_games:
        refuse('PARTIAL_GATE: the night carries no partial '
               'games to stage — nothing-to-stage is not a '
               'partial batch')
    man_games = man.get('games')
    if not isinstance(man_games, dict):
        refuse('PARTIAL_GATE: partial manifest carries no '
               'games object')
    if set(man_games) != set(partial_games):
        refuse('PARTIAL_GATE: manifest game set '
               f'{sorted(man_games)} != the night\'s partial '
               f'game set {sorted(partial_games)} — the '
               'manifest must enumerate the full universe of '
               'every partial game in the night, and no others')
    man_excl = {}
    for ent in man.get('exclusions') or []:
        gid = str(ent.get('game_id'))
        if gid in man_excl:
            refuse(f'PARTIAL_GATE: exclusion for game {gid} '
                   'named twice in the manifest')
        man_excl[gid] = ent
    if set(man_excl) != set(excluded_games):
        missing = sorted(set(excluded_games) - set(man_excl))
        extra = sorted(set(man_excl) - set(excluded_games))
        refuse('QUARANTINE_EXCLUSION: the partial manifest '
               'does not identify the exclusion set of this '
               f'night (unidentified quarantined game(s): '
               f'{missing}; exclusion(s) naming non-quarantined '
               f'game(s): {extra}) — without the '
               'manifest-identified exclusion the whole-night '
               'refusal stands (Q2)')
    # --- nothing-staged invariant for excluded games ----------
    dir_files = os.listdir(night_dir)
    for gid in excluded_games:
        bad = [f for f in dir_files
               if f.startswith(f'staged_new_')
               and f.endswith(f'_{gid}.csv')]
        if bad:
            refuse('QUARANTINE_EXCLUSION: staged artifact(s) '
                   f'{bad} exist for QUARANTINED game {gid} — '
                   'the source-asserted nothing-staged '
                   'invariant is violated, so the manifest '
                   'itself is not trusted and the whole night '
                   'is refused (Q-F1 shape)')
    named_new = set()
    for gid, ent in man_games.items():
        for role in ('hitters', 'pitchers'):
            f = (ent.get('new_artifacts') or {}).get(role, {}) \
                .get('file')
            if f:
                named_new.add(f)
    stray = [f for f in dir_files
             if f.startswith('staged_new_')
             and f.endswith('.csv') and f not in named_new]
    if stray:
        refuse('PARTIAL_GATE: staged_new_* artifact(s) '
               f'{stray} are present in the night directory '
               'but not named by the partial manifest (P-F8 '
               'shape) — the manifest must account for every '
               'new-record artifact')
    # --- source-resolved exceptions register (rev4, Q7) -----
    sr_obj, sr_sha, sr_index = load_source_resolved_register(
        args)
    # --- per-game verification --------------------------------
    search_dirs = [night_dir] + args.extra_artifact_dir
    rows = []
    artifact_hashes = {'run.json': sha256_file(
        os.path.join(night_dir, 'run.json'))}
    artifact_hashes[f'partial_manifest:'
                    f'{os.path.basename(man_path)}'] = man_sha
    partial_block_games = {}
    context_games = {}
    idx = 0
    for gid, g in ((gid, partial_games[gid])
                   for gid in (str(x['mykbo_id'])
                               for x in run['games'])
                   if gid in partial_games):
        ent = man_games[gid]
        if ent.get('game_key') != g['game_key']:
            refuse(f'PARTIAL_GATE game {gid}: manifest '
                   'game_key disagrees with run.json')
        if ent.get('validation_mode') != 'validate-partial':
            refuse(f'PARTIAL_GATE game {gid}: manifest '
                   'validation_mode is '
                   f"{ent.get('validation_mode')!r}, expected "
                   "'validate-partial' (P5: the partial-mode "
                   'PASS is stated as such, never reworded)')
        na = ent.get('new_artifacts') or {}
        grows = []
        for kind, role, want_key in (
                ('batter_game', 'hitters', 'hitters'),
                ('pitcher_game', 'pitchers', 'pitchers')):
            spec = na.get(role)
            _p, h = _partial_pinned_file(spec, night_dir, gid,
                                         f'new {role} artifact')
            artifact_hashes[spec['file']] = h
            data = read_csv_rows(search_dirs, spec['file'],
                                 kind, gid, g['game_key'])
            want = (ent.get('new_counts') or {}).get(want_key)
            if want is None or len(data) != want:
                refuse(f'PARTIAL_GATE game {gid}: manifest '
                       f'new_counts.{want_key} = {want} but a '
                       f'fresh recount of {spec["file"]} finds '
                       f'{len(data)} rows (V2 new-record leg)')
            if len(data) != int(g[want_key]):
                refuse(f'PARTIAL_GATE game {gid}: manifest '
                       f'new count for {role} ({len(data)}) '
                       'disagrees with run.json '
                       f'({g[want_key]})')
            for _f, i, r, headers in data:
                raw = {'payload_kind': kind + '_row',
                       'source_file': spec['file'],
                       'source_row': i,
                       'mykbo_game_id': int(gid),
                       'cells': {hh: r[hh] for hh in headers}}
                grows.append({'row_index': idx,
                              'sheet_name': spec['file'],
                              'source_row': i, 'row_kind': kind,
                              'mykbo_game_id': int(gid),
                              'raw_row': raw,
                              'row_hash_sha256': row_hash(raw)})
                idx += 1
        if na.get('hitters_summary'):
            _p, h = _partial_pinned_file(
                na['hitters_summary'], night_dir, gid,
                'new hitters summary')
            artifact_hashes[na['hitters_summary']['file']] = h
        # harness evidence for the partial validation (P5)
        hp, hh = _partial_pinned_file(ent.get('harness_log'),
                                      night_dir, gid,
                                      'harness log')
        artifact_hashes[ent['harness_log']['file']] = hh
        htext = _read_text(hp)
        if 'HARNESS PASS' not in htext \
                or 'HARNESS FAIL' in htext \
                or '(partial)' not in htext:
            refuse(f'PARTIAL_GATE game {gid}: harness log is '
                   'not a partial-mode HARNESS PASS for this '
                   'game (P5)')
        # verified-existing enumeration (P1)
        ex_recs = ent.get('existing_records')
        if not isinstance(ex_recs, list):
            refuse(f'PARTIAL_GATE game {gid}: manifest does '
                   'not enumerate the verified-existing records '
                   '— a partial game without its existing half '
                   'has no denominator and is refused (P-F2 '
                   'shape)')
        ex_keys = []
        ex_counts = {'batter_game': 0, 'pitcher_game': 0}
        for rec in ex_recs:
            if not rec.get('name') or not rec.get('team') \
                    or rec.get('row_kind') not in ex_counts:
                refuse(f'PARTIAL_GATE game {gid}: existing '
                       f'record entry {rec!r} lacks name / '
                       'team / row_kind')
            ex_keys.append([rec['name'], rec['team'],
                            rec['row_kind']])
            ex_counts[rec['row_kind']] += 1
        # source-resolved labeling (rev4, Q7): a verified-
        # existing record is labeled source-resolved ONLY
        # when the pinned exceptions register enumerates it
        # (game, name, team, row_kind) with the workbook pin
        # this manifest verified against. A manifest claim
        # without the enumeration refuses; a register entry
        # for this game naming a record the manifest does not
        # enumerate refuses. The label never claims an
        # independently verified warehouse identity.
        sr_labeled = []
        if sr_index is not None:
            ex_key_set = {(k[0], k[1], k[2]) for k in ex_keys}
            for (egid, ename, eteam, ekind) in sr_index:
                if egid == gid and (ename, eteam, ekind) \
                        not in ex_key_set:
                    refuse(f'SOURCE_RESOLVED game {gid}: the '
                           'exceptions register enumerates '
                           f'record {(ename, eteam, ekind)} '
                           'for this game but the partial '
                           'manifest does not enumerate it as '
                           'verified-existing — the register '
                           'and the manifest disagree about '
                           'the record the exception applies '
                           'to (Q7)')
        for rec in ex_recs:
            key = (gid, rec['name'], rec['team'],
                   rec['row_kind'])
            reg_ent = sr_index.get(key) \
                if sr_index is not None else None
            if rec.get('identity_claim') == 'source_resolved' \
                    and reg_ent is None:
                if sr_index is None:
                    refuse(f'SOURCE_RESOLVED game {gid}: '
                           f"record {(rec['name'], rec['team'], rec['row_kind'])} "
                           'claims source-resolved treatment '
                           'but no exceptions register was '
                           'presented — missing pinned input '
                           'source_resolved_register '
                           '(--source-resolved-register) (Q7)')
                refuse(f'SOURCE_RESOLVED game {gid}: record '
                       f"{(rec['name'], rec['team'], rec['row_kind'])} "
                       'claims source-resolved treatment but '
                       'is not enumerated in the exceptions '
                       'register — the exception applies only '
                       'to records enumerated in the register, '
                       'keyed narrowly by (game, name, team, '
                       'row_kind) (Q7)')
            if reg_ent is not None:
                if reg_ent['workbook_pin'] \
                        != wpin['baseline_sha256']:
                    refuse(f'SOURCE_RESOLVED game {gid}: '
                           'the register entry for record '
                           f"{(rec['name'], rec['team'], rec['row_kind'])} "
                           'carries workbook pin '
                           f"{reg_ent['workbook_pin']} != the "
                           'partial manifest\'s workbook pin '
                           f"({wpin['baseline_sha256']}) — "
                           'the label must carry the workbook '
                           'pin the existing records were '
                           'verified against (Q7)')
                sr_labeled.append({
                    'name': rec['name'], 'team': rec['team'],
                    'row_kind': rec['row_kind'],
                    'label': 'source_resolved',
                    'source_name': reg_ent['source_name'],
                    'workbook_pin': reg_ent['workbook_pin'],
                    'identity_status': 'declared resolved '
                        'by the named source against the '
                        'pinned workbook state; NOT an '
                        'independently verified warehouse '
                        'identity (Q7)'})
        man_exc = ent.get('existing_counts') or {}
        if man_exc.get('hitters') != ex_counts['batter_game'] \
                or man_exc.get('pitchers') \
                != ex_counts['pitcher_game']:
            refuse(f'PARTIAL_GATE game {gid}: manifest '
                   'existing_counts disagree with its own '
                   'enumerated existing records')
        if len(ex_recs) != int(g.get('existing_records_verified')
                               or 0):
            refuse(f'PARTIAL_GATE game {gid}: manifest '
                   f'enumerates {len(ex_recs)} verified-'
                   'existing records but run.json records '
                   f"{g.get('existing_records_verified')} — "
                   'the universe enumeration is incomplete or '
                   'overstated (P1)')
        uni = ent.get('universe_counts') or {}
        new_h = (ent.get('new_counts') or {}).get('hitters')
        new_p = (ent.get('new_counts') or {}).get('pitchers')
        if uni.get('hitters') != new_h + ex_counts['batter_game'] \
                or uni.get('pitchers') \
                != new_p + ex_counts['pitcher_game']:
            refuse(f'PARTIAL_GATE game {gid}: universe '
                   'arithmetic does not close (new + existing '
                   '!= declared universe) (P-F3 shape)')
        # extra-cells recoveries (P3): declared, never staged;
        # the enumeration must match run.json exactly.
        run_extra = sorted(
            (x.rsplit('.', 1)[0], x.rsplit('.', 1)[1])
            for x in (g.get('extra_cells') or []))
        man_extra = []
        ex_by_name = {}
        for k in ex_keys:
            ex_by_name.setdefault(k[0], set()).add(k[1])
        for rec in ent.get('extra_cells') or []:
            if not rec.get('name') or not rec.get('cell'):
                refuse(f'PARTIAL_GATE game {gid}: extra-cell '
                       f'entry {rec!r} lacks name / cell (P3)')
            if ex_by_name.get(rec['name']) != {rec.get('team')}:
                refuse(f'PARTIAL_GATE game {gid}: extra cell '
                       f"{rec['name']}.{rec['cell']} does not "
                       'resolve to exactly one verified-'
                       'existing record of this game (P3)')
            man_extra.append((rec['name'], rec['cell']))
        if sorted(man_extra) != run_extra:
            refuse(f'PARTIAL_GATE game {gid}: manifest '
                   'extra-cells enumeration disagrees with '
                   'run.json (an extra-cells recovery not '
                   'enumerated in P3 refuses the batch; P-F5 '
                   'shape)')
        # declared totals (P4/Q8)
        d_tot = ent.get('declared_totals')
        d_ex = ent.get('declared_existing_sums')
        if d_tot:
            if not ent.get('declared_totals_meaning') \
                    or not ent.get('declared_totals_source'):
                refuse(f'PARTIAL_GATE game {gid}: declared '
                       'totals are present but their meaning '
                       'and source evidence are not explicit '
                       'in the manifest — declared totals are '
                       'accepted only when both are stated (Q8)')
            if not d_ex:
                refuse(f'PARTIAL_GATE game {gid}: declared '
                       'totals present but the declared '
                       'existing-record sums are missing — the '
                       'declared-totals leg cannot run (P4)')
        partial_block_games[gid] = {
            'game_key': g['game_key'],
            'validation_mode': 'validate-partial',
            'provenance_class': 'partial',
            'new_counts': {'hitters': new_h,
                           'pitchers': new_p},
            'existing_records': ex_keys,
            'source_resolved_records': sr_labeled,
            'existing_counts': {
                'hitters': ex_counts['batter_game'],
                'pitchers': ex_counts['pitcher_game']},
            'universe_counts': {'hitters': uni.get('hitters'),
                                'pitchers': uni.get('pitchers')},
            'extra_cells': [
                {'name': n,
                 'team': [k[1] for k in ex_keys
                          if k[0] == n][0],
                 'cell': c}
                for (n, c) in sorted(man_extra)],
            'extra_cells_disposition': 'declared-not-staged '
                                       '(P3)',
            'declared_totals_mode': 'declared' if d_tot
                                    else 'not_supplied',
            'declared_totals': d_tot,
            'declared_existing_sums': d_ex,
            'checks': {
                'V2_new_recount': 'pass',
                'V_universe_closure': 'pass',
                'V_extra_cells_enumeration': 'pass',
                'V_workbook_rows_recount': 'NOT_CHECKED '
                    '(the lane does not hold the existing '
                    'rows; the existing half is verified as a '
                    'declaration against the workbook pin, '
                    'BACKLOG_DESIGN §4.4 V2)',
                'V5_game_level': 'exercised at derive '
                    '(declared-totals leg) when totals are '
                    'supplied; NOT_CHECKED when not supplied '
                    '(Q8)'}}
        context_games[gid] = {
            'existing_keys': ex_keys,
            'existing_count': len(ex_recs),
            'declared_existing_sums': d_ex,
            'declared_totals': d_tot}
        rows.extend(grows)
    # --- exclusions (Q2) ---------------------------------------
    exclusions_block = []
    context_excl = {}
    for gid, g in ((gid, excluded_games[gid])
                   for gid in (str(x['mykbo_id'])
                               for x in run['games'])
                   if gid in excluded_games):
        ent = man_excl[gid]
        if ent.get('reason_code') != EXCLUDED_QUARANTINED:
            refuse(f'QUARANTINE_EXCLUSION game {gid}: '
                   'manifest exclusion reason_code is '
                   f"{ent.get('reason_code')!r}, expected "
                   f'{EXCLUDED_QUARANTINED}')
        cit = ent.get('conflict_citation')
        if not cit or cit not in str(g.get('detail') or ''):
            refuse(f'QUARANTINE_EXCLUSION game {gid}: the '
                   'manifest conflict citation is absent or '
                   'is not verbatim in the source game record '
                   '— the exclusion must carry the conflict '
                   'citation pinned from the source (Q2)')
        hp, hh = _partial_pinned_file(ent.get('harness_log'),
                                      night_dir, gid,
                                      'exclusion harness log')
        artifact_hashes[ent['harness_log']['file']] = hh
        if 'HARNESS FAIL' not in _read_text(hp):
            refuse(f'QUARANTINE_EXCLUSION game {gid}: the '
                   'pinned harness log does not record the '
                   'HARNESS FAIL that quarantined the game')
        uc = ent.get('declared_universe_counts') or {}
        if not isinstance(uc.get('hitters'), int) \
                or not isinstance(uc.get('pitchers'), int):
            refuse(f'QUARANTINE_EXCLUSION game {gid}: the '
                   'manifest does not declare the excluded '
                   "game's compiled universe counts — the "
                   'game must be counted in the batch totals '
                   'with its disposition (Q2)')
        exclusions_block.append({
            'game_id': int(gid), 'game_key': g['game_key'],
            'reason_code': EXCLUDED_QUARANTINED,
            'disposition': 'EXCLUDED',
            'conflict_citation': cit,
            'harness_log': {'file': ent['harness_log']['file'],
                            'sha256': hh},
            'declared_universe_counts': {
                'hitters': uc['hitters'],
                'pitchers': uc['pitchers']},
            'staged_rows': 0,
            'counted_in_batch_totals': True,
            'trusted_path': 'excluded entirely — not staged; '
                            'quarantine is never overridden '
                            'by the lane (Q2)'})
        context_excl[gid] = {
            'reason_code': EXCLUDED_QUARANTINED,
            'declared_universe_records': uc['hitters']
            + uc['pitchers']}
    # --- source-failure return path (rev4, Q3) ---------------
    # A partial game in this LATER batch may itself carry a
    # prior SOURCE_FAILURE history (in an earlier night); the
    # return basis is verified here, on the partial path with
    # the later_validated_batch basis only (a recovery-dataset
    # return runs on the complete-night path).
    return_block, _sf_ctx = verify_source_failure_returns(
        args, night_dir, run, partial_games, rows,
        artifact_hashes, {}, allow_recovery=False)
    # --- source-resolved register block (rev4, Q7) -------------
    if sr_obj is not None:
        applied = []
        for gid2, blk in partial_block_games.items():
            for rec in blk['source_resolved_records']:
                applied.append({'game_id': int(gid2),
                                'name': rec['name'],
                                'team': rec['team'],
                                'row_kind': rec['row_kind']})
        sr_block = {
            'schema': SOURCE_RESOLVED_SCHEMA,
            'result': 'pass — every source-resolved label in '
                      'this batch is enumerated in the '
                      'pinned exceptions register, keyed '
                      'narrowly, with the source name and '
                      'the workbook pin carried on the '
                      'label (Q7)',
            'register_file': os.path.basename(
                args.source_resolved_register),
            'register_sha256': sr_sha,
            'register_version': sr_obj.get('register_version'),
            'sunset_condition': sr_obj.get('sunset_condition'),
            'entries_total': len(sr_index),
            'entries_applied': applied,
            'label_wording': 'source_resolved — declared '
                'resolved by the named source against the '
                'pinned workbook state; NOT an independently '
                'verified warehouse identity (Q7). The '
                'exception lapses when a warehouse identity '
                'check becomes available (see '
                'sunset_condition).'}
    else:
        sr_block = {
            'result': 'not_applicable — no source-resolved '
                      'exceptions register presented; no '
                      'existing record is labeled '
                      'source-resolved in this batch'}
    # --- derive over the staged subset -------------------------
    game_key_map = {int(gid): g['game_key']
                    for gid, g in partial_games.items()}
    derived, hard = derive(
        [{'row_index': r['row_index'], 'sheet_name': r['sheet_name'],
          'row_kind': r['row_kind'],
          'mykbo_game_id': r['mykbo_game_id'],
          'cells': r['raw_row']['cells']} for r in rows],
        roster_entries, {}, {}, {}, promoted_sets, game_key_map,
        None, {'games': context_games,
               'exclusions': context_excl})
    if hard:
        fail('identity hard errors: ' + '; '.join(hard))
    ambiguity_stop_refusal(derived)
    for gid, chk in (derived.get('partial_checks') or {}).items():
        partial_block_games[gid]['checks']['V5_game_level'] = \
            chk['v5_game_level']
    # --- batch totals: the universe identity must close --------
    rec_staged = len(rows)
    rec_existing = sum(len(v['existing_records'])
                       for v in partial_block_games.values())
    rec_excluded = sum(e['declared_universe_counts']['hitters']
                       + e['declared_universe_counts']['pitchers']
                       for e in exclusions_block)
    rec_universe = sum(
        v['universe_counts']['hitters']
        + v['universe_counts']['pitchers']
        for v in partial_block_games.values()) + rec_excluded
    if rec_staged + rec_existing + rec_excluded != rec_universe:
        fail('PARTIAL_GATE: night-level universe identity does '
             'not close (staged + verified_existing + '
             'excluded != declared universe)')
    batch_totals = {
        'games_in_night': len(partial_games) + len(excluded_games),
        'games_staged': len(partial_games),
        'games_excluded': len(excluded_games),
        'records_staged': rec_staged,
        'records_verified_existing': rec_existing,
        'records_excluded': rec_excluded,
        'records_universe': rec_universe,
        'identity': 'records_staged + records_verified_'
                    'existing + records_excluded = '
                    'records_universe (BACKLOG_DESIGN §2)'}
    cov_v = coverage['version']
    dataset_key = (f'kbo_partial_night_'
                   f"{run_id[len('nightly-'):]}_"
                   f'{cov_v}_{man_sha[:12]}')
    counts = {'hitters': sum(int(g['hitters'])
                             for g in partial_games.values()),
              'pitchers': sum(int(g['pitchers'])
                              for g in partial_games.values()),
              'rows': len(rows)}
    batch = {
        'manifest_kind': 'run_json_partial',
        'manifest_file': 'run.json',
        'manifest_sha256': artifact_hashes['run.json'],
        'games': [int(g['mykbo_id']) for g in run['games']],
        'staged_games': [int(gid) for gid in partial_games],
        'excluded_games': [int(gid) for gid in excluded_games],
        'game_keys': {str(g['mykbo_id']): g['game_key']
                      for g in run['games']},
        'manifest_counts': counts,
        'batch_completeness': 'partial',
        'dataset_key': dataset_key,
        'dataset_lineage': {
            'dataset_key': dataset_key,
            'coverage_version': cov_v,
            'coverage_scope': coverage['scope'],
            'partial_manifest_sha256': man_sha,
            'night_run_id': run_id,
            'identity_basis': 'source partial-manifest pin + '
                              'coverage version (Q12); the '
                              'key is not derived from date '
                              'or game alone, and later '
                              'coverage arrives under a new '
                              'coverage version with this '
                              'lineage record as its '
                              'predecessor',
            'supersedes': None},
        'partial_gate': {
            'schema': PARTIAL_MANIFEST_SCHEMA,
            'result': 'pass — partial-game gate (Q1): every '
                      'partial game verified against the '
                      'source-issued partial manifest pinned '
                      'below; the batch is flagged partial '
                      'and is never a complete night',
            'partial': True,
            'manifest_file': os.path.basename(man_path),
            'manifest_sha256': man_sha,
            'manifest_version': man['manifest_version'],
            'issued_by': man['issued_by'],
            'coverage': coverage,
            'workbook_pin': wpin,
            'games': partial_block_games,
            'batch_totals': batch_totals},
        'quarantine_gate': {
            'result': ('pass — quarantined game(s) excluded '
                       'under manifest-identified exclusion '
                       '(Q2); counted in batch totals, zero '
                       'rows staged, quarantine not overridden'
                       if exclusions_block else
                       'not_applicable — no quarantined games '
                       'in this night'),
            'exclusions': exclusions_block},
        'source_failure_return_gate': return_block or {
            'result': 'not_applicable — no game in this '
                      'batch carries a prior SOURCE_FAILURE '
                      '/ RELEASED_UNATTEMPTED record'},
        'source_resolved_register': sr_block,
        'batch_gate_evidence': {
            'V0': 'run.json + the source partial manifest + '
                  'every artifact they pin recomputed at '
                  'build; the set is pinned in the '
                  'registration record and cross-checked by '
                  'the loader at L0',
            'V1': 'per-game partial-mode harness PASS '
                  '(stated as partial, never reworded) + '
                  'run.json source_failures none (checked at '
                  'build)',
            'V2': 'new-record CSVs recounted fresh against '
                  'run.json and the manifest; the verified-'
                  'existing half is verified as a DECLARATION '
                  'against the workbook pin (the lane does '
                  'not hold those rows) and that leg is '
                  'recorded NOT_CHECKED in the per-game checks',
            'V4_disjoint': 'batch game set (staged + '
                  'excluded) intersected with the '
                  'promoted-pool snapshot pinned in this '
                  'payload',
            'V5_declared_totals': 'staged sums + manifest-'
                  'declared existing sums vs declared '
                  'full-game totals, per game at derive; '
                  'NOT_CHECKED per game where the manifest '
                  'supplies no totals (Q8)',
            'V6': 'register-set gate recomputed at build '
                  'over the pinned register set (see '
                  'dispute_gate block); overlap must be '
                  'empty — excluded games are checked too',
            'PARTIAL_GATE': 'see the partial_gate block '
                  '(Q1); distinct from the complete-night '
                  'path, own pinned input, own flag',
            'QUARANTINE_EXCLUSION': 'see the quarantine_gate '
                  'block (Q2)',
            'SOURCE_FAILURE_RETURN': 'see the '
                  'source_failure_return_gate block (Q3, '
                  'rev4); a game of this batch with a prior '
                  'source-failure record returns only under '
                  'a declared, pinned return basis',
            'SOURCE_RESOLVED': 'see the '
                  'source_resolved_register block (Q7, '
                  'rev4); source-resolved labels apply only '
                  'to register-enumerated existing records',
            'R_GATE': 'not_applicable — a partial night '
                  'carrying recovery markers is refused by '
                  'the partial gate'},
        'v5_game_crosscheck': game_crosscheck(rows),
        'recovery_gate': {'result': 'not_applicable — no '
                                    'recovered games in this '
                                    'night'},
        'supersession': None,
        'chronology_basis': 'partial-game gate (Q1) with '
                            'quarantined-game exclusion (Q2) '
                            'where identified in the source '
                            'manifest'}
    return run_id, rows, derived, batch, artifact_hashes


# ----------------------------------------------------------------
# batch builders
# ----------------------------------------------------------------
def build_original(args, night_dir, roster_entries, promoted_sets):
    run = json.load(open(os.path.join(night_dir, 'run.json'),
                         encoding='utf-8'))
    run_id = run['run_id']
    # Rev6: history shape is validated before ANY
    # classification (quarantine scan, recovery detection).
    validate_history_shape(run, 'complete-night path')
    # Quarantined games refuse the whole night on this
    # (complete-night) path: game-level exclusion (Q2, rev3)
    # exists ONLY inside the partial gate, driven by the
    # source partial manifest; a night presented without
    # --partial-manifest keeps this refusal. The scan runs
    # before every other per-game check so the refusal always
    # names the quarantined game(s).
    quarantined = [str(g['mykbo_id']) for g in run['games']
                   if g.get('outcome') == 'QUARANTINED']
    if quarantined:
        refuse(f'QUARANTINED_GAME_REFUSAL: game(s) '
               f'{quarantined} are QUARANTINED — a quarantined '
               'game is never staged by the lane and no '
               'manifest-identified exclusion was presented '
               'through the partial gate; the whole night is '
               'refused')
    recovered = {str(g['mykbo_id']): g for g in run['games']
                 if game_recovery_markers(g)}
    # The source writes source_failures as 0 on clean nights
    # and [] on partial nights; both mean "none". Anything else
    # (a count, a non-empty list) refuses.
    if run.get('source_failures') not in (0, [], None):
        refuse(f"source_failures = {run.get('source_failures')}")
    m = re.search(r'(\d+) of (\d+) PASS',
                  run.get('validation_summary', ''))
    if not m or m.group(1) != m.group(2):
        refuse('run.json validation_summary does not show a '
               'full PASS sweep: '
               + str(run.get('validation_summary'))[:120])
    games = []
    for g in run['games']:
        if g.get('priority') != 1:
            refuse(f"game {g['mykbo_id']} is priority "
                   f"{g.get('priority')} — priority-2 partial "
                   'games are outside the lane\'s proven scope')
        if g.get('outcome') != 'STAGED':
            refuse(f"game {g['mykbo_id']} outcome "
                   f"{g.get('outcome')} != STAGED")
        if 'partial' in str(g.get('detail') or '').lower():
            refuse(f"game {g['mykbo_id']} is a validate-partial "
                   'game — partial games are admitted only '
                   'through the partial gate with a source '
                   'partial manifest (--partial-manifest), '
                   'which was not presented')
        games.append((str(g['mykbo_id']), g['game_key'],
                      g['hitters'], g['pitchers']))
    if any(f.startswith('staged_new_')
           for f in os.listdir(night_dir)):
        refuse('night directory carries staged_new_* partial '
               'artifacts — outside the lane\'s proven scope')
    search_dirs = [night_dir] + args.extra_artifact_dir
    resolver = lambda gid: resolve_active_original(night_dir, gid)  # noqa: E731
    game_files = {}
    for gid, _k, _h, _p in games:
        hit_f, pit_f, _hf, _hh, _sup = resolver(gid)
        game_files[gid] = (hit_f, pit_f)
    rows, artifact_hashes, harness_files = rows_from_games(
        search_dirs, games, resolver)
    # Source-failure return pre-scan (rev4, Q3): games of
    # this batch that an earlier night recorded SOURCE_FAILURE
    # / RELEASED_UNATTEMPTED. A game returning through a
    # recovery dataset is exempt from the plain harness-PASS
    # check on its original log, exactly like a recovered
    # game; the return verification below runs the R-GATE
    # over both logs instead.
    sf_robj, _sf_rsha = load_return_input(args)
    sf_found_pre = prior_failure_scan(
        args.source_dir, [g[0] for g in games], run_id)
    sf_recovery_gids = {
        gid for gid in sf_found_pre
        if ((sf_robj or {}).get('games') or {}).get(
            gid, {}).get('return_basis') == 'recovery_dataset'}
    # Recovered games are exempt from the plain harness-PASS
    # check on their ORIGINAL log (which records the FAIL);
    # R-GATE below checks both logs instead. The exemption is
    # keyed to the recovered game ids only.
    harness_check(night_dir,
                  {g: f for g, f in harness_files.items()
                   if g not in recovered
                   and g not in sf_recovery_gids},
                  search_dirs)
    artifact_hashes['run.json'] = sha256_file(
        os.path.join(night_dir, 'run.json'))
    for gid, fname in harness_files.items():
        artifact_hashes[fname] = sha256_file(
            locate(fname, search_dirs))
    recovery_gate = {'result': 'not_applicable — no recovered '
                               'games in this night'}
    recovery_context = None
    if recovered:
        recovery_gate, recovery_context = verify_recovery_gate(
            args, night_dir, run, recovered, rows,
            artifact_hashes, game_files)
    # Source-failure return verification (rev4, Q3): refuses
    # unless every prior-failure game of this batch carries
    # a declared, verified return basis.
    return_block, sf_context = verify_source_failure_returns(
        args, night_dir, run,
        {str(g['mykbo_id']): g for g in run['games']},
        rows, artifact_hashes, game_files, allow_recovery=True)
    if sf_context:
        recovery_context = {**(recovery_context or {}),
                            **sf_context}
    game_key_map = {int(g[0]): g[1] for g in games}
    derived, hard = derive(
        [{'row_index': r['row_index'], 'sheet_name': r['sheet_name'],
          'row_kind': r['row_kind'],
          'mykbo_game_id': r['mykbo_game_id'],
          'cells': r['raw_row']['cells']} for r in rows],
        roster_entries, {}, {}, {}, promoted_sets, game_key_map,
        recovery_context)
    if hard:
        fail('identity hard errors: ' + '; '.join(hard))
    ambiguity_stop_refusal(derived)
    if recovery_context and \
            derived['gates'].get('V5_recovery') != 'pass':
        refuse('R-GATE R4: the amended walk-off outs rule does '
               'not reproduce on the staged rows: '
               + json.dumps(derived.get('recovery_rule_checks')))
    counts = {'hitters': sum(g[2] for g in games),
              'pitchers': sum(g[3] for g in games),
              'rows': len(rows)}
    batch = {
        'manifest_kind': 'run_json', 'manifest_file': 'run.json',
        'manifest_sha256': artifact_hashes['run.json'],
        'games': [int(g[0]) for g in games],
        'game_keys': {str(g[0]): g[1] for g in games},
        'manifest_counts': counts,
        'batch_gate_evidence': {
            'V0': 'run.json + supersession records + active '
                  'artifact hashes recomputed at build; the set '
                  'is pinned in the registration record and '
                  'cross-checked by the loader at L0',
            'V1': 'run.json validation_summary full PASS sweep; '
                  'source_failures 0; harness PASS at the active '
                  'version of every game (checked at build)',
            'V2': 'fresh CSV recount equals run.json per-game '
                  'counts (checked at build, rechecked from the '
                  'read-back at load)',
            'V4_disjoint': 'batch game set intersected with '
                  'the promoted-pool snapshot pinned in this '
                  'payload (owner-side fact; the importer has '
                  'no SELECT on dataset_promotion)',
            'V6': 'register-set gate recomputed at build over '
                  'the pinned register set (see dispute_gate '
                  'block); overlap must be empty',
            'R_GATE': 'recovery gate (rev2): see the '
                  'recovery_gate block; not_applicable when '
                  'the night carries no recovered games',
            'SOURCE_FAILURE_RETURN': 'source-failure '
                  'return path (rev4, Q3): see the '
                  'source_failure_return_gate block; a game '
                  'with a prior source-failure record '
                  'returns only under a declared, pinned '
                  'return basis (later validated batch, or '
                  'a recovery dataset passing R-GATE)'},
        'v5_game_crosscheck': game_crosscheck(rows),
        'recovery_gate': recovery_gate,
        'source_failure_return_gate': return_block or {
            'result': 'not_applicable — no game in this '
                      'batch carries a prior SOURCE_FAILURE '
                      '/ RELEASED_UNATTEMPTED record'},
        'supersession': None,
    }
    return run_id, rows, derived, batch, artifact_hashes


def build_corrected(args, night_dir, roster_entries, promoted_sets):
    man_path = os.path.join(night_dir, 'run.corrected-v2.json')
    man = json.load(open(man_path, encoding='utf-8'))
    if not str(man.get('manifest_kind', '')).startswith(
            'CORRECTED_RUN_MANIFEST'):
        fail('run.corrected-v2.json is not a CORRECTED_RUN_MANIFEST')
    # Rev6: history shape validated before classification.
    validate_history_shape(man, 'corrected-manifest path')
    run_id = man['run_id']
    if man.get('source_failures') not in (0, [], None):
        refuse('corrected manifest source_failures != 0')
    quarantined = [str(g['mykbo_id']) for g in man['games']
                   if g.get('outcome') == 'QUARANTINED']
    if quarantined:
        refuse(f'QUARANTINED_GAME_REFUSAL: game(s) '
               f'{quarantined} are QUARANTINED in the corrected '
               'manifest — never staged by the lane; the '
               'corrected path carries no exclusion handling '
               '(exclusion exists only in the partial gate)')
    recovered = [str(g['mykbo_id']) for g in man['games']
                 if game_recovery_markers(g)]
    if recovered:
        refuse(f'R-GATE game(s) {recovered}: the corrected-'
               'manifest path carries no recovery-evidence '
               'gate in this defensive revision — missing '
               'pinned input recovery_evidence for the '
               'corrected path; refused rather than admitted '
               'around the R-GATE')
    search_dirs = [night_dir] + args.extra_artifact_dir
    artifact_hashes = {'run.corrected-v2.json': sha256_file(man_path)}
    # lineage: the corrected manifest supersedes run.json, which
    # must be present and byte-identical to its pin.
    sup = man['supersession']
    orig_sha = sha256_file(os.path.join(night_dir, 'run.json'))
    if orig_sha != sup['supersedes_manifest']['sha256']:
        fail('run.json hash != corrected manifest '
             'supersedes_manifest pin (lineage break)')
    artifact_hashes['run.json'] = orig_sha
    games = []
    active = {}   # gid -> (hit_file, pit_file)
    harness_files = {}
    for g in man['games']:
        gid = str(g['mykbo_id'])
        if g.get('priority') != 1 or g.get('outcome') != 'STAGED':
            refuse(f'corrected game {gid} is not a priority-1 '
                   'STAGED game')
        games.append((gid, g['game_key'], g['hitters'],
                      g['pitchers']))
        for role in ('active_hitters_artifact',
                     'active_pitchers_artifact', 'raw_capture',
                     'harness_evidence'):
            ent = g[role]
            p = locate(ent['file'], search_dirs)
            if p is None:
                fail(f'corrected artifact missing: {ent["file"]}')
            got = sha256_file(p)
            if got != ent['sha256']:
                fail(f'corrected artifact hash mismatch: '
                     f'{ent["file"]}')
            artifact_hashes[ent['file']] = got
        active[gid] = (g['active_hitters_artifact']['file'],
                       g['active_pitchers_artifact']['file'])
        harness_files[gid] = g['harness_evidence']['file']
        if 'HARNESS PASS' not in g['harness_evidence'].get(
                'result', ''):
            fail(f'corrected harness evidence not PASS for {gid}')
    harness_check(night_dir, harness_files, search_dirs)
    # changed + added artifacts (lineage continuity)
    changed_files = []
    for ch in sup.get('changed_artifacts', []):
        old_new = ch['file'].split(' -> ')
        if len(old_new) != 2:
            fail(f'changed_artifacts entry unparsable: {ch["file"]}')
        old_f, new_f = old_new
        po = locate(old_f, search_dirs)
        pn = locate(new_f, search_dirs)
        if po is None or pn is None:
            fail(f'changed artifact pair missing: {ch["file"]}')
        if sha256_file(po) != ch['v1_sha256'] \
                or sha256_file(pn) != ch['v2_sha256']:
            fail(f'changed artifact lineage mismatch: {ch["file"]}')
        artifact_hashes[old_f] = ch['v1_sha256']
        artifact_hashes[new_f] = ch['v2_sha256']
        changed_files.append((old_f, new_f))
    identity_manifest = None
    for ad in sup.get('added_artifacts', []):
        p = locate(ad['file'], search_dirs)
        if p is None or sha256_file(p) != ad['sha256']:
            fail(f'added artifact missing/hash mismatch: '
                 f'{ad["file"]}')
        artifact_hashes[ad['file']] = ad['sha256']
        if 'identity_disambiguation' in ad['file']:
            identity_manifest = p
    if identity_manifest is None:
        fail('corrected manifest carries no identity manifest '
             'among its added artifacts')
    # rows at the corrected (active) versions
    def resolver(gid):
        hit_f, pit_f = active[gid]
        return hit_f, pit_f, harness_files[gid], {}, {}
    rows, _h, _hf = rows_from_games(search_dirs, games, resolver)
    # Source-failure return verification (rev4, Q3): a
    # corrected manifest is itself a later source-issued
    # validated batch, so the later_validated_batch basis is
    # admissible here; the recovery_dataset basis is not
    # (this path carries no R-GATE, as in rev2/rev3).
    return_block, _sf_ctx = verify_source_failure_returns(
        args, night_dir, man,
        {str(g['mykbo_id']): g for g in man['games']},
        rows, artifact_hashes, active, allow_recovery=False)
    # rows of the superseded (original) set, for the diff
    orig_rows, _oh, _ohf = build_original_rows_only(args, night_dir)
    if [r['row_hash_sha256'] for r in orig_rows] and \
            len(orig_rows) != len(rows):
        fail('corrected row count differs from the superseded '
             'set — row_index alignment undefined')
    changed_idx = sorted(
        i for i in range(len(rows))
        if rows[i]['row_hash_sha256'] != orig_rows[i]
        ['row_hash_sha256'])
    superseded_digest = set_digest(
        [(r['row_index'], r['row_hash_sha256']) for r in orig_rows])
    # identity manifest: pcode assignments + fingerprints
    pcode_by_row = {}
    fingerprints = {}
    first_link = {}
    idrows_by_pcode = {}
    with open(identity_manifest, newline='', encoding='utf-8') as f:
        idrows = list(csv.DictReader(f))
    by_index = {r['row_index']: r for r in rows}
    for ir in idrows:
        gid = ir['mykbo_game_id']
        starter = (ir['starter'] == 'Yes')
        cands = [r for r in rows
                 if r['mykbo_game_id'] == int(gid)
                 and r['row_kind'] == 'pitcher_game'
                 and r['raw_row']['cells'].get('pitcher')
                 == ir['player_name']
                 and r['raw_row']['cells'].get('team') == ir['team']
                 and (r['raw_row']['cells'].get('Starter') == 'Yes')
                 == starter]
        if len(cands) != 1:
            fail(f'identity manifest row {ir["kbo_pcode"]} '
                 f'matches {len(cands)} staged rows')
        r = cands[0]
        fp = parse_fingerprint(ir['staged_line_fingerprint'])
        cells = r['raw_row']['cells']
        for field, want in fp.items():
            if str(cells.get(field)) != want:
                fail(f'fingerprint mismatch on row '
                     f'{r["row_index"]} field {field}: staged '
                     f'{cells.get(field)!r} != manifest {want!r}')
        pcode_by_row[r['row_index']] = ir['kbo_pcode']
        idrows_by_pcode[ir['kbo_pcode']] = ir
        fingerprints[str(r['row_index'])] = fp
        mapping = ir['m5_promoted_identity_mapping']
        if mapping.startswith('SAME_PLAYER'):
            first_link[ir['kbo_pcode']] = (ir['player_name'],
                                           ir['team'])
        elif not mapping.startswith('DISTINCT'):
            fail(f'unrecognized identity determination: {mapping}')
    # cross-check the manifest's own determination block
    det = man.get('identity_determination') or {}
    det_pcodes = {str(det[k]['kbo_pcode']) for k in
                  ('starter_row', 'reliever_row') if k in det}
    if det_pcodes and det_pcodes != set(pcode_by_row.values()):
        fail('identity_determination pcodes disagree with the '
             'identity manifest')
    # first-link Leg B (rev5): every SAME_PLAYER assertion is
    # anchored to the pinned M4 defining-line extract before
    # derivation; a missing extract or a mismatch refuses here.
    first_link_gate = verify_first_link_leg_b(
        args, first_link, idrows_by_pcode)
    game_key_map = {int(g[0]): g[1] for g in games}
    derived, hard = derive(
        [{'row_index': r['row_index'], 'sheet_name': r['sheet_name'],
          'row_kind': r['row_kind'],
          'mykbo_game_id': r['mykbo_game_id'],
          'cells': r['raw_row']['cells']} for r in rows],
        roster_entries, pcode_by_row, first_link, {},
        promoted_sets, game_key_map)
    if hard:
        fail('identity hard errors: ' + '; '.join(hard))
    ambiguity_stop_refusal(derived)
    counts = {'hitters': sum(g[2] for g in games),
              'pitchers': sum(g[3] for g in games),
              'rows': len(rows)}
    batch = {
        'manifest_kind': 'corrected_run_manifest',
        'manifest_file': 'run.corrected-v2.json',
        'manifest_sha256': artifact_hashes[
            'run.corrected-v2.json'],
        'games': [int(g[0]) for g in games],
        'game_keys': {str(g[0]): g[1] for g in games},
        'manifest_counts': counts,
        'batch_gate_evidence': {
            'V0': 'corrected manifest + every artifact it pins '
                  '(active set, changed pair lineage, added '
                  'artifacts, harness evidence, raw captures) '
                  'recomputed at build; superseded run.json '
                  'byte-identical to the lineage pin',
            'V1': 'corrected manifest validation_summary + '
                  'per-game harness evidence PASS at active '
                  'versions (checked at build)',
            'V2': 'fresh CSV recount equals corrected manifest '
                  'per-game counts (checked at build)',
            'V4_disjoint': 'batch game set intersected with '
                  'the promoted-pool snapshot pinned in this '
                  'payload (owner-side fact; the importer has '
                  'no SELECT on dataset_promotion)',
            'V6': 'register-set gate recomputed at build over '
                  'the pinned register set (see dispute_gate '
                  'block); overlap must be empty',
            'R_GATE': 'recovery gate (rev2): corrected batches '
                  'carrying recovery markers are refused in '
                  'this revision (see build_corrected)',
            'SOURCE_FAILURE_RETURN': 'source-failure '
                  'return path (rev4, Q3): see the '
                  'source_failure_return_gate block',
            'FIRST_LINK': 'first-link determination '
                  '(spec v2): Leg A = staged-line fingerprint '
                  '+ derive (name, team) consistency; Leg B '
                  '(rev5) = the quoted game-13988 defining '
                  'line verified field by field against the '
                  'pinned M4 defining-line extract; see the '
                  'first_link_gate block'},
        'v5_game_crosscheck': game_crosscheck(rows),
        'recovery_gate': {'result': 'not_applicable — no '
                                    'recovered games in this '
                                    'night'},
        'source_failure_return_gate': return_block or {
            'result': 'not_applicable — no game in this '
                      'batch carries a prior SOURCE_FAILURE '
                      '/ RELEASED_UNATTEMPTED record'},
        'first_link_gate': first_link_gate,
        'supersession': {
            'supersedes_manifest_sha256': orig_sha,
            'superseded_set_digest': superseded_digest,
            'changed_row_indexes': changed_idx,
            'changed_artifacts': [c['file'] for c in
                                  sup.get('changed_artifacts', [])],
            'identity_manifest_sha256': artifact_hashes[
                os.path.basename(identity_manifest)],
            'reason': sup.get('reason', '')},
        'identity': {
            'pcode_by_row': {str(k): v for k, v in
                             pcode_by_row.items()},
            'fingerprints': fingerprints,
            'first_link': {k: list(v) for k, v in
                           first_link.items()}},
    }
    return run_id, rows, derived, batch, artifact_hashes


def build_original_rows_only(args, night_dir):
    """The superseded set's rows: the original manifest's active
    set, parsed with the same row builder (no gates — the
    superseded batch's own evidence lives in its own run)."""
    run = json.load(open(os.path.join(night_dir, 'run.json'),
                         encoding='utf-8'))
    games = [(str(g['mykbo_id']), g['game_key'], g['hitters'],
              g['pitchers']) for g in run['games']]
    resolver = lambda gid: resolve_active_original(night_dir, gid)  # noqa: E731
    rows, hashes, harness = rows_from_games(
        [night_dir] + args.extra_artifact_dir, games, resolver)
    return rows, hashes, harness


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--night-dir', required=True)
    ap.add_argument('--corrected', action='store_true')
    ap.add_argument('--source-dir', default=DEFAULT_SOURCE)
    ap.add_argument('--extra-artifact-dir', action='append',
                    default=[])
    ap.add_argument('--promoted-games',
                    help='JSON file {dataset_key: [game_ids]} — '
                         'the promoted-pool snapshot taken at '
                         'batch preparation (owner-side fact, '
                         'pinned into the payload)')
    ap.add_argument('--register-set',
                    help='register set manifest JSON (schema '
                         'kbo_register_set_v1) naming every '
                         'conflict register the gate reads, '
                         'incl. baseline_vs_capture_conflict, '
                         'each with file + sha256 + game-id '
                         'column + version (Q6); absent or '
                         'incomplete halts the build')
    ap.add_argument('--recovery-evidence',
                    help='recovery evidence JSON (schema '
                         'kbo_recovery_evidence_v1) — required '
                         'iff the night carries recovered games '
                         '(R-GATE, R1-R8)')
    ap.add_argument('--partial-manifest',
                    help='source-issued partial batch manifest '
                         'JSON (schema '
                         'kbo_partial_batch_manifest_v1) — the '
                         'partial-game gate\'s own pinned input '
                         '(Q1); required to admit a priority-2 '
                         'validate-partial night, and the only '
                         'route to a manifest-identified '
                         'quarantined-game exclusion (Q2). '
                         'Without it the rev2 refusals stand')
    ap.add_argument('--return-basis',
                    help='source-failure return basis JSON '
                         '(schema '
                         'kbo_source_failure_return_v1) — the '
                         'pinned input declaring, per game, '
                         'the full prior SOURCE_FAILURE / '
                         'RELEASED_UNATTEMPTED history and '
                         'the return basis (Q3, rev4); '
                         'required iff a game of the batch '
                         'carries a prior source-failure '
                         'record in an earlier night')
    ap.add_argument('--dispute-adjudication',
                    help='source-issued dispute adjudication '
                         'JSON (schema '
                         'kbo_dispute_adjudication_v1) — the '
                         'pinned input under which a fully '
                         'RESOLVED dispute re-enters (Q5, '
                         'rev4); required iff a game of the '
                         'batch overlaps the pinned register '
                         'set with every register row resolved')
    ap.add_argument('--source-resolved-register',
                    help='source-resolved exceptions register '
                         'JSON (schema '
                         'kbo_source_resolved_exceptions_v1) '
                         '— the pinned, append-only register '
                         'enumerating the existing records '
                         'labeled source-resolved in a partial '
                         'batch (Q7, rev4)')
    ap.add_argument('--first-link-extract',
                    help='M4 defining-line extract JSON '
                         '(schema '
                         'kbo_m4_defining_line_extract_v1) — '
                         'the owner-side pinned payload input '
                         'carrying the M4 run\'s staged '
                         'game-13988 read-back (rev5, '
                         'first-link Leg B); required iff the '
                         'batch\'s identity manifest asserts a '
                         'SAME_PLAYER first-link')
    ap.add_argument('--roster', required=True,
                    help='roster snapshot CSV (name,team[,pcode]) '
                         '— the batch-preparation identity '
                         'evidence; the pcode column is optional '
                         '(the production snapshot carries it '
                         'from core.external_identity); entries '
                         'are kept distinct by pcode (rev7)')
    ap.add_argument('--spec-file', default=DEFAULT_SPEC)
    ap.add_argument('--out', required=True)
    ap.add_argument('--registration-out')
    ap.add_argument('--registration',
                    help='existing registration record to verify '
                         'against (V0)')
    args = ap.parse_args()
    night_dir = args.night_dir
    # Register-set manifest shape is validated BEFORE any batch
    # work: a set that cannot see the BVC register halts the
    # build outright (Q6).
    reg_man, reg_by_name = load_register_set_manifest(
        args.register_set)
    reg_man['_manifest_sha256'] = sha256_file(args.register_set)
    with open(args.roster, newline='', encoding='utf-8') as f:
        roster_entries = {
            (r['name'], r['team'],
             ((r.get('pcode') or '').strip() or None))
            for r in csv.DictReader(f)}
    roster_sha = sha256_file(args.roster)
    spec_sha = sha256_file(args.spec_file)
    promoted_sets = {}
    if args.promoted_games:
        promoted_sets = {k: set(v) for k, v in json.load(
            open(args.promoted_games, encoding='utf-8')).items()}
    if args.partial_manifest and args.corrected:
        fail('--partial-manifest cannot be combined with '
             '--corrected: the partial gate is built over '
             'original run.json nights only in this revision')
    if args.partial_manifest:
        run_id, rows, derived, batch, artifact_hashes = \
            build_partial(args, night_dir, roster_entries,
                          promoted_sets)
    elif args.corrected:
        run_id, rows, derived, batch, artifact_hashes = \
            build_corrected(args, night_dir, roster_entries,
                            promoted_sets)
    else:
        run_id, rows, derived, batch, artifact_hashes = \
            build_original(args, night_dir, roster_entries,
                           promoted_sets)
    # A partial batch carries its own dataset key (Q12: stable
    # identity from the manifest pin + coverage version, never
    # date/game alone); every other batch kind keeps the
    # step-1 derivation.
    dataset_key = batch.get('dataset_key') \
        or dataset_key_for(run_id)
    batch['chronology'] = queue_chronology(
        args.source_dir, batch['games'], True,
        batch.pop('chronology_basis',
                  'complete-night path (rev2 gates, unchanged)'))
    # Return linkage (rev4, Q3/Q4): the chronology block
    # carries each returning game's original failures and
    # original queue position alongside the return batch —
    # the original position is preserved, never rewritten.
    sf_block = batch.get('source_failure_return_gate') or {}
    if sf_block.get('games'):
        batch['chronology']['return_linkage'] = {
            gid: {'original_failures':
                  ent['original_failures'],
                  'original_queue_position':
                      batch['chronology']['games'].get(gid),
                  'return_night_run_id': run_id,
                  'return_basis': ent['return_basis']}
            for gid, ent in sf_block['games'].items()}
    reg_set, overlaps, overlap = register_set_gate(
        reg_man, reg_by_name, args.source_dir, batch['games'])
    if overlap:
        # Dispute re-entry (rev4, Q5): classify every
        # overlapped game row by row on the registers' own
        # resolution evidence. ANY active row keeps the
        # night-level refusal; a fully resolved overlap
        # re-enters only under the pinned adjudication
        # input.
        rows_by_game = register_rows_by_game(args.source_dir,
                                             reg_man)
        active, resolved = {}, {}
        for gid in overlap:
            grows = rows_by_game.get(gid, [])
            if grows and all(dispute_row_resolved(r)
                             for r in grows):
                resolved[gid] = grows
            else:
                active[gid] = grows
        if active:
            named = '; '.join(
                f'game {gid} (register(s) '
                f'{sorted({r["register"] for r in grows})})'
                for gid, grows in sorted(active.items()))
            refuse(f'CONFLICT_REGISTER_REFUSAL: {named} — '
                   'ACTIVE dispute: at least one register '
                   'row for the game is unresolved, and an '
                   'active dispute keeps the night-level '
                   'refusal (Q5); resolved-dispute re-entry '
                   'does not reach active rows')
        resolutions, adj_sha = verify_dispute_adjudications(
            args, resolved, rows_by_game, rows)
        batch['dispute_gate'] = {
            'register_set': reg_set, 'overlap_games': overlap,
            'overlaps_by_register': overlaps,
            'active_overlap_games': [],
            'resolved_overlap_games': sorted(
                resolved, key=lambda x: int(x)),
            'adjudication_input_sha256': adj_sha,
            'resolutions': resolutions,
            'result': 'pass — every register overlap is a '
                      'RESOLVED dispute re-entered under '
                      'the pinned adjudication input (Q5); '
                      'no active dispute overlaps the batch'}
    else:
        batch['dispute_gate'] = {
            'register_set': reg_set, 'overlap_games': overlap,
            'overlaps_by_register': overlaps,
            'active_overlap_games': [],
            'resolved_overlap_games': [],
            'result': 'pass — zero overlap across the pinned '
                      'register set, recomputed at build'}
    batch.update({
        'dataset_key': dataset_key, 'run_id': run_id,
        'league': 'KBO', 'loader_version': LOADER_VERSION,
        'builder_version': BUILDER_VERSION,
        'mapping_spec': {'name': SPEC_NAME, 'version': SPEC_VERSION,
                         'sha256': spec_sha},
        'promoted_game_sets': {k: sorted(v) for k, v in
                               promoted_sets.items()},
        'roster_sha256': roster_sha,
        'roster': sorted(
            [list(e) for e in roster_entries],
            key=lambda e: (e[0], e[1], e[2] or '')),
        'roster_duplicate_report': roster_duplicate_report(
            roster_entries),
        'restriction': RESTRICTION})
    digest = set_digest([(r['row_index'], r['row_hash_sha256'])
                         for r in rows])
    batch['staged_set_digest'] = digest
    payload = {'batch': batch, 'rows': rows, 'derived': derived}
    registration = {
        'dataset_key': dataset_key,
        'manifest_file': batch['manifest_file'],
        'manifest_sha256': batch['manifest_sha256'],
        'manifest_byte_size': os.path.getsize(os.path.join(
            night_dir, batch['manifest_file'])),
        'artifact_hashes': artifact_hashes,
        'staged_set_digest': digest,
        'games': batch['games'],
        'counts': batch['manifest_counts'],
        'mapping_spec': batch['mapping_spec'],
        'loader_version': LOADER_VERSION,
        'restriction': RESTRICTION}
    if batch.get('supersession'):
        registration['supersedes_manifest_sha256'] = \
            batch['supersession']['supersedes_manifest_sha256']
    if args.registration:
        reg_in = json.load(open(args.registration,
                                encoding='utf-8'))
        for k in ('manifest_sha256', 'staged_set_digest',
                  'dataset_key'):
            if reg_in.get(k) != registration[k]:
                fail(f'V0 registration mismatch on {k}: '
                     f'{reg_in.get(k)} != {registration[k]}')
        if reg_in.get('artifact_hashes') != artifact_hashes:
            fail('V0 registration artifact hash set mismatch')
        print('V0_REGISTRATION_MATCH_OK')
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f'PAYLOAD_WRITTEN {args.out} '
          f'{os.path.getsize(args.out)} bytes')
    print('PAYLOAD_SHA256', sha256_file(args.out))
    print('ROWS_BUILT', len(rows),
          'digest', digest)
    print('IDENTITIES', derived['counts']['identities'])
    print('ROW_GATES V3/V4/V5/V7',
          {k: derived['gates'][k] for k in
           ('V3', 'V4', 'V5_rows', 'V7')})
    if sf_block.get('games'):
        print('SOURCE_FAILURE_RETURN_GATE',
              json.dumps({gid: ent['return_basis']
                          for gid, ent in
                          sf_block['games'].items()},
                         sort_keys=True))
    if batch['dispute_gate'].get('resolved_overlap_games'):
        print('DISPUTE_REENTRY',
              json.dumps(batch['dispute_gate']
                         ['resolved_overlap_games']))
    if batch.get('partial_gate'):
        print('PARTIAL_GATE_TOTALS',
              json.dumps(batch['partial_gate']['batch_totals'],
                         sort_keys=True))
        print('PARTIAL_PROVENANCE',
              json.dumps(derived['counts'].get('provenance'),
                         sort_keys=True))
        print('V5_GAME_LEVEL', derived['gates'].get(
            'V5_game_level'))
    if args.registration_out:
        with open(args.registration_out, 'w',
                  encoding='utf-8') as f:
            json.dump(registration, f, ensure_ascii=False,
                      indent=1)
        print('REGISTRATION_WRITTEN', args.registration_out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
