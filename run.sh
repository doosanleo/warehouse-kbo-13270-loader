#!/bin/sh
# KBO cadence lane runner, rev8 ambiguity-stop revision
# (local drill form): the loader resolves roster players by
# official registry pcode through the snapshot ENTRIES kept
# distinct by pcode (ChatGPT ruling 2026-12-13, Section 4);
# the global duplicate-name stop is gone — duplicate names
# are reported, never by themselves blocking. Rev8 adds the
# ruling's ambiguity stop: a resolution-conflict ambiguous
# identity (multiple plausible players, or pcode registry
# evidence multiply linked / disagreeing /
# claimed-but-absent) refuses the batch at builder
# preflight and stops the loader before any database
# contact, and blocks the reconciliation verdict if one is
# ever written. Pins are the rev8 pins in PINS_REV8.md; the
# step-1 pins live in ../PINS.md, the rev2 pins in
# ../rev2-defensive-gates/PINS_REV2.md, the rev3 pins in
# ../rev3-partial-quarantine/PINS_REV3.md, the rev4 pins in
# ../rev4-source-failure-disputes/PINS_REV4.md, the rev5
# pins in ../rev5-reporting-firstlink/PINS_REV5.md, the
# rev6 pins in ../rev6-gate-amendment/PINS_REV6.md and the
# rev7 pins in ../rev7-pcode-resolution/PINS_REV7.md, all
# untouched.
# Usage: run.sh payloadcheck|selftest|load|verify
# Verifies the derive/builder/loader pins before executing; a
# mismatch prints HASH_MISMATCH_STOP and exits without any
# database contact. The payload is per-batch: its integrity is
# enforced by the loader's payload pins + the L0 registration
# cross-check, not by a pin here. (The production one-shot form
# parks on mismatch like the M4 runner; this local form exits.)
set -u
DIR=$(dirname "$0")
DERIVE_SHA="a7f6ad4f240e3eaa18647d7c845edc552b3c72954990aed5cc5987b6ec69d6fc"
BUILDER_SHA="9dc276819fd8708acc6afac64c9cb5869cf6a96c8eff875bf07eb9fcf0b6c9ee"
LOADER_SHA="49b8fb1d062db259bf212df9020772e5bf6af88139821bfea83cebc35a98a099"
a_derive=$(sha256sum "$DIR/derive.py" | cut -d' ' -f1)
a_builder=$(sha256sum "$DIR/build_payload.py" | cut -d' ' -f1)
a_loader=$(sha256sum "$DIR/loader.py" | cut -d' ' -f1)
echo "DERIVE_SHA256 $a_derive"
echo "BUILDER_SHA256 $a_builder"
echo "LOADER_SHA256 $a_loader"
if [ "$a_derive" != "$DERIVE_SHA" ] || [ "$a_builder" != "$BUILDER_SHA" ] \
   || [ "$a_loader" != "$LOADER_SHA" ]; then
  echo "HASH_MISMATCH_STOP"
  exit 1
fi
echo "HASH_OK"
case "${1:-}" in
  payloadcheck)
    python3 "$DIR/loader.py" payloadcheck
    echo "RUN_PAYLOADCHECK_EXIT=$?"
    ;;
  selftest)
    python3 "$DIR/loader.py" selftest
    echo "RUN_SELFTEST_EXIT=$?"
    ;;
  load)
    python3 "$DIR/loader.py" load
    echo "RUN_LOAD_EXIT=$?"
    ;;
  verify)
    python3 "$DIR/loader.py" verify
    echo "RUN_VERIFY_EXIT=$?"
    ;;
  *)
    echo "BAD_MODE"
    exit 1
    ;;
esac
