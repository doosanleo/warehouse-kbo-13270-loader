# warehouse-kbo-pilot-load — one-shot load service for the
# Nov 16 pilot (ChatGPT ruling 2026-12-13, staging only).
# ---------------------------------------------------------------------------
# The rev8 cadence lane image (same supply chain as the K2
# loader image and the rev8 drill: the exact PostgreSQL 18.6
# base by digest, one dated Debian snapshot, exact package
# pins), carrying the pinned rev8 lane files plus the pilot
# payload. payload.json is NOT in this package folder: it is
# built at execution time against the fresh production
# snapshots (EXECUTION_RUNBOOK step 2) and placed beside this
# Dockerfile at assembly (step 4); the COPY below fails the
# image build until it is present, by design.
# The image's default command is inert (`sleep infinity`);
# the loader runs only when the gated start-command change
# invokes one mode (selftest, then load, then verify), one
# mode per deploy, the service parked between modes and
# deleted after verification.
# ---------------------------------------------------------------------------

FROM postgres:18.6@sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42

ARG DEBIAN_SNAPSHOT=20251105T000000Z
ARG PYTHON3_VERSION=3.13.5-1
ARG CA_CERTIFICATES_VERSION=20250419

RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources \
    && printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/%s trixie main\n' "$DEBIAN_SNAPSHOT" \
       > /etc/apt/sources.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends python3=$PYTHON3_VERSION ca-certificates=$CA_CERTIFICATES_VERSION \
    && rm -rf /var/lib/apt/lists/* \
    && psql --version \
    && python3 --version

WORKDIR /app
COPY derive.py build_payload.py loader.py run.sh payload.json /app/
RUN chmod +x /app/run.sh

# Inert by default - a bare deploy of this image connects to
# nothing, calls nothing, and writes nothing.
CMD ["sleep", "infinity"]
