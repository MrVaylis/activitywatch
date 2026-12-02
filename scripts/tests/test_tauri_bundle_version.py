"""The bundle identity must reach the Tauri compile, not only its config."""

import os
from pathlib import Path
import subprocess
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("make") is None or shutil.which("bash") is None,
                    reason="requires GNU make and Bash")
@pytest.mark.parametrize("version", ["v0.14.2", "v0.14.0b5", "v0.14.0b5-research"])
@pytest.mark.parametrize("platform", ["Linux", "Darwin", "MINGW64_NT-10.0"])
def test_tauri_build_receives_original_bundle_version(tmp_path, version, platform):
    shutil.copyfile(ROOT / "Makefile", tmp_path / "Makefile")
    script = tmp_path / "scripts/package/getversion.sh"
    script.parent.mkdir(parents=True)
    script.write_text(f"#!/bin/sh\nprintf '%s\\n' '{version}'\n", encoding="utf-8")
    script.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "AW_VERSION"}
    # Exercise the actual Makefile's exported environment without compiling.
    result = subprocess.run(
        ["make", "-s", "--no-print-directory", "TAURI_BUILD=true", f"OS={platform}",
         "--eval", 'version-probe: ; @echo "[$$AW_VERSION]"', "version-probe"],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    assert result.stdout.strip().splitlines()[-1] == f"[{version}]"
