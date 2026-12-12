#!/usr/bin/env python3
"""Адаптеры Authenticode и извлечения установщика для native-windows-release.py."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


def setting(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"Missing {name}")
    return value


def require_regular(path: Path) -> None:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or not info.st_size
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Expected a non-empty regular file")


def digest(path: Path) -> str:
    require_regular(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def invoke(command: list[str], *, reject_warnings: bool = False) -> bytes:
    # Не передаём в отчёт аргументы, вывод инструментов и пути к ключам.
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=540)
    if result.returncode or (reject_warnings and result.stderr.strip()):
        raise ValueError("Native packaging tool failed or reported extraction warnings")
    return result.stdout


def sign(path: Path) -> None:
    before = digest(path)
    tsa = setting("AW_NATIVE_TIMESTAMP_URL")
    if not tsa.startswith("https://"):
        raise ValueError("Expected an HTTPS timestamp endpoint")
    command = [setting("AW_NATIVE_OSSLSIGNCODE"), "sign", "-h", "sha256",
               "-certs", setting("AW_NATIVE_PE_CERTS_FILE"), "-key", setting("AW_NATIVE_PE_KEY_FILE"),
               "-ts", tsa]
    if os.environ.get("AW_NATIVE_PE_PASSWORD_FILE"):
        command.extend(["-readpass", setting("AW_NATIVE_PE_PASSWORD_FILE")])
    with tempfile.TemporaryDirectory(prefix="aw-sign-", dir=path.parent) as temp:
        signed = Path(temp) / path.name
        invoke([*command, "-in", str(path), "-out", str(signed)])
        require_regular(signed)
        if digest(path) != before:
            raise ValueError("PE input changed during signing")
        signed.replace(path)


def verify(path: Path, expected: str) -> dict:
    if not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError("Invalid signer fingerprint")
    before = digest(path)
    output = invoke([setting("AW_NATIVE_OSSLSIGNCODE"), "verify",
                     "-CAfile", setting("AW_NATIVE_PE_CA_FILE"),
                     "-TSA-CAfile", setting("AW_NATIVE_TSA_CA_FILE"),
                     "-require-leaf-hash", "sha256:" + expected, "-in", str(path)])
    require_verified_signature(output)
    if digest(path) != before:
        raise ValueError("PE changed during verification")
    return {"valid": True, "chain_verified": True, "timestamp_verified": True,
            "signer_sha256": expected, "file_sha256": before}


def require_verified_signature(output: bytes) -> None:
    # Нулевой код сам по себе допускает PE без timestamp. Требуем единственную
    # подпись, чтобы все подтверждения относились к одному сертификату.
    lines = [line.strip() for line in output.splitlines()]
    for prefix, value in ((b"Leaf hash match:", b"ok"),
                          (b"Timestamp Server Signature verification:", b"ok"),
                          (b"Signature verification:", b"ok"),
                          (b"Number of verified signatures:", b"1")):
        if [line for line in lines if line.startswith(prefix)] != [prefix + b" " + value]:
            raise ValueError("Incomplete or ambiguous Authenticode verification")
    if sum(line.startswith(b"Signature Index:") for line in lines) != 1:
        raise ValueError("Expected one verified signature")


def extract(installer: Path, destination: Path) -> None:
    require_regular(installer)
    if (not destination.is_dir() or destination.is_symlink() or any(destination.iterdir())
            or getattr(destination.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Expected an empty extraction directory")
    with tempfile.TemporaryDirectory(prefix="aw-inno-extract-", dir=destination.parent) as temp:
        root = Path(temp)
        invoke([setting("AW_NATIVE_INNOEXTRACT"), "--silent", "--extract", "--collisions", "error",
                "--output-dir", str(root), str(installer)], reject_warnings=True)
        # Не фильтруем файлы при распаковке. Лишние каталоги или payload
        # должны привести к отказу до подписания манифеста.
        app = root / "app"
        if (list(root.iterdir()) != [app] or not app.is_dir() or app.is_symlink()
                or getattr(app.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Expected only the Inno Setup app directory")
        for item in app.iterdir():
            require_regular(item)
            os.link(item, destination / item.name)


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 2 and argv[0] == "sign":
            sign(Path(argv[1]).absolute())
        elif len(argv) == 3 and argv[0] == "verify":
            print(json.dumps(verify(Path(argv[1]).absolute(), argv[2])))
        elif len(argv) == 3 and argv[0] == "extract":
            extract(Path(argv[1]).absolute(), Path(argv[2]).absolute())
        else:
            raise ValueError("Expected sign PE, verify PE FINGERPRINT or extract INSTALLER DIRECTORY")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error) if isinstance(error, ValueError) else "Native packaging adapter failed", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
