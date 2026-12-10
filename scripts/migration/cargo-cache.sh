#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"

die() {
    printf 'cargo-cache: %s\n' "$*" >&2
    exit 2
}

usage() {
    printf 'Использование: scripts/migration/cargo-cache.sh <workspace> -- <command> [args...]\n' >&2
    exit 2
}

workspace="${1:-}"
[[ -n "$workspace" ]] || usage
shift
[[ "${1:-}" == "--" ]] || usage
shift
[[ "$#" -gt 0 ]] || usage

case "$workspace" in
    root)
        workspace_dir="$REPO_ROOT"
        workspace_key=root
        ;;
    aw-server-rust)
        workspace_dir="$REPO_ROOT/aw-server-rust"
        workspace_key=aw-server-rust
        ;;
    awatcher)
        workspace_dir="$REPO_ROOT/awatcher"
        workspace_key=awatcher
        ;;
    aw-notify)
        workspace_dir="$REPO_ROOT/aw-notify"
        workspace_key=aw-notify
        ;;
    aw-tauri)
        workspace_dir="$REPO_ROOT/aw-tauri/src-tauri"
        workspace_key=aw-tauri-src-tauri
        ;;
    *)
        die "неизвестное рабочее пространство '$workspace'"
        ;;
esac

[[ -f "$workspace_dir/Cargo.toml" ]] || die "не найден Cargo.toml для '$workspace'"
[[ -f "$REPO_ROOT/.aw-build-source-manifest" ]] || die "в снимке отсутствует .aw-build-source-manifest"

toolchain="${AW_RUST_TOOLCHAIN:-1.99.0}"
export RUSTUP_TOOLCHAIN="$toolchain"

rustc_version="$(rustc -V | awk '{print $2}')"
cargo_version="$(cargo -V | awk '{print $2}')"
[[ "$rustc_version" == "$toolchain" ]] || die "ожидался rustc $toolchain, найден $rustc_version"
[[ "$cargo_version" == "$toolchain" ]] || die "ожидался cargo $toolchain, найден $cargo_version"

rustc_info="$(rustc -vV)"
host_target="$(sed -n 's/^host: //p' <<<"$rustc_info")"
target_triple="${CARGO_BUILD_TARGET:-$host_target}"
[[ -n "$target_triple" ]] || die "не удалось определить target triple"
[[ "$target_triple" =~ ^[A-Za-z0-9._-]+$ ]] || die "неподдерживаемый target triple '$target_triple'"

