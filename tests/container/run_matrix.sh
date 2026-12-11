#!/usr/bin/env bash
# Run install.sh inside several distributions and verify the result.
#
# usage: run_matrix.sh [options] [image ...]
#
#   --with-core   also build the native core (needs mcpp; adds minutes per image)
#   --with-db     also install the real libc-database (~900 MB; default off)
#   --keep        keep the containers for inspection
#   --jobs N      run N images concurrently (default 1)
#   --list        print the default image list
#
# Default images: the distributions libc-tool claims to support.
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/../.." && pwd)"

DEFAULT_IMAGES=(
    ubuntu:26.04
    ubuntu:24.04
    debian:latest
    fedora:latest
    archlinux:latest
    kalilinux/kali-rolling
)

WITH_CORE=0
WITH_DB=0
KEEP=0
JOBS=1
IMAGES=()

usage() {
    sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        --with-core) WITH_CORE=1 ;;
        --with-db) WITH_DB=1 ;;
        --keep) KEEP=1 ;;
        --jobs) JOBS="$2"; shift ;;
        --list) printf '%s\n' "${DEFAULT_IMAGES[@]}"; exit 0 ;;
        -h|--help) usage; exit 0 ;;
        -*) printf 'unknown option: %s\n' "$1" >&2; exit 2 ;;
        *) IMAGES+=("$1") ;;
    esac
    shift
done

[ ${#IMAGES[@]} -gt 0 ] || IMAGES=("${DEFAULT_IMAGES[@]}")

command -v docker >/dev/null 2>&1 || { echo "docker not found" >&2; exit 1; }

workdir="$(mktemp -d "${TMPDIR:-/tmp}/libctool-matrix.XXXXXX")"
PIP_CACHE_VOLUME="libctool-matrix-pip-cache"
export PIP_CACHE_VOLUME
cleanup() {
    if [ "$KEEP" = "1" ]; then
        printf 'kept: %s\n' "$workdir"
        return
    fi
    rm -rf "$workdir"
}
trap cleanup EXIT

# Export the working tree once: containers mount it read-only, so pip must not
# write build/ or *.egg-info into the repository.  The native build output is
# excluded because --with-core is supposed to prove mcpp builds from scratch.
tarball="$workdir/src.tar"
printf 'packing source...\n'
tar -C "$repo_root" -cf "$tarball" \
    --exclude=./.git \
    --exclude=./cpp/target \
    --exclude=./cpp/.mcpp \
    --exclude=./build \
    --exclude=./dist \
    --exclude='*.egg-info' \
    --exclude=__pycache__ \
    --exclude=./tests/.tmp \
    .
printf 'source tarball: %s (%s)\n' "$tarball" "$(du -h "$tarball" | cut -f1)"

tag_for() {
    # "library/ubuntu:26.04" -> "ubuntu-26.04"
    printf '%s' "$1" | sed 's@.*/@@; s/[:.]/-/g'
}

run_one() {
    local image="$1"
    local tag container log status
    tag="$(tag_for "$image")"
    container="libctool-matrix-$tag"
    log="$workdir/$tag.log"

    printf '\n\033[1;34m=== %s\033[0m\n' "$image"
    docker rm -f "$container" >/dev/null 2>&1 || true

    local core_args=()
    [ "$WITH_CORE" = "1" ] || core_args=(--without-core)
    local db_args=()
    [ "$WITH_DB" = "1" ] || db_args=(--without-db)

    # Unbuffered: a piped `tail` swallowed the output of a slow failure and
    # left an empty log, which is exactly when the log matters.
    # A shared pip cache turns the second..sixth image into cache hits: the
    # same wheels are downloaded once per matrix run instead of 6 times on a
    # slow link.
    if docker run --name "$container" \
        -v "$tarball:/src.tar:ro" \
        -v "$PIP_CACHE_VOLUME:/root/.cache/pip" \
        -e EXPECT_CORE="$WITH_CORE" \
        -e EXPECT_DB="$WITH_DB" \
        "$image" \
        bash -c "
            set -e
            mkdir -p /work
            tar -xf /src.tar -C /work
            cd /work
            bash install.sh ${core_args[*]:-} ${db_args[*]:-}
            bash tests/container/container_check.sh
        " </dev/null >"$log" 2>&1
    then
        status=ok
    else
        status=FAIL
    fi

    if [ "$status" = ok ]; then
        printf '\033[1;32m[+] %s passed\033[0m\n' "$image"
        grep -E '^ok: |container checks passed' "$log" | sed 's/^/    /' || true
    else
        printf '\033[1;31m[-] %s FAILED\033[0m (log: %s)\n' "$image" "$log"
        tail -n 30 "$log" | sed 's/^/    /'
    fi

    if [ "$KEEP" != "1" ]; then
        docker rm -f "$container" >/dev/null 2>&1 || true
    fi
    printf '%s\n' "$status" > "$workdir/$tag.status"
}

export -f run_one tag_for
export workdir WITH_CORE WITH_DB KEEP tarball

printf 'images: %s\n' "${IMAGES[*]}"
printf 'native core: %s\n' "$([ "$WITH_CORE" = 1 ] && echo yes || echo no)"
printf 'libc database: %s\n' "$([ "$WITH_DB" = 1 ] && echo yes || echo no)"

if [ "$JOBS" -gt 1 ]; then
    printf '%s\n' "${IMAGES[@]}" | xargs -P "$JOBS" -I{} bash -c 'run_one "$@"' _ {}
else
    for image in "${IMAGES[@]}"; do
        run_one "$image"
    done
fi

printf '\n\033[1;34m=== summary\033[0m\n'
failed=0
for image in "${IMAGES[@]}"; do
    tag="$(tag_for "$image")"
    status="$(cat "$workdir/$tag.status" 2>/dev/null || echo unknown)"
    printf '%-28s %s\n' "$image" "$status"
    [ "$status" = ok ] || failed=1
done

if [ "$failed" = 0 ]; then
    printf '\n\033[1;32mall images passed\033[0m\n'
else
    printf '\n\033[1;31msome images failed\033[0m\n'
fi
exit "$failed"
