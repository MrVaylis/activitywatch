#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"

die() {
    printf 'build-trust-test: %s\n' "$*" >&2
    exit 2
}

usage() {
    cat <<'EOF'
Использование:
  scripts/migration/build-trust-test.sh status
  scripts/migration/build-trust-test.sh prune
  scripts/migration/build-trust-test.sh <workspace> -- <command> [args...]

Рабочие пространства:
  root, aw-server-rust, awatcher, aw-notify, aw-tauri

Параметры окружения:
  AW_TBUILD_IMAGE       образ или каталог Dockerfile, по умолчанию scripts/migration/rust-builder
  AW_TBUILD_ROOT        отдельный корень tbuild, по умолчанию /var/lib/tbuild/activitywatch
  AW_BUILD_STATE_ROOT   локальное состояние snapshot/lock, по умолчанию ~/.cache/activitywatch
  AW_TBUILD_CPU         лимит CPU, по умолчанию 2
  AW_TBUILD_RAM         лимит памяти, по умолчанию 8g
  AW_RUST_TOOLCHAIN     Rust toolchain, по умолчанию 1.99.0
  AW_TBUILD_TARGET      явный Rust target для cross-build
  AW_BUILD_ALLOW_DIRTY  разрешить временный снимок изменённого checkout, по умолчанию 0
EOF
}

show_status() {
    local tbuild_root cache_root image cache_namespace
    tbuild_root="${AW_TBUILD_ROOT:-/var/lib/tbuild/activitywatch}"
    image="${AW_TBUILD_IMAGE:-$SCRIPT_DIR/rust-builder}"
    cache_namespace=exec
    if [[ -d "$image" ]]; then
        cache_namespace="exec-$(basename "$image")"
    fi
    cache_root="$tbuild_root/cache/$cache_namespace/activitywatch"

    printf 'ActivityWatch Cargo cache\n'
    printf 'TBUILD_ROOT: %s\n' "$tbuild_root"
    printf 'Путь хоста: %s\n' "$cache_root"

    if sudo -n test -d "$cache_root" 2>/dev/null; then
        sudo -n du -sh "$cache_root/cargo-home" "$cache_root/targets" 2>/dev/null || true
    elif [[ -d "$cache_root" ]]; then
        du -sh "$cache_root/cargo-home" "$cache_root/targets" 2>/dev/null || true
    else
        printf 'Кэш ещё не создан.\n'
    fi
    if sudo -n test -d "$tbuild_root/runs" 2>/dev/null; then
        printf 'TBUILD run storage\n'
        sudo -n du -sh "$tbuild_root/runs" 2>/dev/null || true
    fi
    if sudo -n test -d "$tbuild_root/workspaces" 2>/dev/null; then
        printf 'Persistent source workspace\n'
        sudo -n du -sh "$tbuild_root/workspaces" 2>/dev/null || true
    fi
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    usage
    exit 0
fi

if [[ "${1:-}" == "status" ]]; then
    show_status
    exit 0
fi

if [[ "${1:-}" == "prune" ]]; then
    tbuild_root="${AW_TBUILD_ROOT:-/var/lib/tbuild/activitywatch}"
    export TBUILD_ROOT="$tbuild_root"
    command -v sudo >/dev/null 2>&1 || die "не найдена команда 'sudo'"
    sudo -n -E tbuild prune
    exit $?
fi

workspace="${1:-}"
[[ -n "$workspace" ]] || { usage >&2; exit 2; }
shift
[[ "${1:-}" == "--" ]] || { usage >&2; exit 2; }
shift
[[ "$#" -gt 0 ]] || { usage >&2; exit 2; }

case "$workspace" in
    root|aw-server-rust|awatcher|aw-notify|aw-tauri) ;;
    *) die "неизвестное рабочее пространство '$workspace'" ;;
esac

for tool in git tar sha256sum flock tbuild sudo; do
    command -v "$tool" >/dev/null 2>&1 || die "не найдена команда '$tool'"
done

git -C "$REPO_ROOT" rev-parse --show-toplevel >/dev/null 2>&1 || die "checkout не находится внутри Git-репозитория"

state_root="${AW_BUILD_STATE_ROOT:-$HOME/.cache/activitywatch}"
mkdir -p "$state_root/locks"
lock_file="$state_root/locks/build.lock"
exec {build_lock_fd}>"$lock_file"
flock -n -E 99 "$build_lock_fd" || die "другая сборка ActivityWatch уже использует общий Cargo cache"

root_commit="$(git -C "$REPO_ROOT" rev-parse HEAD)"
root_status="$(git -C "$REPO_ROOT" status --porcelain --untracked-files=all)"
if [[ -n "$root_status" && "${AW_BUILD_ALLOW_DIRTY:-0}" != "1" ]]; then
    printf 'Checkout содержит незакоммиченные изменения.\n%s\n' "$root_status" >&2
    die "для обычной сборки нужен чистый отдельный checkout"
fi

submodule_status="$(git -C "$REPO_ROOT" submodule status --recursive)"
if grep -Eq '^[+-U]' <<<"$submodule_status"; then
    printf '%s\n' "$submodule_status" >&2
    die "сабмодули не инициализированы или не совпадают с зафиксированными ревизиями"
fi

if ! git -C "$REPO_ROOT" submodule foreach --quiet --recursive \
    'test -z "$(git status --porcelain --untracked-files=all)"'; then
    die "в одном из сабмодулей есть незакоммиченные изменения"
fi

snapshot_root="$state_root/source-snapshot"
snapshot_stage="$(mktemp -d "$state_root/source-snapshot.XXXXXX")"
trap '[[ -z "${snapshot_stage:-}" ]] || rm -rf -- "$snapshot_stage"' EXIT

