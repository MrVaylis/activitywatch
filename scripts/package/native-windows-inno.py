#!/usr/bin/env python3
"""Явный Inno Setup adapter для native installer на подготовленном release host."""

from __future__ import annotations

import os
import hashlib
import json
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path, PureWindowsPath


VERSION = re.compile(r"v?[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?")
HEX256 = re.compile(r"[0-9a-f]{64}")
STAGE_FILES = {"aw-engine.exe", "aw-agent.exe", "native-build-evidence.json",
               "release-info.json", "sbom.cdx.json", "LICENSE.txt"}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def windows_version(version: str) -> str:
    if len(version) > 96 or not VERSION.fullmatch(version):
        raise ValueError("Invalid release version")
    numbers = [int(value) for value in re.split(r"[-+]", version.removeprefix("v"), 1)[0].split(".")]
    if max(numbers) > 65535:
        raise ValueError("Windows version components must fit in 16 bits")
    return ".".join(map(str, [*numbers, 0]))


def tool_path(value: str) -> Path:
    return Path(shutil.which(value) or value).resolve(strict=True)


def regular(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def windows_path(path: Path) -> str:
    if os.name == "nt":
        value = str(path)
    else:
        converter = os.environ.get("AW_INNO_WINEPATH")
        if not converter:
            raise ValueError("AW_INNO_WINEPATH is required for the Linux release host")
        result = subprocess.run([str(tool_path(converter)), "-w", str(path)], check=True,
                                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
        value = result.stdout.rstrip("\r\n")
    if not PureWindowsPath(value).is_absolute() or any(ord(char) < 32 or char in '"{}' for char in value):
        raise ValueError("Invalid Wine path conversion")
    return value


def main(argv: list[str]) -> int:
    try:
        if len(argv) != 5:
            raise ValueError("Expected ISS, staging directory, version, output path, approved compiler SHA-256")
        iss = Path(argv[0]).absolute()
        stage = Path(argv[1]).absolute()
        version = argv[2]
        output = Path(argv[3]).absolute()
        numeric = windows_version(version)
        if (not stage.is_dir() or stage.is_symlink()
                or getattr(stage.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not regular(iss) or output.suffix.lower() != ".exe"
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]{0,180}", output.stem)
                or output.stem.endswith(".") or output.exists() or output.is_symlink()):
            raise ValueError("Invalid installer staging or output path")
        entries = {path.name: path for path in stage.iterdir()}
        if set(entries) != STAGE_FILES or any(not regular(path) for path in entries.values()):
            raise ValueError("Unexpected installer staging files")
        compiler = os.environ.get("AW_INNO_ISCC")
        expected_compiler = argv[4]
        if not compiler or not HEX256.fullmatch(expected_compiler):
            raise ValueError("AW_INNO_ISCC and approved compiler SHA-256 are required")
        compiler_path = tool_path(compiler)
        if sha256(compiler_path) != expected_compiler:
            raise ValueError("Installer compiler fingerprint mismatch")
        report = {"compiler_sha256": expected_compiler, "python": sys.version}
        if os.name == "nt":
            command = [str(compiler_path)]
            report["host"] = "windows"
        else:
            wine = os.environ.get("AW_INNO_WINE")
            if not wine:
                raise ValueError("AW_INNO_WINE is required for the Linux release host")
            wine_path = tool_path(wine)
            converter = tool_path(os.environ["AW_INNO_WINEPATH"])
            report.update({"host": "wine", "wine_sha256": sha256(wine_path),
                           "winepath_sha256": sha256(converter),
                           "wine_version": subprocess.run([str(wine_path), "--version"], check=True,
                                                          capture_output=True, text=True, timeout=30,
                                                          stdin=subprocess.DEVNULL).stdout.strip()})
            command = [str(wine_path), windows_path(compiler_path)]
        # Компилятор пишет только во временный каталог. Публикация через link
        # создаёт новый файл эксклюзивно, не заменяя существующий output.
        with tempfile.TemporaryDirectory(prefix="aw-inno-", dir=output.parent) as temp:
            temporary = Path(temp)
            generated = temporary / output.name
            if re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+-research", version):
                command.append("/DAWNativeResearch=1")
            command.extend([
                "/Qp", f"/DAWNativeStage={windows_path(stage)}", f"/DAWNativeVersion={version}",
                f"/DAWNativeNumericVersion={numeric}",
                f"/O{windows_path(temporary)}", f"/F{output.stem}", windows_path(iss),
            ])
            subprocess.run(command, check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
            if not regular(generated) or not generated.stat().st_size or set(temporary.iterdir()) != {generated}:
                raise ValueError("Inno Setup produced unexpected installer output")
            if sha256(compiler_path) != expected_compiler:
                raise ValueError("Installer compiler changed during build")
            os.link(generated, output)
        print(json.dumps(report))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Native installer failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
