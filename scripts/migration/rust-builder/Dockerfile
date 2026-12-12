FROM rust:1.99.0-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends libdbus-1-dev libxkbcommon-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN rustup component add rustfmt clippy
