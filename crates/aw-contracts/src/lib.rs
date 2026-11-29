//! Схемы JSON-контрактов на основе моделей канонического Rust-сервера.

pub use aw_models::{Bucket, BucketMetadata, BucketsExport, Event, Info, Query, Settings};
use schemars::{schema_for, JsonSchema};
use serde_json::{json, Value};

/// Версия каталога схем. Не является версией legacy HTTP API или SQLite.
pub const SCHEMA_CATALOG_VERSION: u32 = 1;

// У legacy Query нет JsonSchema, а TimeInterval имеет собственную строковую
// сериализацию. Этот тип описывает форму запроса; десериализация и семантика
// остаются в aw_models::Query.
#[allow(dead_code)]
#[derive(JsonSchema)]
struct QueryWire {
    /// Интервалы RFC 3339 start/end, разделённые косой чертой.
    timeperiods: Vec<String>,
    query: Vec<String>,
}

fn schema<T: JsonSchema>() -> Result<Value, serde_json::Error> {
    serde_json::to_value(schema_for!(T))
}

/// Схемы описывают форму корректных моделей, включая legacy defaults.
/// Это не полный валидатор: TryVec может отбрасывать некорректные события,
/// а семантика маршрутов и durable acknowledgement задаётся отдельно.
pub fn schema_catalog() -> Result<Value, serde_json::Error> {
    Ok(json!({
        "catalog_version": SCHEMA_CATALOG_VERSION,
        "models": {
            "Bucket": schema::<Bucket>()?,
            "BucketMetadata": schema::<BucketMetadata>()?,
            "BucketsExport": schema::<BucketsExport>()?,
            "Event": schema::<Event>()?,
            "Info": schema::<Info>()?,
            "Query": schema::<QueryWire>()?,
            "Settings": schema::<Settings>()?,
        }
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn event_preserves_arbitrary_data_and_legacy_defaults() {
        let data = json!({"app": "synthetic", "unknown": {"nested": [null, true, 7]}});
        let event: Event = serde_json::from_value(json!({
            "timestamp": "2020-01-01T00:00:00Z",
            "data": data,
        }))
        .unwrap();
        let value = serde_json::to_value(&event).unwrap();
        assert_eq!(value["id"], Value::Null);
        assert_eq!(value["duration"], json!(0.0));
        assert_eq!(value["data"], data);
    }

    #[test]
    fn bucket_uses_wire_type_and_not_internal_bid() {
        let bucket: Bucket = serde_json::from_value(json!({
            "id": "synthetic-bucket", "type": "test", "client": "fixture", "hostname": "fixture"
        }))
        .unwrap();
        let value = serde_json::to_value(&bucket).unwrap();
        assert_eq!(value["type"], "test");
        assert!(value.get("bid").is_none());
        assert!(value.get("_type").is_none());
        assert_eq!(value["data"], json!({}));
    }

    #[test]
    fn query_schema_matches_legacy_wire_shape() {
        let value = json!({
            "timeperiods": ["2020-01-01T00:00:00+00:00/2020-01-02T00:00:00+00:00"],
            "query": ["RETURN = [];"],
        });
        let query: Query = serde_json::from_value(value.clone()).unwrap();
        assert_eq!(serde_json::to_value(&query).unwrap(), value);
        let catalog = schema_catalog().unwrap();
        assert_eq!(
            catalog["models"]["Query"]["properties"]["timeperiods"]["items"]["type"],
            "string"
        );
        assert_eq!(
            catalog["models"]["Query"]["properties"]["query"]["items"]["type"],
            "string"
        );
    }

    #[test]
    fn legacy_info_without_profile_defaults_to_default() {
        let info: Info = serde_json::from_value(json!({
            "hostname": "fixture", "version": "0.1.0", "testing": false, "device_id": "fixture-id"
        }))
        .unwrap();
        assert_eq!(info.profile, "default");
    }

    #[test]
    fn catalog_uses_legacy_model_schema_and_is_deterministic() {
        let first = schema_catalog().unwrap();
        assert_eq!(first, schema_catalog().unwrap());
        assert_eq!(first["catalog_version"], SCHEMA_CATALOG_VERSION);
        assert_eq!(
            first["models"]["Event"]["properties"]["duration"]["type"],
            "number"
        );
        assert!(first["models"]["Event"]["properties"].get("data").is_some());
        assert!(first["models"]["Bucket"]["properties"].get("bid").is_none());
    }
}
