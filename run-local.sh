#!/usr/bin/env bash
# Run the daily job and serve the result locally.
#
# Split into two commands on purpose. The job is a one-shot the scheduler drives,
# where a non-zero exit is visible in a mail spool; the server is long-running
# and should be restarted if it dies. Coupling them means a transient network
# failure takes the page down as well as skipping a day.
#
#   ./run-local.sh daily    fetch, decide, render   (cron drives this)
#   ./run-local.sh page     serve public/ on 127.0.0.1:8080
#   ./run-local.sh stop     stop the server

set -euo pipefail
cd "$(dirname "$0")"

# podman if present, docker otherwise. Not a config knob: the repo has to run on
# whatever the host has, and both take the same Containerfile and the same flags.
if command -v podman >/dev/null; then
  RT=(podman)
elif command -v docker >/dev/null; then
  RT=(docker)
else
  echo "neither podman nor docker found" >&2
  exit 1
fi

# `:z` is required, not decoration. This host runs SELinux Enforcing, and an
# unlabelled bind mount denies the container write access with a bare "Permission
# denied" on manifest.jsonl -- which reads as a permissions bug in the fetcher
# and is not. The first version of this script omitted it and the job silently
# published nothing while exiting 2, which is indistinguishable from a holiday.
MOUNTS=(-v "$PWD/data:/app/data:z" -v "$PWD/public:/app/public:z")

mkdir -p data public

case "${1:-}" in
  daily)
    # 0 = published, 2 = no complete session in the archive (holiday, or the
    # file has not landed yet). Both are correct. Only >=3 is a real failure,
    # and a job that goes red on every market holiday trains you to ignore it,
    # which is the same mistake the Actions workflow was fixed for.
    rc=0
    "${RT[@]}" run --rm "${MOUNTS[@]}" fno:local || rc=$?
    case "$rc" in
      0) echo "published" ;;
      2) echo "nothing to publish; no complete session in the archive" ;;
      *) echo "daily job failed (exit $rc)" >&2; exit "$rc" ;;
    esac
    ;;
  page)
    # stdlib http.server. One self-contained HTML file does not justify nginx,
    # and an added web server is an added set of CVEs to keep current.
    #
    # Loopback is explicit. Omitting the host part publishes on all interfaces,
    # which is the opposite of the intent: the page carries no authentication of
    # its own and is a live position report.
    "${RT[@]}" run -d --name fno-page \
      -p 127.0.0.1:8080:8080 \
      -v "$PWD/public:/app/public:z" \
      fno:local \
      python -m http.server 8080 --bind 0.0.0.0 --directory /app/public \
      >/dev/null
    echo "http://127.0.0.1:8080  (container fno-page)"
    ;;
  stop)
    "${RT[@]}" rm -f fno-page >/dev/null 2>&1 || true
    echo "stopped"
    ;;
  build)
    "${RT[@]}" build -t fno:local -f Containerfile .
    ;;
  *)
    echo "usage: $0 {build|daily|page|stop}" >&2
    exit 64
    ;;
esac
