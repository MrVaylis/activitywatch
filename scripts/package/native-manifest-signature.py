#!/usr/bin/env python3
"""Detached Ed25519 подпись update manifest через заранее подготовленные ключи."""

from __future__ import annotations

import os
import hashlib
import json
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


HEX256 = re.compile(r"[0-9a-f]{64}")
ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")


def public_key_fingerprint(der: bytes, expected: str) -> str:
    if len(der) != 44 or not der.startswith(ED25519_SPKI_PREFIX):
        raise ValueError("Expected Ed25519 public key (DER SPKI)")
    actual = hashlib.sha256(der).hexdigest()
    if not HEX256.fullmatch(expected) or actual != expected:
        raise ValueError("Manifest key fingerprint mismatch")
    return actual


def regular(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def openssl_output(command: list[str]) -> bytes:
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    if result.returncode:
        raise ValueError("OpenSSL operation failed")
    return result.stdout


def main(argv: list[str]) -> int:
    try:
        if len(argv) != 4 or argv[0] not in {"sign", "verify"}:
            raise ValueError("Usage: native-manifest-signature.py sign|verify MANIFEST SIGNATURE EXPECTED_KEY_SHA256")
        mode, manifest, signature, expected = argv
        if not HEX256.fullmatch(expected):
            raise ValueError("Expected approved Ed25519 public key SHA-256")
        manifest_path = Path(manifest).absolute()
        signature_path = Path(signature).absolute()
        if not regular(manifest_path):
            raise ValueError("Invalid manifest file")
        manifest_bytes = manifest_path.read_bytes()
        openssl = os.environ.get("AW_NATIVE_OPENSSL", "openssl")
        key_var = "AW_NATIVE_MANIFEST_SIGNING_KEY_FILE" if mode == "sign" else "AW_NATIVE_MANIFEST_PUBLIC_KEY_FILE"
        key = os.environ.get(key_var)
        if not key:
            raise ValueError(f"Missing {key_var}")
        # Проверяем именно публичную часть ключа; секретные данные не выводятся.
        public_command = [openssl, "pkey", "-in", key, "-pubout", "-outform", "DER"]
        if mode == "verify":
            public_command.append("-pubin")
        der = openssl_output(public_command)
        fingerprint = public_key_fingerprint(der, expected)
        with tempfile.TemporaryDirectory(prefix="aw-manifest-",
                                         dir=signature_path.parent if mode == "sign" else None) as directory:
            work = Path(directory)
            frozen_manifest = work / "manifest"
            frozen_signature = work / "signature"
            public_key = work / "public.der"
            frozen_manifest.write_bytes(manifest_bytes)
            public_key.write_bytes(der)
            if mode == "sign":
                if signature_path.exists() or signature_path.is_symlink():
                    raise ValueError("Signature output must be new")
                signature_bytes = openssl_output([openssl, "pkeyutl", "-sign", "-rawin",
                                                  "-inkey", key, "-in", str(frozen_manifest)])
            else:
                if not regular(signature_path) or signature_path.stat().st_size != 64:
                    raise ValueError("Expected a 64-byte Ed25519 signature")
                signature_bytes = signature_path.read_bytes()
            if len(signature_bytes) != 64:
                raise ValueError("Expected a 64-byte Ed25519 signature")
            frozen_signature.write_bytes(signature_bytes)
            # Используем проверенный DER, исключая повторное чтение изменяемого public key.
            openssl_output([openssl, "pkeyutl", "-verify", "-rawin", "-pubin", "-keyform", "DER",
                            "-inkey", str(public_key), "-in", str(frozen_manifest),
                            "-sigfile", str(frozen_signature)])
            if manifest_path.read_bytes() != manifest_bytes:
                raise ValueError("Manifest changed during signature operation")
            if mode == "sign":
                os.link(frozen_signature, signature_path)
            else:
                if signature_path.read_bytes() != signature_bytes:
                    raise ValueError("Signature changed during verification")
                print(json.dumps({"valid": True, "key_sha256": fingerprint,
                                  "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                                  "signature_sha256": hashlib.sha256(signature_bytes).hexdigest()}))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Manifest signature: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
