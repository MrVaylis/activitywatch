"""Tests for scripts/package/get-arch.sh.

Reproduces ActivityWatch/activitywatch#1519: Git Bash on windows-11-arm
reports uname -m as x86_64 under x64 emulation, so a Tauri ARM64 zip was
named windows-x86_64 and overwrote the genuine Intel/AMD asset.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

GET_ARCH = Path(__file__).parents[1] / "package" / "get-arch.sh"


def _test_env() -> dict[str, str]:
    # Эти изолированные заглушки не нуждаются в токенах и настройках сервисов.
    allowed = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
        "HOME", "USERPROFILE", "LANG", "LC_ALL", "LC_CTYPE", "SYSTEMDRIVE",
    }
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def _fake_uname(tmp_path: Path, kernel: str, machine: str) -> Path:
    """Install a uname stub that reports a Windows/Linux kernel + machine."""
    stub = tmp_path / "uname"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "-m" ]]; then echo "' + machine + '"; exit 0; fi\n'
        'echo "' + kernel + '"\n'
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return stub


def run_get_arch(
    tmp_path: Path,
    *,
    kernel: str,
    machine: str,
    extra_env: dict[str, str] | None = None,
) -> str:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_uname(bin_dir, kernel, machine)
    env = _test_env()
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    if extra_env:
        env.update(extra_env)
    result = subprocess.run(
        ["bash", str(GET_ARCH)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_windows_git_bash_arm_runner_uses_runner_arch_not_uname(tmp_path: Path):
    # The v0.14.1 collision: Git Bash uname -m is x86_64, runner is ARM64.
    assert (
        run_get_arch(
            tmp_path,
            kernel="MINGW64_NT-10.0-26100",
            machine="x86_64",
            extra_env={"RUNNER_ARCH": "ARM64"},
        )
        == "aarch64"
    )


def test_windows_git_bash_x64_runner_stays_x86_64(tmp_path: Path):
    assert (
        run_get_arch(
            tmp_path,
            kernel="MINGW64_NT-10.0-26100",
            machine="x86_64",
            extra_env={"RUNNER_ARCH": "X64"},
        )
        == "x86_64"
    )


def test_windows_msys_processor_architecture_arm64_without_runner_arch(tmp_path: Path):
    assert (
        run_get_arch(
            tmp_path,
            kernel="MSYS_NT-10.0",
            machine="x86_64",
            extra_env={"PROCESSOR_ARCHITECTURE": "ARM64"},
        )
        == "aarch64"
    )


def test_windows_amd64_processor_architecture_maps_to_x86_64(tmp_path: Path):
    assert (
        run_get_arch(
            tmp_path,
            kernel="MINGW64_NT-10.0",
            machine="i686",
            extra_env={"PROCESSOR_ARCHITECTURE": "AMD64"},
        )
        == "x86_64"
    )


def test_linux_uname_m_passthrough(tmp_path: Path):
    assert run_get_arch(tmp_path, kernel="Linux", machine="x86_64") == "x86_64"


def test_linux_aarch64_passthrough(tmp_path: Path):
    assert run_get_arch(tmp_path, kernel="Linux", machine="aarch64") == "aarch64"


def test_macos_arm64_stays_arm64_not_aarch64(tmp_path: Path):
    # macOS artifact names already use arm64 (uname -m). Do not rename them.
    assert run_get_arch(tmp_path, kernel="Darwin", machine="arm64") == "arm64"


def test_linux_runner_arch_does_not_override_uname(tmp_path: Path):
    # RUNNER_ARCH is Windows-only for this helper. Linux/macOS keep uname -m
    # so existing activitywatch-*-linux-aarch64 / macos-arm64 names stay put.
    assert (
        run_get_arch(
            tmp_path,
            kernel="Linux",
            machine="x86_64",
            extra_env={"RUNNER_ARCH": "ARM64"},
        )
        == "x86_64"
    )


@pytest.mark.parametrize(
    "kernel,expected_arch,expected_status",
    [("MINGW64_NT-10.0", "aarch64", 37), ("Linux", "x86_64", 0)],
)
def test_package_all_arch_and_pe_check(
    tmp_path: Path, kernel, expected_arch, expected_status
):
    """Execute packaging with cheap archive/PE stubs, not source-text assertions."""
    package_dir = tmp_path / "scripts" / "package"
    package_dir.mkdir(parents=True)
    for name in ("package-all.sh", "get-arch.sh"):
        shutil.copy2(GET_ARCH.parent / name, package_dir / name)
    version = package_dir / "getversion.sh"
    version.write_text(
        '#!/usr/bin/env bash\nif [[ "$1" == "--strip-v" ]]; then echo 1.2.3; else echo v1.2.3; fi\n'
    )
    version.chmod(0o755)
    # Record metadata stamping before archiving; its real Windows resource API
    # is exercised separately by test_windows_version_info.py on Windows CI.
    (package_dir / "windows-version-info.py").write_text(
        "import json, pathlib, sys\n"
        "assert not list(pathlib.Path('dist').glob('*.zip'))\n"
        "pathlib.Path('version-args.json').write_text(json.dumps(sys.argv[1:]))\n"
    )
    # This checker records its exact arguments and fails deliberately. Its zip
    # existence assertion also pins invocation AFTER the archive command.
    (package_dir / "assert-windows-pe-arch.py").write_text(
        "import json, pathlib, sys\n"
        "assert pathlib.Path(sys.argv[1]).is_file()\n"
        "pathlib.Path('pe-args.json').write_text(json.dumps(sys.argv[1:]))\n"
        "sys.exit(37)\n"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_uname(bin_dir, kernel, "x86_64")
    # Windows venvs provide python.exe, not python3.exe. Neither Windows
    # packaging step should require a python3 command to be available.
    for name in ("python", "python3"):
        interpreter = bin_dir / name
        interpreter.write_text(
            "#!/usr/bin/env bash\n"
            + (
                'echo "python3 is unavailable" >&2; exit 127\n'
                if name == "python3"
                else ""
            )
            + f'exec "{sys.executable}" "$@"\n'
        )
        interpreter.chmod(0o755)
    for name in ("7z", "zip"):
        stub = bin_dir / name
        stub.write_text(
            "#!/usr/bin/env bash\n"
            'if [[ "$1" == "a" || "$1" == "-r" ]]; then shift; fi\n'
            'touch "$1"\n'
        )
        stub.chmod(0o755)
    (tmp_path / "dist" / "activitywatch").mkdir(parents=True)
    plugin_source = tmp_path / "aw-watcher-obsidian"
    plugin_source.mkdir()
    plugin_files = {"main.js": "module.exports = {};", "manifest.json": "{}", "README.md": "plugin"}
    for name, content in plugin_files.items():
        (plugin_source / name).write_text(content)
    (plugin_source / "data.json").write_text('{"synthetic-private": true}')
    env = _test_env()
    env.update(
        PATH=str(bin_dir) + os.pathsep + env.get("PATH", ""),
        RUNNER_ARCH="ARM64",
        TAURI_BUILD="false",
        AW_RESEARCH_EDITION="false",
    )
    result = subprocess.run(
        ["bash", str(package_dir / "package-all.sh")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == expected_status, result.stdout + result.stderr
    platform = "windows" if kernel.startswith("MINGW") else "linux"
    archive = f"activitywatch-v1.2.3-{platform}-{expected_arch}.zip"
    assert sorted(p.name for p in (tmp_path / "dist").glob("*.zip")) == [archive]
    bundle = tmp_path / "dist" / "activitywatch" / "extras" / "obsidian" / "aw-watcher-obsidian"
    assert {p.name: p.read_text() for p in bundle.iterdir()} == plugin_files
    args_file = tmp_path / "pe-args.json"
    if platform == "windows":
        assert json.loads((tmp_path / "version-args.json").read_text()) == [
            "dist/activitywatch",
            "1.2.3",
        ]
        assert json.loads(args_file.read_text()) == [f"dist/{archive}", expected_arch]
        assert "Couldn't find innosetup" not in result.stdout
        assert "Setup built!" not in result.stdout
        assert "Contents of ./dist" not in result.stdout
    else:
        assert not (tmp_path / "version-args.json").exists()
        assert not args_file.exists()
        assert "Contents of ./dist" in result.stdout

    # A reused staging directory must not package runtime or user data.
    private = bundle / "data.json"
    private.write_text('{"synthetic-private": true}')
    result = subprocess.run(
        ["bash", str(package_dir / "package-all.sh")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "unexpected files in Obsidian plugin staging directory" in result.stderr
    assert private.read_text() == '{"synthetic-private": true}'
