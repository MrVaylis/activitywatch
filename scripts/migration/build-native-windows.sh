#!/usr/bin/env bash
set -euo pipefail

# Только из ручного изолированного snapshot build-trust-test.sh.
# Вызов: AW_TBUILD_TARGET=x86_64-pc-windows-gnu build-trust-test.sh root -- bash scripts/migration/build-native-windows.sh VERSION BUN_VERSION NODE_VERSION
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
version="${1:?required product version}"
bun_expected="${2:?required exact Bun version}"
node_expected="${3:?required exact Node version (v prefix)}"
target=x86_64-pc-windows-gnu

[[ ( "$#" -eq 3 || ( "$#" -eq 4 && "$4" == research ) ) && -f "$root/.aw-build-source-manifest" && -n "${AW_BUILD_SOURCE_REVISION:-}" && -n "${AW_BUILD_SOURCE_HASH:-}" && -n "${CARGO_TARGET_DIR:-}" ]] || {
    echo 'Native Windows build requires the trust-test source snapshot' >&2; exit 2;
}
[[ "${CARGO_BUILD_TARGET:-}" == "$target" ]] || { echo 'Windows target must be selected before Cargo cache initialization' >&2; exit 2; }
[[ ${#version} -le 96 && "$version" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*)?(\+[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*)?$ ]] || { echo 'Invalid version' >&2; exit 2; }
unset AW_PRESET_CATEGORY_SETS AW_STUDY_TAXONOMY AW_STUDY_APPS
if [[ "${4:-}" == research ]]; then
    [[ "$version" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+-research$ ]] || { echo 'Expected X.Y.Z-research' >&2; exit 2; }
    export AW_RESEARCH_EDITION=true
    presets="$(python3 -X utf8 -B "$root/scripts/emit_research_category_preset.py")"
    [[ -n "$presets" ]] || { echo 'Missing study presets' >&2; exit 2; }
    export AW_PRESET_CATEGORY_SETS="$presets"
    taxonomy="$(python3 -X utf8 -B "$root/scripts/migration/research_taxonomy.py")"
    [[ -n "$taxonomy" ]] || { echo 'Missing study taxonomy' >&2; exit 2; }
    export AW_STUDY_TAXONOMY="$taxonomy"
    aliases="$(python3 -X utf8 -B -c 'import json,runpy,sys; print(json.dumps(sorted(runpy.run_path(sys.argv[1])["APP_CATEGORY_MAP"])))' "$root/scripts/patch_research_edition_config.py")"
    export AW_STUDY_APPS="$aliases"
else
    [[ "${AW_RESEARCH_EDITION:-false}" == false && "${version,,}" != *research* ]] || { echo 'Use native-research-windows for Research Edition' >&2; exit 2; }
    export AW_RESEARCH_EDITION=false
fi
[[ "$(bun --version)" == "$bun_expected" ]] || { echo 'Unexpected Bun version' >&2; exit 2; }
[[ "$(node --version)" == "$node_expected" ]] || { echo 'Unexpected Node version' >&2; exit 2; }
rust_version="$(rustc --version)"
[[ "$rust_version" == "rustc 1.99.0 "* ]] || { echo 'Unexpected Rust version' >&2; exit 2; }
rustup target list --installed | grep -Fxq "$target" || { echo 'Windows x64 Rust target is missing' >&2; exit 2; }
command -v x86_64-w64-mingw32-gcc >/dev/null || { echo 'Windows x64 linker is missing' >&2; exit 2; }
command -v python3 >/dev/null || { echo 'Python 3 is missing' >&2; exit 2; }

# Проверяем clean source manifest и исходные lock/package inputs до сборки.
source_before="$(python3 -X utf8 -B "$root/scripts/migration/native-windows-evidence.py" \
    --root "$root" --revision "$AW_BUILD_SOURCE_REVISION" --snapshot "$AW_BUILD_SOURCE_HASH" \
    --version "$version" --rust "$rust_version" --bun "$bun_expected" --node "$node_expected" --preflight)"

export AW_VERSION="${version#v}"
export AW_WEBUI_BUILD_ID="aw-native:${AW_VERSION}:${AW_BUILD_SOURCE_REVISION}:${AW_BUILD_SOURCE_HASH}"
export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=x86_64-w64-mingw32-gcc
export CARGO_BUILD_TARGET="$target"
export CARGO_INCREMENTAL=0
export CARGO_CACHE_AUTO_CLEAN_FREQUENCY=never
# GNU ld меняет порядок записей COFF и строк между чистыми сборками.
# Исключаем отладочные символы на этапе линковки до хеширования и подписи.
export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_RUSTFLAGS="-C strip=symbols -C link-arg=-Wl,--no-insert-timestamp"

# Свидетельство повторного использования registry cache хранится в логе.
# Проверяем один реальный архив из Cargo.lock до первого cargo metadata и после сборки.
cache_sample() {
    python3 -I -B - "$root/Cargo.lock" "$CARGO_HOME" <<'PY'
import hashlib, pathlib, sys, tomllib

packages = tomllib.loads(pathlib.Path(sys.argv[1]).read_text("utf-8"))["package"]
serde, = [p for p in packages if p["name"] == "serde" and "checksum" in p]
cache = pathlib.Path(sys.argv[2]) / "registry/cache"
for path in cache.glob(f"*/serde-{serde['version']}.crate"):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != serde["checksum"]:
            raise SystemExit("Unexpected cached serde archive")
    print(serde["checksum"])
    break
else:
    print("missing")
PY
}
cache_before="$(cache_sample)"

# Проверяем фактически разрешённый граф до начала компиляции. Старые
# самостоятельные workspaces не участвуют в штатном native дистрибутиве.
cd "$root"
resolve_native_graph() {
    cargo metadata --locked --format-version 1 --filter-platform "$target" \
        --features aw-engine/embedded-webui | \
        python3 -X utf8 -B scripts/migration/check_native_graph.py --root "$root"
}
graph_before="$(resolve_native_graph)"

cd "$root/webui"
[[ ! -e build && ! -e build-bun ]] || { echo 'Unexpected pre-existing WebUI build' >&2; exit 2; }
bun install --frozen-lockfile
python3 -X utf8 -B -c 'from pathlib import Path; import runpy; runpy.run_path("../scripts/migration/native-windows-evidence.py")["verify_bundled"](Path.cwd())'
bun run build:static
ui_manifest_sha256="$(sha256sum "$root/webui/build/_app/version.json")"
ui_manifest_sha256="${ui_manifest_sha256%% *}"
export AW_WEBUI_MANIFEST_SHA256="$ui_manifest_sha256"

cd "$root"
jobs="${CARGO_BUILD_JOBS:-1}"
# Оба бинарника используют один корневой Cargo.lock и общие path-зависимости.
cargo build --locked --release --jobs "$jobs" --target "$target" \
    -p aw-engine -p aw-agent --features aw-engine/embedded-webui --bins
[[ "$(resolve_native_graph)" == "$graph_before" ]] || { echo 'Native graph changed during build' >&2; exit 2; }

mkdir -p .aw-build-output
python3 -X utf8 -B scripts/migration/native-windows-evidence.py \
    --root "$root" --binaries "$CARGO_TARGET_DIR/$target/release" \
    --output "$root/.aw-build-output/native-windows" \
    --revision "$AW_BUILD_SOURCE_REVISION" --snapshot "$AW_BUILD_SOURCE_HASH" \
    --version "$version" --rust "$rust_version" --bun "$bun_expected" --node "$node_expected" \
    --expected-webui-manifest-sha256 "$ui_manifest_sha256" \
    --expected-native-graph-sha256 "$graph_before" \
    --expected-source-sha256 "$source_before"
cache_after="$(cache_sample)"
evidence="$(sha256sum "$root/.aw-build-output/native-windows/native-build-evidence.json")"
printf 'aw-native-complete evidence=%s cache_before=%s cache_after=%s\n' "${evidence%% *}" "$cache_before" "$cache_after"