cache_root="${AW_BUILD_CACHE_ROOT:-/cache/activitywatch}"
[[ "$cache_root" == /* ]] || die "AW_BUILD_CACHE_ROOT должен быть абсолютным путём"

target_dir_for() {
    printf '%s/targets/rust-%s/%s' "$cache_root" "$toolchain" "$target_triple"
}

export AW_BUILD_CACHE_ROOT="$cache_root"
export CARGO_HOME="${CARGO_HOME:-$cache_root/cargo-home}"
export CARGO_TARGET_DIR="$(target_dir_for)"
export AW_CARGO_ROOT_TARGET_DIR="$CARGO_TARGET_DIR"
export AW_CARGO_SERVER_RUST_TARGET_DIR="$CARGO_TARGET_DIR"
export AW_CARGO_AWATCHER_TARGET_DIR="$CARGO_TARGET_DIR"
export AW_CARGO_NOTIFY_TARGET_DIR="$CARGO_TARGET_DIR"
export AW_CARGO_TAURI_TARGET_DIR="$CARGO_TARGET_DIR"

export CARGO_BUILD_JOBS="${AW_CARGO_BUILD_JOBS:-1}"
export CARGO_INCREMENTAL="${AW_CARGO_INCREMENTAL:-0}"
export RUST_TEST_THREADS="${AW_RUST_TEST_THREADS:-1}"

debug_info="${AW_CARGO_DEBUG_INFO:-0}"
build_debug_info="${AW_CARGO_BUILD_OVERRIDE_DEBUG:-0}"
export CARGO_PROFILE_DEV_DEBUG="$debug_info"
export CARGO_PROFILE_TEST_DEBUG="$debug_info"
export CARGO_PROFILE_DEV_BUILD_OVERRIDE_DEBUG="$build_debug_info"
export CARGO_PROFILE_TEST_BUILD_OVERRIDE_DEBUG="$build_debug_info"
export CARGO_PROFILE_RELEASE_DEBUG=0
export CARGO_PROFILE_RELEASE_BUILD_OVERRIDE_DEBUG=0
export CARGO_PROFILE_RELEASE_INCREMENTAL=false

mkdir -p "$CARGO_HOME" "$CARGO_TARGET_DIR" "$cache_root/manifests"

command_name="${1##*/}"
profile_retention_days="${AW_CARGO_PROFILE_RETENTION_DAYS:-30}"
[[ "$profile_retention_days" =~ ^[0-9]+$ ]] && ((profile_retention_days <= 3650)) || die "AW_CARGO_PROFILE_RETENTION_DAYS должен быть целым числом от 0 до 3650"

build_profile=""
if [[ "$command_name" == cargo ]]; then
    cargo_args=("$@")
    if [[ "${cargo_args[0]:-}" == +* ]]; then
        cargo_args=("${cargo_args[@]:1}")
    fi

    cargo_subcommand="${cargo_args[0]:-}"
    case "$cargo_subcommand" in
        build|check|clippy|test|run|bench|doc|rustc|install)
            build_profile=dev
            for ((index = 1; index < ${#cargo_args[@]}; index++)); do
                case "${cargo_args[$index]}" in
                    --release) build_profile=release ;;
                    --profile)
                        ((index + 1 < ${#cargo_args[@]})) || die "после --profile требуется имя профиля"
                        build_profile="${cargo_args[$((index + 1))]}"
                        ((index += 1))
                        ;;
                    --profile=*) build_profile="${cargo_args[$index]#--profile=}" ;;
                esac
            done
            [[ "$build_profile" =~ ^[A-Za-z0-9._-]+$ ]] || die "некорректное имя Cargo profile"
            ;;
    esac
fi

profile_usage_root="$cache_root/profile-usage"
if [[ -n "$build_profile" ]]; then
    mkdir -p "$profile_usage_root"
    now_epoch="$(date +%s)"
    retention_seconds=$((profile_retention_days * 86400))
    for marker in "$profile_usage_root"/*; do
        [[ -f "$marker" ]] || continue
        stale_profile="${marker##*/}"
        [[ "$stale_profile" =~ ^[A-Za-z0-9._-]+$ ]] || continue
        [[ "$stale_profile" != "$build_profile" ]] || continue
        marker_epoch="$(stat -c %Y "$marker")"
        if ((now_epoch - marker_epoch > retention_seconds)); then
            printf 'Удаление неиспользуемого Cargo profile %s (не использовался %s дней)\n' "$stale_profile" "$profile_retention_days"
            cargo clean --profile "$stale_profile" --manifest-path "$workspace_dir/Cargo.toml"
            rm -f -- "$marker"
        fi
    done
fi
manifest_file="$cache_root/manifests/$workspace_key.txt"
manifest_temp="$manifest_file.tmp.$$"
{
    printf 'workspace=%s\n' "$workspace"
    printf 'root_commit=%s\n' "${AW_BUILD_SOURCE_REVISION:-unknown}"
    printf 'source_snapshot_sha256=%s\n' "${AW_BUILD_SOURCE_HASH:-unknown}"
    printf 'rustc_version=%s\n' "$rustc_version"
    printf 'cargo_version=%s\n' "$cargo_version"
    printf 'target_triple=%s\n' "$target_triple"
    printf 'cargo_home=%s\n' "$CARGO_HOME"
    printf 'cargo_target_dir=%s\n' "$CARGO_TARGET_DIR"
    printf 'cargo_build_jobs=%s\n' "$CARGO_BUILD_JOBS"
    printf 'cargo_incremental=%s\n' "$CARGO_INCREMENTAL"
    printf 'dev_test_debug_info=%s\n' "$debug_info"
    printf 'build_override_debug_info=%s\n' "$build_debug_info"
    printf 'command=%s\n' "$command_name"
    printf 'updated_at=%s\n' "$(date -u +%FT%TZ)"
    printf '\nsource_manifest\n'
    cat "$REPO_ROOT/.aw-build-source-manifest"
} > "$manifest_temp"
mv -f "$manifest_temp" "$manifest_file"

printf 'ActivityWatch Cargo cache\n'
printf 'Рабочее пространство: %s\n' "$workspace"
printf 'Исходная ревизия: %s\n' "${AW_BUILD_SOURCE_REVISION:-unknown}"
printf 'rustc: %s\n' "$(rustc -V)"
printf 'cargo: %s\n' "$(cargo -V)"
printf 'CARGO_HOME: %s\n' "$CARGO_HOME"
printf 'CARGO_TARGET_DIR: %s\n' "$CARGO_TARGET_DIR"
printf 'AW_CARGO_SERVER_RUST_TARGET_DIR: %s\n' "$AW_CARGO_SERVER_RUST_TARGET_DIR"
printf 'CARGO_BUILD_JOBS=%s CARGO_INCREMENTAL=%s RUST_TEST_THREADS=%s\n' \
    "$CARGO_BUILD_JOBS" "$CARGO_INCREMENTAL" "$RUST_TEST_THREADS"
printf 'DEBUG_INFO dev/test=%s build-override=%s\n' "$debug_info" "$build_debug_info"
cat "$REPO_ROOT/.aw-build-source-manifest"

cd "$workspace_dir"
set +e
"$@"
command_status=$?
set -e

if [[ -n "$build_profile" ]]; then
    touch "$profile_usage_root/$build_profile"
fi

exit "$command_status"