if [[ -z "$root_status" ]]; then
    git -C "$REPO_ROOT" archive --format=tar HEAD | tar -xf - -C "$snapshot_stage"
    AW_BUILD_SNAPSHOT="$snapshot_stage" git -C "$REPO_ROOT" submodule foreach --quiet --recursive \
        'mkdir -p "$AW_BUILD_SNAPSHOT/$displaypath" && git archive --format=tar HEAD | tar -xf - -C "$AW_BUILD_SNAPSHOT/$displaypath"'
else
    tar --exclude-vcs \
        --exclude='target' --exclude='*/target' \
        --exclude='node_modules' --exclude='*/node_modules' \
        --exclude='dist' --exclude='*/dist' \
        --exclude='build' --exclude='*/build' \
        --exclude='.venv' --exclude='*/.venv' \
        --exclude='__pycache__' --exclude='*/__pycache__' \
        --exclude='.pytest_cache' --exclude='*/.pytest_cache' \
        --exclude='.mypy_cache' --exclude='*/.mypy_cache' \
        --exclude='.ruff_cache' --exclude='*/.ruff_cache' \
        --exclude='.next' --exclude='*/.next' \
        --exclude='.turbo' --exclude='*/.turbo' \
        --exclude='coverage' --exclude='*/coverage' \
        -cf - -C "$REPO_ROOT" . | tar -xf - -C "$snapshot_stage"
fi

snapshot_options=()
if [[ "${AW_TBUILD_IMAGE:-}" == "$REPO_ROOT/scripts/migration/rust-builder/native-windows" ]]; then
    # Время создания каталога, uid/gid и порядок обхода не входят в идентичность исходников.
    snapshot_options=(--sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner)
    submodule_status="$(git -C "$REPO_ROOT" submodule foreach --quiet --recursive \
        'printf " %s %s\n" "$sha1" "$displaypath"')"
fi
snapshot_sha256="$(LC_ALL=C tar "${snapshot_options[@]}" -cf - -C "$snapshot_stage" . | sha256sum | awk '{print $1}')"
root_status_sha256="none"
if [[ -n "$root_status" ]]; then
    root_status_sha256="$(printf '%s\n' "$root_status" | sha256sum | awk '{print $1}')"
fi

{
    printf 'root_commit=%s\n' "$root_commit"
    printf 'root_dirty=%s\n' "$([[ -n "$root_status" ]] && printf true || printf false)"
    printf 'root_status_sha256=%s\n' "$root_status_sha256"
    printf 'source_snapshot_sha256=%s\n' "$snapshot_sha256"
    printf 'submodules:\n%s\n' "${submodule_status:-none}"
} > "$snapshot_stage/.aw-build-source-manifest"

rm -rf -- "$snapshot_root"
mv -- "$snapshot_stage" "$snapshot_root"
snapshot_stage=""
snapshot="$snapshot_root"

tbuild_root="${AW_TBUILD_ROOT:-/var/lib/tbuild/activitywatch}"
export TBUILD_ROOT="$tbuild_root"

toolchain="${AW_RUST_TOOLCHAIN:-1.99.0}"
target_args=()
if [[ -n "${AW_TBUILD_TARGET:-}" ]]; then
    [[ "$AW_TBUILD_TARGET" =~ ^[A-Za-z0-9._-]+$ ]] || die "недопустимый target triple"
    target_args=(--env "CARGO_BUILD_TARGET=$AW_TBUILD_TARGET")
fi
image="${AW_TBUILD_IMAGE:-$SCRIPT_DIR/rust-builder}"
if [[ "$image" == "$REPO_ROOT/scripts/migration/rust-builder/native-windows" ]]; then
    image="$snapshot/scripts/migration/rust-builder/native-windows"
    [[ -f "$image/Dockerfile" && ! -L "$image/Dockerfile" ]] || die "native Dockerfile отсутствует в source snapshot"
fi
cpu="${AW_TBUILD_CPU:-2}"
ram="${AW_TBUILD_RAM:-8g}"
jobs="${AW_TBUILD_JOBS:-1}"
debug_info="${AW_CARGO_DEBUG_INFO:-0}"

printf 'Сборка ActivityWatch через tbuild\n'
printf 'Репозиторий: %s\n' "$REPO_ROOT"
printf 'Ревизия: %s\n' "$root_commit"
printf 'Снимок источников SHA-256: %s\n' "$snapshot_sha256"
printf 'Рабочее пространство: %s\n' "$workspace"
printf 'Образ: %s\n' "$image"
printf 'Ресурсы: CPU=%s RAM=%s jobs=%s\n' "$cpu" "$ram" "$jobs"

set +e
sudo -n -E tbuild exec "$image" \
    --src "$snapshot" \
    --ninja-dir .aw-build-output \
    --cpu "$cpu" \
    --ram "$ram" \
    --jobs "$jobs" \
    --env AW_BUILD_CACHE_ROOT=/cache/activitywatch \
    --env CARGO_HOME=/cache/activitywatch/cargo-home \
    --env "AW_RUST_TOOLCHAIN=$toolchain" \
    --env "AW_CARGO_DEBUG_INFO=$debug_info" \
    --env "AW_CARGO_BUILD_JOBS=$jobs" \
    --env "AW_BUILD_SOURCE_REVISION=$root_commit" \
    --env "AW_BUILD_SOURCE_HASH=$snapshot_sha256" \
    "${target_args[@]}" \
    -- bash scripts/migration/cargo-cache.sh "$workspace" -- "$@"
status=$?
set -e

rm -rf -- "$snapshot"

if [[ "${AW_SKIP_PRUNE:-0}" != 1 ]] && ! sudo -n -E tbuild prune; then
    printf 'build-trust-test: не удалось очистить устаревшие source snapshots\n' >&2
fi

exit "$status"
