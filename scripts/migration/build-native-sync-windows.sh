#!/usr/bin/env bash
set -euo pipefail

# Только отдельный кандидат optional Sync/Notify/Tauri из чистого snapshot на trust-test.
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
version="${1:?required product version}"
target=x86_64-pc-windows-gnu
case "$#:${2:-}" in
    1:) variant=sync; binary=aw-sync-native; lock=Cargo.lock
        metadata=(--features aw-engine/embedded-webui,aw-sync-native/local-sync)
        build=(-p aw-sync-native --features local-sync,aw-client-rust/agent) ;;
    2:notify) variant=notify; binary=aw-notify; lock=aw-notify/Cargo.lock
        metadata=(--manifest-path aw-notify/Cargo.toml --no-default-features --features native-only)
        build=("${metadata[@]}") ;;
    2:tauri) variant=tauri; binary=aw-tauri; lock=aw-tauri/src-tauri/Cargo.lock
        metadata=(--manifest-path aw-tauri/src-tauri/Cargo.toml --no-default-features --features native-only)
        build=("${metadata[@]}") ;;
    *) echo 'Expected VERSION [notify|tauri]' >&2; exit 2 ;;
esac
[[ -f "$root/.aw-build-source-manifest" && -n "${AW_BUILD_SOURCE_REVISION:-}" && -n "${AW_BUILD_SOURCE_HASH:-}" && -n "${CARGO_TARGET_DIR:-}" && "${CARGO_BUILD_TARGET:-}" == "$target" ]] || {
    echo 'Optional native tool requires the trust-test Windows source snapshot' >&2; exit 2;
}
[[ ${#version} -le 96 && "$version" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*)?(\+[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*)?$ ]] || { echo 'Invalid version' >&2; exit 2; }
[[ "${AW_RESEARCH_EDITION:-false}" == false && "$version" != *-research && "$version" != *-research+* ]] || { echo 'Research Edition is not supported by this target' >&2; exit 2; }
rust_version="$(rustc --version)"
[[ "$rust_version" == "rustc 1.99.0 "* && "$(cargo --version)" == "cargo 1.99.0 "* ]] || { echo 'Unexpected Rust toolchain' >&2; exit 2; }
rustup target list --installed | grep -Fxq "$target" || { echo 'Windows x64 Rust target is missing' >&2; exit 2; }
command -v x86_64-w64-mingw32-gcc >/dev/null
command -v python3 >/dev/null
cd "$root"
export AW_VERSION="${version#v}" CARGO_BUILD_TARGET="$target" CARGO_INCREMENTAL=0
export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=x86_64-w64-mingw32-gcc
if [[ "$variant" == tauri ]]; then
    # Cargo запускается без Tauri CLI, поэтому передаём точную версию оболочки.
    export TAURI_CONFIG="{\"version\":\"$AW_VERSION\"}"
fi

source_preflight() {
    python3 -X utf8 -B scripts/migration/native-windows-evidence.py --root "$root" \
        --revision "$AW_BUILD_SOURCE_REVISION" --snapshot "$AW_BUILD_SOURCE_HASH" --version "$version" --preflight
}
resolve_optional_graph() {
    cargo metadata --locked --format-version 1 --filter-platform "$target" \
        "${metadata[@]}" | \
        python3 -X utf8 -B scripts/migration/check_native_graph.py --root "$root" --variant "$variant"
}
source_before="$(source_preflight)"
lock_before="$(sha256sum -- "$lock")"
graph_before="$(resolve_optional_graph)"
cargo build --locked --release --jobs "${CARGO_BUILD_JOBS:-1}" --target "$target" \
    "${build[@]}" --bin "$binary"
[[ "$(sha256sum -- "$lock")" == "$lock_before" && "$(source_preflight)" == "$source_before" && "$(resolve_optional_graph)" == "$graph_before" ]] || { echo 'Optional tool build inputs changed' >&2; exit 2; }

artifact="$CARGO_TARGET_DIR/$target/release/${binary}.exe"
[[ -f "$artifact" && ! -L "$artifact" && -s "$artifact" ]] || { echo 'Missing optional Sync/Notify/Tauri executable' >&2; exit 2; }
artifact_sha256() {
    local digest
    digest="$(sha256sum -- "$1")"
    printf '%s\n' "${digest%% *}"
}
artifact_before="$(artifact_sha256 "$artifact")"
mkdir -p .aw-build-output
destination="$root/.aw-build-output/native-${variant}-windows"
[[ ! -e "$destination" && ! -L "$destination" ]] || { echo 'Optional tool output already exists' >&2; exit 2; }
stage="$(mktemp -d "$root/.aw-build-output/.native-${variant}-XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
cp -- "$artifact" "$stage/${binary}.exe"
[[ "$(artifact_sha256 "$artifact")" == "$artifact_before" && "$(artifact_sha256 "$stage/${binary}.exe")" == "$artifact_before" ]] || { echo 'Optional tool executable changed while staging' >&2; exit 2; }
python3 -X utf8 -B - "$stage" "$version" "$graph_before" "$source_before" "$AW_BUILD_SOURCE_REVISION" "$AW_BUILD_SOURCE_HASH" "$rust_version" "$artifact_before" "$variant" "$binary" "${lock_before%% *}" <<'PY'
import hashlib, json, pathlib, sys

stage, version, graph, source, revision, snapshot, rust, expected_artifact, variant, binary, lock_digest = sys.argv[1:]
directory = pathlib.Path(stage)
artifact = directory / f"{binary}.exe"
with artifact.open("rb") as stream:
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
if digest != expected_artifact:
    raise SystemExit("Optional tool staged executable changed")
evidence = {
    "schema": 2, "kind": f"optional-unsigned-native-{variant}-build", "version": version,
    "expected_product_version": version.removeprefix("v"), "product_version_verified": False,
    "target": "x86_64-pc-windows-gnu", "revision": revision, "source_snapshot_sha256": snapshot,
    "source_preflight_sha256": source, "native_graph_sha256": graph, "rust": rust,
    "native_graph_scope": "root-workspace-resolved-metadata-with-sync-feature" if variant == "sync" else f"native-only-{variant}-workspace",
    "cargo_lock_sha256": lock_digest,
    "compiler_unit_graph_verified": False, "runtime_dependency_closure_verified": False,
    "authenticode_verified": False,
    "artifact": {"name": artifact.name, "sha256": digest, "size": artifact.stat().st_size},
}
(directory / f"native-{variant}-build-evidence.json").write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8")
PY
[[ ! -e "$destination" && ! -L "$destination" ]] || { echo 'Optional tool output already exists' >&2; exit 2; }
mv -T --no-clobber -- "$stage" "$destination"
[[ ! -e "$stage" ]] || { echo 'Optional tool output already exists' >&2; exit 2; }
trap - EXIT
