# aw-contracts

Первая часть M1.4. Использует модели из канонического `aw-server-rust/aw-models`, не копируя их реализацию. Каталог `schema.json` содержит семь JSON Schema моделей, полученных через schemars, и отдельное описание строковых интервалов `Query` (форма проверяется сериализационным тестом). `catalog_version` относится только к этому каталогу.

```powershell
cargo test --manifest-path crates/aw-contracts/Cargo.toml --locked -j 1
cargo run --manifest-path crates/aw-contracts/Cargo.toml --locked --bin export-contracts -- --check crates/aw-contracts/schema.json
cargo run --manifest-path crates/aw-contracts/Cargo.toml --locked --bin export-contracts -- --write crates/aw-contracts/schema.json
python -X utf8 -B scripts/migration/generate_contract_types.py
python -X utf8 -B scripts/migration/generate_contract_types.py --check
```

Схемы описывают корректные модели с legacy defaults. `generated.ts` генерируется из JSON Schema; неизвестные структурные ключи приводят к ошибке генерации, дрейф фиксируется `--check`. Это структурные типы, не runtime validator. Схемы не выражают все требования конкретных HTTP маршрутов, отказ при неверном timestamp, обработку частично некорректного импорта `TryVec`, ограничения целых чисел в JavaScript и различия между request/response. Модель event сохраняет произвольные JSON-поля `data`. Интеграция типов в Web UI, паритет Python/Rust, точные error shapes, heartbeat и durability остаются обязательными частями M1.4/M3.
