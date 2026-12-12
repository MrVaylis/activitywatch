"""Подготовка дополнительных компонентов закреплённого Rust внутри builder."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib
import urllib.request


def download(url, path, digest):
    with urllib.request.urlopen(url, timeout=120) as response, path.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Unexpected Rust distribution digest: {url}")


def main():
    directory = Path(__file__).parent
    lock = json.loads((directory / "builder.lock.json").read_bytes())
    rust = lock["rust"]
    manifest = directory / "channel.toml"
    download(rust["manifest"], manifest, rust["sha256"])
    packages = tomllib.loads(manifest.read_text("utf-8"))["pkg"]
    cache = Path(os.environ["RUSTUP_HOME"]) / "downloads"
    cache.mkdir(exist_ok=True)
    for name, component in rust["components"].items():
        target = packages[name]["target"][component["target"]]
        digest = component["sha256"]
        if target["xz_hash"] != digest or not target["xz_url"].startswith("https://static.rust-lang.org/dist/"):
            raise ValueError(f"Unexpected Rust component: {name}")
        download(target["xz_url"], cache / digest, digest)
    # rustup повторно сверяет кэш по манифесту toolchain из закреплённого образа.
    env = dict(os.environ, RUSTUP_DIST_SERVER="file:///opt/aw-builder/offline")
    subprocess.run(["rustup", "target", "add", "--toolchain", "1.99.0", "x86_64-pc-windows-gnu"],
                   env=env, check=True)
    subprocess.run(["rustup", "component", "add", "--toolchain", "1.99.0", "rustfmt", "clippy"],
                   env=env, check=True)


if __name__ == "__main__":
    main()
