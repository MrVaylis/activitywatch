#!/bin/bash

set -e

echoerr() { echo "$@" 1>&2; }

function get_platform() {
    # Will return "linux" for GNU/Linux
    #   I'd just like to interject for a moment...
    #   https://wiki.installgentoo.com/index.php/Interjection
    # Will return "macos" for macOS/OS X
    # Will return "windows" for Windows/MinGW/msys

    _platform=$(uname | tr '[:upper:]' '[:lower:]')
    if [[ $_platform == "darwin" ]]; then
        _platform="macos";
    elif [[ $_platform == "msys"* ]]; then
        _platform="windows";
    elif [[ $_platform == "mingw"* ]]; then
        _platform="windows";
    elif [[ $_platform == "linux" ]]; then
        # Nothing to do
        true;
    else
        echoerr "ERROR: $_platform is not a valid platform";
        exit 1;
    fi

    echo $_platform;
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

function get_version() {
    bash "$SCRIPT_DIR/getversion.sh";
}

function get_version_no_prefix() {
    bash "$SCRIPT_DIR/getversion.sh" --strip-v;
}

function get_arch() {
    # Do not use `uname -m` on Windows: Git Bash on windows-11-arm reports
    # x86_64 under x64 emulation (ActivityWatch/activitywatch#1519).
    bash "$SCRIPT_DIR/get-arch.sh"
}

platform=$(get_platform)
version=$(get_version)
version_no_prefix=$(get_version_no_prefix)
arch=$(get_arch)
# Research tags are suffixed (e.g. v0.14.0b3-research), but the edition
# belongs in its own filename token, not in the version part:
#   activitywatch[-tauri][-research]-<version>-<os>-<arch>[-setup].<ext>
version="${version%-research}"
version_no_prefix="${version_no_prefix%-research}"
build_suffix=""
if [[ $TAURI_BUILD == "true" ]]; then
    build_suffix="-tauri"
fi
if [[ $AW_RESEARCH_EDITION == "true" ]]; then
    build_suffix="${build_suffix}-research"
fi

echo "========================================"
echo "Build Version Information"
echo "========================================"
echo "Platform:       $platform"
echo "Arch:           $arch"
echo "Version (with v):  $version"
echo "Version (no v):     $version_no_prefix"
echo "Tauri build:    ${TAURI_BUILD:-false}"
echo "========================================"
echo

# For Tauri Linux builds, include the README. awatcher is bundled inside the
# AppImage/deb/rpm (staged into aw-tauri's modules/ by the Makefile), so the
# loose copy is left out of the zip.
if [[ $platform == "linux" && $TAURI_BUILD == "true" ]]; then
    cp scripts/package/README.txt dist/activitywatch/
    rm -rf dist/activitywatch/awatcher
fi

function build_zip() {
    echo "Zipping executables..."
    pushd dist;
    filename="activitywatch${build_suffix}-${version}-${platform}-${arch}.zip"
    echo "Name of package will be: $filename"

    if [[ $platform == "windows"* ]]; then
        7z a $filename activitywatch;
    else
        zip -r $filename activitywatch;
    fi
    popd;
    echo "Zip built!"
}

function build_setup() {
    filename="activitywatch${build_suffix}-${version}-${platform}-${arch}-setup.exe"
    echo "Name of package will be: $filename"

    innosetupdir="/c/Program Files (x86)/Inno Setup 6"
    if [ ! -d "$innosetupdir" ]; then
        echo "ERROR: Couldn't find innosetup which is needed to build the installer. We suggest you install it using chocolatey. Exiting."
        exit 1
    fi

    if [[ $TAURI_BUILD == "true" ]]; then
        env AW_VERSION=$version_no_prefix "$innosetupdir/iscc.exe" scripts/package/aw-tauri.iss
    else
        env AW_VERSION=$version_no_prefix "$innosetupdir/iscc.exe" scripts/package/activitywatch-setup.iss
    fi
    "$SCRIPT_DIR/collect-setup.sh" "$filename"
    echo "Setup built!"
}

# Include only the standalone Obsidian plugin installation files. The vault,
# local consent, credentials and plugin runtime data remain outside packaging.
obsidian_bundle="dist/activitywatch/extras/obsidian/aw-watcher-obsidian"
mkdir -p "$obsidian_bundle"
unexpected=$(find "$obsidian_bundle" -mindepth 1 -maxdepth 1 \
    \( ! -type f -o \( ! -name main.js -a ! -name manifest.json -a ! -name README.md \) \) -print -quit)
if [[ -L "$obsidian_bundle" ]] || [[ -n "$unexpected" ]]; then
    echoerr "ERROR: unexpected files in Obsidian plugin staging directory"
    exit 1
fi
cp aw-watcher-obsidian/main.js aw-watcher-obsidian/manifest.json aw-watcher-obsidian/README.md "$obsidian_bundle/"

# make package uses subproject specs, not the root macOS aw.spec. Apply the
# product version to their assembled executables before either archive is made.
if [[ $platform == "windows"* ]]; then
    # Windows venvs provide python.exe, not python3.exe.
    python "$SCRIPT_DIR/windows-version-info.py" dist/activitywatch "$version_no_prefix"
fi

build_zip
if [[ $platform == "windows"* ]]; then
    python "$SCRIPT_DIR/assert-windows-pe-arch.py" "dist/$filename" "$arch"
    build_setup
fi

echo
echo "-------------------------------------"
echo "Contents of ./dist"
ls -l dist
echo "-------------------------------------"
