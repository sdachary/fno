# syntax=docker/dockerfile:1
#
# The daily job, pinned. Not a web server -- this image runs the job and exits.
# The page it writes is static and is served separately (see compose.yaml).
#
# There is no `pip install` line and that is the point, not an omission: this
# project is Python standard library only. An empty requirements.txt would be a
# file whose presence implies dependencies somebody should be maintaining.
#
# 3.12 rather than the host's 3.14 because pyproject asks for >=3.11 and 3.12 is
# the oldest line still getting security updates that the stdlib-only code here
# is known to run on. Nothing in the repo requires newer syntax.

FROM python:3.12-slim

WORKDIR /app

COPY src/ ./src/
COPY scripts/ ./scripts/
COPY config/ ./config/

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1

# The archive (869 chain zips, 1,420 index files) and the paper ledger. This is
# the only state that cannot be rebuilt from a market file, it is gitignored, and
# it is 40 MB of downloads that must not be baked into a layer. Declared so an
# anonymous volume still gets created if the compose file is bypassed; the real
# persistence is the bind mount in compose.yaml.
VOLUME ["/app/data"]

# Publishes today's session report, or exits 2 when there is no complete session
# to report. Both are correct outcomes and neither is an error.
CMD ["python", "scripts/daily_job.py", "--fetch"]
