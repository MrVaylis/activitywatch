"""Синтетические .awarchive для 01. Не читает профиль и не вызывает Engine.

Пример: python -B scripts/migration/archive_fixtures.py 4097 sample.awarchive
В stdout идёт эталон исходных данных. Для tamper он относится к файлу до подмены.

Семантический SHA-256 не зависит от разбиения, порядка и физических ID событий.
Для бакета хешируем компактный UTF-8 JSON метаданных (все поля кроме events)
и вслед за ним отсортированные бинарные SHA-256 записей [UTC ns, duration ns,
data]. Ключи объектов сортируются, дубликаты событий сохраняются. Итоговый
SHA-256 берётся от конкатенации бинарных хешей бакетов в порядке их ID.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO


MAX_PART_EVENTS = 4096
MAX_PART_BYTES = 2 * 1024**2
MAX_PARTS = 4096
MAX_EVENTS = 1_000_000
MAX_BUCKETS = 128
MAX_TOTAL_BYTES = 256 * 1024**2
# InputEvent::into_event в v1_mutations.rs вычитает резерв из размера ответа.
MAX_DATA_BYTES = (512 - 16) * 1024
NS = 1_000_000_000
EPOCH_NS = 1_704_067_200 * NS + 123_456_789
CASES = {
    "4095": 4095,
    "4096": 4096,
    "4097": 4097,
    "100000": 100_000,
    "large": 11,
    "research": 4098,
    "research-invalid-last": 4098,
    "tamper": 4097,
    "multi": 4097,
}


def _json(value, *, sort=False) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=sort,
                      separators=(",", ":")).encode("utf-8")


def _utc(nanos: int) -> str:
    seconds, fraction = divmod(nanos, NS)
    instant = datetime.fromtimestamp(seconds, timezone.utc)
    return f"{instant:%Y-%m-%dT%H:%M:%S}.{fraction:09d}Z"


def _sources(case: str):
    host = "research-participant" if case.startswith("research") else "synthetic"
    client = "aw-watcher-window"
    bucket = {
        "id": f"{client}_{host}", "type": "currentwindow", "client": client,
        "hostname": host, "created": "2024-01-01T00:00:00Z", "data": {},
        "metadata": {"start": None, "end": None}, "last_updated": None,
    }
    yield bucket, CASES[case]
    if case == "multi":
        yield dict(bucket, id="empty"), 0
        yield dict(bucket, id="repeated"), 2


def _data(case: str, index: int) -> dict:
    if case.startswith("research"):
        # Во второй части первым повторяется app-2, а не app-1. Сброс таблицы
        # замен на границе частей изменит соответствие псевдонимов.
        if case == "research-invalid-last" and index == 0:
            return {"app": "app-1.exe", "title": "synthetic-invalid"}
        if index and index % 3 == 0:
            return {"app": "firefox.exe", "title": "excluded"}
        return {"app": "app-2.exe" if index % 3 == 1 else "app-1.exe"}
    return {"app": "fixture.exe", "title": 'Пример, "окно"\n🪟',
            "extra": {"index": index, "values": [True, None, "ё"]}}


def _pack(bucket: dict, rows: list[bytes]) -> bytes:
    # События уже сериализованы. Срез убирает только закрывающую скобку объекта.
    prefix = b'{"buckets":{' + _json(bucket["id"]) + b':' + _json(bucket)[:-1]
    return prefix + b',"events":[' + b",".join(rows) + b"]}}}"


def _parts(case: str, bucket: dict, count: int, summary: dict):
    empty_size = len(_pack(bucket, []))
    size = empty_size
    rows = []
    hashes = []
    start = end = None
    # Как у native_export, сначала самые поздние события.
    for position in range(count):
        index = 0 if bucket["id"] == "repeated" else count - 1 - position
        timestamp = EPOCH_NS + index * (2 * NS + 1)
        duration = NS + 1 + index
        data = _data(case, index)
        event = {"timestamp": _utc(timestamp), "duration": duration / NS,
                 "duration_ns": str(duration), "data": data}
        if case == "large":
            # Четыре предельных data и пятая запись до последнего байта части.
            data["padding"] = ""
            padding = MAX_DATA_BYTES - len(_json(data))
            if len(rows) == 4:
                padding = MAX_PART_BYTES - size - 1 - len(_json(event))
            data["padding"] = "x" * padding
        if len(_json(data)) > MAX_DATA_BYTES:
            raise ValueError("Превышен размер данных события")
        row = _json(event)
        if empty_size + len(row) > MAX_PART_BYTES:
            raise ValueError("Событие не помещается в часть")
        if len(rows) == MAX_PART_EVENTS or (rows and size + 1 + len(row) > MAX_PART_BYTES):
            yield _pack(bucket, rows), len(rows)
            rows = []
            size = empty_size
        size += len(row) + (1 if rows else 0)
        rows.append(row)
        start = timestamp if start is None else min(start, timestamp)
        end = timestamp + duration if end is None else max(end, timestamp + duration)
        hashes.append(hashlib.sha256(_json([timestamp, duration, data], sort=True)).digest())
    yield _pack(bucket, rows), len(rows)
    digest = hashlib.sha256(_json(bucket, sort=True))
    hashes.sort()
    for item in hashes:
        digest.update(item)
    summary[bucket["id"]] = {
        "events": count, "start": _utc(start) if start is not None else None,
        "end": _utc(end) if end is not None else None, "semantic_sha256": digest.hexdigest(),
    }


def write_fixture(case: str, output: BinaryIO) -> dict:
    """Записывает один архив в пустой двоичный поток и возвращает эталон."""
    parts = []
    buckets = {}
    events = total = 0
    # Манифест предшествует данным. Не держим весь архив в памяти.
    with tempfile.TemporaryFile() as body:
        for bucket, count in _sources(case):
            if bucket["id"] in buckets or len(buckets) >= MAX_BUCKETS:
                raise ValueError("Повтор бакета или превышен лимит бакетов")
            events += count
            if events > MAX_EVENTS:
                raise ValueError("Превышен лимит событий")
            for raw, n in _parts(case, bucket, count, buckets):
                total += len(raw)
                if len(parts) >= MAX_PARTS or total > MAX_TOTAL_BYTES:
                    raise ValueError("Превышен лимит частей или объёма архива")
                parts.append({"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                              "events": n})
                if case == "tamper" and len(parts) == 2:
                    raw = raw.replace(b"fixture.exe", b"fixturE.exe", 1)
                body.write(raw)
        output.write(_json({"format": "awarchive-1", "parts": parts}) + b"\n")
        body.seek(0)
        shutil.copyfileobj(body, output)
    digest = hashlib.sha256()
    for key in sorted(buckets):
        digest.update(bytes.fromhex(buckets[key]["semantic_sha256"]))
    expected = {"tamper": "reject-sha256", "research-invalid-last": "reject-research"}
    return {"case": case, "expected": expected.get(case, "accept"), "parts": len(parts),
            "bytes": total, "events": events, "buckets": buckets,
            "semantic_sha256": digest.hexdigest()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("case", choices=CASES)
    parser.add_argument("output", type=Path, help="Новый файл .awarchive")
    args = parser.parse_args()
    if args.output.suffix != ".awarchive":
        parser.error("Нужно расширение .awarchive")
    try:
        with args.output.open("xb") as output:
            summary = write_fixture(args.case, output)
    except FileExistsError:
        parser.error("Файл уже существует")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
