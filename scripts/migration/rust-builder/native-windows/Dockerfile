FROM oven/bun:1.4.2@sha256:296a79bbc988bb0a91ef11099af70a78a8cba98b73fd53f7b2a7715b7c86ced2 AS bun
FROM node:22.17.0-bookworm-slim@sha256:358a55f9683d8444a810bf36ff1ea4f60522f55a82cada25f7eabdf79e445226 AS node
FROM rust:1.99.0-bookworm@sha256:b36c246742b4d323472588f789601be34eb4af053255e2af53969078ee8dcec7

COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY Dockerfile builder.lock.json install.py /opt/aw-builder/

# Только подписанный снимок bookworm. Другие источники базового образа не участвуют.
RUN set -eu; \
    test "$(dpkg --print-architecture)" = amd64; \
    echo 'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://snapshot.debian.org/archive/debian/20261115T000000Z/ bookworm main' >/opt/aw-builder/snapshot.list; \
    printf '%s\n' 'Dir::Etc::sourcelist "/opt/aw-builder/snapshot.list";' 'Dir::Etc::sourceparts "-";' >/etc/apt/apt.conf.d/99snapshot; \
    rm -rf /var/lib/apt/lists/*; \
    apt-get -o APT::Update::Error-Mode=any -o Acquire::Retries=3 update; \
    set -- /var/lib/apt/lists/*_InRelease; test "$#" = 1; \
    echo "77737fa4b34f2693e982cc9ee35736816c35a7778fc2d326cc1bbf5b301fe1aa  $1" | sha256sum -c -; \
    apt-get install -y --no-install-recommends \
        ca-certificates=20250419~deb12u1 python3=3.11.2-1+b1 \
        binutils-mingw-w64-x86-64=2.40-2+10.4 \
        mingw-w64-common=10.0.0-3 mingw-w64-x86-64-dev=10.0.0-3 \
        gcc-mingw-w64-base=12.2.0-14+deb12u1+25.2+b1 \
        gcc-mingw-w64-x86-64=12.2.0-14+25.2 \
        gcc-mingw-w64-x86-64-posix=12.2.0-14+deb12u1+25.2+b1 \
        gcc-mingw-w64-x86-64-posix-runtime=12.2.0-14+deb12u1+25.2+b1 \
        gcc-mingw-w64-x86-64-win32=12.2.0-14+deb12u1+25.2+b1 \
        gcc-mingw-w64-x86-64-win32-runtime=12.2.0-14+deb12u1+25.2+b1; \
    rm -rf /var/lib/apt/lists/*; \
    python3 -I -B /opt/aw-builder/install.py
