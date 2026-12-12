use std::collections::{BTreeMap, BTreeSet};

use aw_datastore::{DatastoreError, DurableMutation, DurablePolicy};
use aw_models::Bucket as StoredBucket;
use chrono::{DateTime, Utc};
use serde::de::{value::MapAccessDeserializer, Error, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value};

const HOST: &str = "research-participant";
// Те же границы, что у aw_datastore::export, в том числе после замены имён.
const MAX_BYTES: usize = 4 * 1024 * 1024 - 256;
const MAX_EVENTS: usize = 4096;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Export {
    #[serde(deserialize_with = "unique_map")]
    buckets: BTreeMap<String, Object<Bucket>>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Bucket {
    id: String,
    #[serde(rename = "type")]
    kind: String,
    client: String,
    hostname: String,
    created: Option<DateTime<Utc>>,
    data: BTreeMap<String, ()>,
    metadata: Object<Bounds>,
    last_updated: Option<DateTime<Utc>>,
    events: Vec<Object<Event>>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Bounds {
    start: Option<DateTime<Utc>>,
    end: Option<DateTime<Utc>>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Event {
    #[serde(skip_serializing)]
    id: String,
    timestamp: DateTime<Utc>,
    duration: f64,
    duration_ns: String,
    #[serde(deserialize_with = "unique_map")]
    data: BTreeMap<String, Field>,
}

#[derive(Deserialize, Serialize)]
#[serde(untagged)]
enum Field {
    Text(String),
    Flag(bool),
}

// Стандартный Deserialize для структур допускает и позиционные массивы.
// В native_export у каждой записи должны быть явно названы поля.
#[derive(Serialize)]
#[serde(transparent)]
struct Object<T>(T);

impl<'de, T: Deserialize<'de>> Deserialize<'de> for Object<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct ObjectVisitor<T>(std::marker::PhantomData<T>);
        impl<'de, T: Deserialize<'de>> Visitor<'de> for ObjectVisitor<T> {
            type Value = Object<T>;

            fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str("объект JSON")
            }

            fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<Self::Value, A::Error> {
                T::deserialize(MapAccessDeserializer::new(map)).map(Object)
            }
        }
        deserializer.deserialize_map(ObjectVisitor(std::marker::PhantomData))
    }
}

// Обычный разбор в Value потерял бы первое из двух одноимённых полей.
fn unique_map<'de, D, T>(deserializer: D) -> Result<BTreeMap<String, T>, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    struct Unique<T>(std::marker::PhantomData<T>);
    impl<'de, T: Deserialize<'de>> Visitor<'de> for Unique<T> {
        type Value = BTreeMap<String, T>;

        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("объект с уникальными ключами")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let mut values = BTreeMap::new();
            while let Some((key, value)) = map.next_entry()? {
                if values.insert(key, value).is_some() {
                    return Err(A::Error::custom("повтор ключа"));
                }
            }
            Ok(values)
        }
    }
    deserializer.deserialize_map(Unique(std::marker::PhantomData))
}

fn decimal(value: &str) -> Result<i64, ()> {
    let number = value.parse::<i64>().map_err(|_| ())?;
    (number >= 0 && number.to_string() == value)
        .then_some(number)
        .ok_or(())
}

fn study_data() -> &'static (BTreeSet<String>, BTreeSet<String>) {
    static DATA: std::sync::OnceLock<(BTreeSet<String>, BTreeSet<String>)> =
        std::sync::OnceLock::new();
    DATA.get_or_init(|| {
        let rules: Vec<(String, String)> =
            serde_json::from_str(option_env!("AW_STUDY_TAXONOMY").unwrap_or("[]"))
                .unwrap_or_default();
        let mut labels: BTreeSet<_> = rules.into_iter().map(|(_, label)| label).collect();
        labels.insert("excluded".to_owned());
        let approved =
            serde_json::from_str(option_env!("AW_STUDY_APPS").unwrap_or("[]")).unwrap_or_default();
        (labels, approved)
    })
}

fn watcher(kind: &str) -> Option<&'static str> {
    match kind {
        "currentwindow" => Some("aw-watcher-window"),
        "afkstatus" => Some("aw-watcher-afk"),
        "activity" => Some("aw-watcher-activity"),
        _ => None,
    }
}

pub(super) fn valid_bucket(kind: &str, client: &str, data: &Map<String, Value>) -> bool {
    watcher(kind) == Some(client) && data.is_empty()
}

fn valid_app(app: &str) -> bool {
    (5..=256).contains(&app.len())
        && app.trim() == app
        && app.ends_with(".exe")
        && !app
            .chars()
            .any(|c| c.is_control() || matches!(c, '/' | '\\' | ':'))
}

// Имена Windows-процессов из agent_runtime::research::browser.
fn browser(app: &str) -> bool {
    matches!(
        app,
        "chromium.exe"
            | "vivaldi.exe"
            | "chrome.exe"
            | "brave.exe"
            | "firefox.exe"
            | "msedge.exe"
            | "opera.exe"
    )
}

pub(super) fn input_data<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Map<String, Value>, D::Error> {
    if !super::research_edition() {
        return Map::deserialize(deserializer);
    }
    // Проверяем дубли до преобразования в JSON-объект, включая CAS.
    let fields: BTreeMap<String, Value> = unique_map(deserializer)?;
    Ok(fields.into_iter().collect())
}

fn valid_window(app: &str, title: Option<&str>) -> bool {
    valid_app(app)
        && app.to_lowercase() == app
        && if browser(app) {
            title.is_some_and(|label| study_data().0.contains(label))
        } else {
            title.is_none_or(str::is_empty)
        }
}

fn valid_data(kind: &str, data: &Map<String, Value>) -> bool {
    match kind {
        "afkstatus" => {
            data.len() == 1
                && matches!(
                    data.get("status").and_then(Value::as_str),
                    Some("afk" | "not-afk")
                )
        }
        "activity" => data.len() == 1 && data.get("active").is_some_and(Value::is_boolean),
        "currentwindow" => {
            let Some(app) = data.get("app").and_then(Value::as_str) else {
                return false;
            };
            match data.get("title") {
                None => data.len() == 1 && valid_window(app, None),
                Some(Value::String(title)) => data.len() == 2 && valid_window(app, Some(title)),
                _ => false,
            }
        }
        _ => false,
    }
}

pub(super) fn valid_batch(bucket: &aw_models::Bucket, events: &[aw_models::Event]) -> bool {
    valid_bucket(&bucket._type, &bucket.client, &bucket.data)
        && events
            .iter()
            .all(|event| valid_data(&bucket._type, &event.data))
}

pub(super) const POLICY: DurablePolicy = DurablePolicy {
    check_mutation,
    check_batch: |bucket, events| require_valid(valid_batch(bucket, events)),
};

fn require_valid(valid: bool) -> Result<(), DatastoreError> {
    if valid {
        Ok(())
    } else {
        Err(DatastoreError::InvalidEvent("invalid research data".into()))
    }
}

fn check_mutation(
    current: Option<&StoredBucket>,
    mutation: &DurableMutation,
) -> Result<(), DatastoreError> {
    use DurableMutation::*;
    let valid = match mutation {
        CreateBucket {
            client,
            bucket_type,
            data,
        } => valid_bucket(bucket_type, client, data),
        UpdateBucket {
            client,
            bucket_type,
            data,
        } => {
            valid_bucket(bucket_type, client, data)
                && current.is_some_and(|bucket| bucket._type == *bucket_type)
        }
        Events(events) => current.is_some_and(|bucket| valid_batch(bucket, events)),
        Heartbeat(event, _) | UpdateEvent(event) => {
            current.is_some_and(|bucket| valid_batch(bucket, std::slice::from_ref(event)))
        }
        CompareAndUpdateEvent {
            event,
            expected_event,
        } => current.is_some_and(|bucket| {
            valid_batch(bucket, std::slice::from_ref(event))
                && valid_data(&bucket._type, &expected_event.data)
        }),
        // Удаление не добавляет данных и остаётся доступным для очистки.
        DeleteBucket | DeleteEvents(_) | CompareAndDeleteEvent { .. } => true,
    };
    require_valid(valid)
}

impl Event {
    fn sanitize(
        &mut self,
        kind: &str,
        apps: &mut BTreeMap<String, usize>,
        approved: &BTreeSet<String>,
    ) -> Result<(), ()> {
        let nanos = decimal(&self.duration_ns)?;
        let seconds = nanos as f64 / 1_000_000_000.0;
        if (self.duration - seconds).abs() > seconds.max(1.0) * f64::EPSILON {
            return Err(());
        }
        self.duration = seconds;
        self.timestamp
            .timestamp_nanos_opt()
            .and_then(|start| start.checked_add(nanos))
            .ok_or(())?;

        match kind {
            "afkstatus" if self.data.len() == 1 => match self.data.get("status") {
                Some(Field::Text(status)) if matches!(status.as_str(), "afk" | "not-afk") => Ok(()),
                _ => Err(()),
            },
            "activity"
                if self.data.len() == 1
                    && matches!(self.data.get("active"), Some(Field::Flag(_))) =>
            {
                Ok(())
            }
            "currentwindow" => {
                let category = match self.data.remove("title") {
                    None => None,
                    Some(Field::Text(text)) if text.is_empty() => None,
                    Some(Field::Text(text)) => Some(text),
                    _ => return Err(()),
                };
                if self.data.len() != 1 {
                    return Err(());
                }
                let Some(Field::Text(app)) = self.data.get_mut("app") else {
                    return Err(());
                };
                if !valid_window(app, category.as_deref()) {
                    return Err(());
                }
                // Вне утверждённого словаря нельзя отличить импортированный
                // идентификатор участника от имени приложения.
                if !approved.contains(app.as_str()) && !browser(app) {
                    let next = apps.len() + 1;
                    let index = apps.entry(std::mem::take(app)).or_insert(next);
                    *app = format!("app-{index}.exe");
                }
                if let Some(text) = category {
                    self.data.insert("title".to_owned(), Field::Text(text));
                }
                Ok(())
            }
            _ => Err(()),
        }
    }
}

pub(crate) fn sanitize(bytes: Vec<u8>) -> Result<Vec<u8>, ()> {
    sanitize_part(bytes, &study_data().1, &mut ArchivePolicy::default())
}

#[cfg(test)]
pub(super) fn sanitize_with_apps(
    bytes: Vec<u8>,
    approved: &BTreeSet<String>,
) -> Result<Vec<u8>, ()> {
    sanitize_part(bytes, approved, &mut ArchivePolicy::default())
}

#[derive(Default)]
pub(crate) struct ArchivePolicy {
    apps: BTreeMap<String, usize>,
    sources: BTreeMap<String, String>,
}

impl ArchivePolicy {
    pub(crate) fn apply(&mut self, bytes: Vec<u8>) -> Result<Vec<u8>, ()> {
        sanitize_part(bytes, &study_data().1, self)
    }
}

fn sanitize_part(
    bytes: Vec<u8>,
    approved: &BTreeSet<String>,
    policy: &mut ArchivePolicy,
) -> Result<Vec<u8>, ()> {
    if bytes.len() > MAX_BYTES {
        return Err(());
    }
    let Object(input): Object<Export> = serde_json::from_slice(&bytes).map_err(|_| ())?;
    let mut buckets = BTreeMap::new();
    let mut ids = BTreeSet::new();
    for (key, Object(mut bucket)) in input.buckets {
        // Идентичность задаёт тип сборщика. Даже префикс исходного ключа
        // может содержать имя участника и не должен попасть в результат.
        let client = watcher(&bucket.kind).ok_or(())?;
        if key.is_empty()
            || key != bucket.id
            || bucket.client != client
            || bucket.hostname.is_empty()
            || !bucket.data.is_empty()
            || bucket.last_updated.is_some()
        {
            return Err(());
        }
        bucket.id = format!("{client}_{HOST}");
        if policy
            .sources
            .insert(bucket.id.clone(), key.clone())
            .is_some_and(|prior| prior != key)
        {
            return Err(());
        }
        bucket.hostname = HOST.into();
        for Object(event) in &mut bucket.events {
            let id = decimal(&event.id)?;
            if id == 0 || ids.len() >= MAX_EVENTS || !ids.insert(id) {
                return Err(());
            }
            event.sanitize(&bucket.kind, &mut policy.apps, approved)?;
            if policy.apps.len() > 65_536 {
                return Err(());
            }
        }
        if buckets.insert(bucket.id.clone(), Object(bucket)).is_some() {
            return Err(());
        }
    }
    let output = serde_json::to_vec(&Export { buckets }).map_err(|_| ())?;
    (output.len() <= MAX_BYTES).then_some(output).ok_or(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn study_writes_accept_only_native_fields_for_the_bucket_kind() {
        for (kind, data) in [
            ("currentwindow", json!({"app":"code.exe","title":""})),
            (
                "currentwindow",
                json!({"app":"chrome.exe","title":"excluded"}),
            ),
            ("activity", json!({"active":false})),
            ("afkstatus", json!({"status":"not-afk"})),
        ] {
            assert!(valid_data(kind, data.as_object().unwrap()));
        }
        for (kind, data) in [
            (
                "currentwindow",
                json!({"app":"chrome.exe","title":"private"}),
            ),
            ("currentwindow", json!({"app":"chrome.exe","title":""})),
            (
                "currentwindow",
                json!({"app":"code.exe","title":"excluded"}),
            ),
            ("currentwindow", json!({"app":"code.exe","url":""})),
            ("currentwindow", json!({"app":"code.exe","title":null})),
            (
                "currentwindow",
                json!({"app":"https://example.invalid/a.exe"}),
            ),
            ("activity", json!({"active":true,"title":"private"})),
            ("activity", json!({"active":"true"})),
            (
                "afkstatus",
                json!({"status":"afk","extra":{"url":"private"}}),
            ),
            ("afkstatus", json!({"active":true})),
            ("other", json!({"status":"afk"})),
        ] {
            assert!(
                !valid_data(kind, data.as_object().unwrap()),
                "{kind}: {data}"
            );
        }
        assert!(!valid_bucket("activity", "aw-watcher-afk", &Map::new()));
        assert!(!valid_bucket(
            "activity",
            "aw-watcher-activity",
            json!({"url":"private"}).as_object().unwrap()
        ));
    }

    #[test]
    fn native_input_preserves_standard_behavior_for_duplicate_fields() {
        let payload = r#"{"request_id":"r","events":[{"timestamp":"2026-01-01T00:00:00Z","data":{"app":"code.exe","title":"private","title":""}}]}"#;
        assert_eq!(
            serde_json::from_str::<crate::InsertRequest>(payload).is_err(),
            crate::research_edition()
        );
    }

    fn bucket(client: &str, kind: &str, id: &str, data: Value) -> Value {
        json!({
            "id": format!("{client}_local"), "client": client, "type": kind,
            "hostname": "!local", "data": {}, "created": null, "last_updated": null,
            "metadata": {"start": "2026-01-01T00:00:00Z", "end": "2026-01-01T00:00:01.000000001Z"},
            "events": [{
                "id": id, "timestamp": "2026-01-01T00:00:00Z",
                "duration": 1.000000001, "duration_ns": "1000000001", "data": data
            }]
        })
    }

    fn window() -> Value {
        bucket(
            "aw-watcher-window",
            "currentwindow",
            "9007199254740993",
            json!({"app": "private.exe", "title": ""}),
        )
    }

    fn export(buckets: Vec<Value>) -> Result<Value, ()> {
        let mut input = json!({"buckets": {}});
        for bucket in buckets {
            let key = bucket["id"].as_str().unwrap().to_owned();
            input["buckets"][key] = bucket;
        }
        let bytes = sanitize(serde_json::to_vec(&input).unwrap())?;
        Ok(serde_json::from_slice(&bytes).unwrap())
    }

    #[test]
    fn archive_keeps_aliases_and_rejects_invalid_tail_and_source_collision() {
        let mut policy = ArchivePolicy::default();
        let mut apply = |name: &str, app: &str| {
            let mut item = window();
            item["id"] = json!(name);
            item["events"][0]["data"]["app"] = json!(app);
            let bytes = serde_json::to_vec(&json!({"buckets":{(name):item}})).unwrap();
            sanitize_part(bytes, &BTreeSet::new(), &mut policy)
        };
        let first = apply("a", "first.exe").unwrap();
        let second = apply("a", "second.exe").unwrap();
        assert_ne!(first, second);
        assert_eq!(second, apply("a", "second.exe").unwrap());
        assert!(apply("a", "invalid").is_err());
        assert!(apply("b", "first.exe").is_err());
    }

    #[test]
    fn accepts_the_excluded_label_without_raw_titles() {
        let mut bucket = window();
        bucket["events"][0]["data"]["title"] = json!("excluded");
        assert!(export(vec![bucket.clone()]).is_err());
        bucket["events"][0]["data"]["app"] = json!("chrome.exe");
        let value = export(vec![bucket]).unwrap();
        assert_eq!(
            value["buckets"]["aw-watcher-window_research-participant"]["events"][0]["data"]
                ["title"],
            "excluded"
        );
    }

    #[test]
    fn sanitizes_native_windows_buckets_and_preserves_exact_times() {
        let mut window = window();
        window["id"] = json!("private-prefix_workstation");
        window["hostname"] = json!("workstation");
        let output = export(vec![
            window,
            bucket(
                "aw-watcher-afk",
                "afkstatus",
                "2",
                json!({"status": "not-afk"}),
            ),
            bucket(
                "aw-watcher-activity",
                "activity",
                "3",
                json!({"active": false}),
            ),
        ])
        .unwrap();
        let buckets = &output["buckets"];
        assert_eq!(buckets.as_object().unwrap().len(), 3);
        for (client, data) in [
            ("aw-watcher-window", json!({"app": "app-1.exe"})),
            ("aw-watcher-afk", json!({"status": "not-afk"})),
            ("aw-watcher-activity", json!({"active": false})),
        ] {
            let key = format!("{client}_{HOST}");
            let bucket = &buckets[&key];
            assert_eq!(bucket["id"], key);
            assert_eq!(bucket["hostname"], HOST);
            let event = &bucket["events"][0];
            assert!(event.get("id").is_none());
            assert_eq!(event["data"], data);
            assert_eq!(event["timestamp"], "2026-01-01T00:00:00Z");
            assert_eq!(event["duration_ns"], "1000000001");
        }
        let text = output.to_string();
        for raw in [
            "private",
            "workstation",
            "9007199254740993",
            "title",
            "local",
        ] {
            assert!(!text.contains(raw));
        }
    }

    #[test]
    fn groups_apps_within_one_export() {
        let mut bucket = window();
        for (id, app) in [("2", "other.exe"), ("3", "private.exe")] {
            let mut event = bucket["events"][0].clone();
            event["id"] = json!(id);
            event["data"] = json!({"app": app});
            bucket["events"].as_array_mut().unwrap().push(event);
        }
        let output = export(vec![bucket]).unwrap();
        let events = &output["buckets"]["aw-watcher-window_research-participant"]["events"];
        assert_eq!(events[0]["data"], events[2]["data"]);
        assert_ne!(events[0]["data"], events[1]["data"]);
    }

    #[test]
    fn rejects_unknown_data_and_unfiltered_windows_atomically() {
        for data in [
            json!({"app": "code.exe", "title": "document"}),
            json!({"app": "chrome.exe"}),
            json!({"app": "chrome.exe", "title": ""}),
            json!({"app": "Chrome.exe", "title": "excluded"}),
            json!({"app": "code.exe", "title": null}),
            json!({"app": "code.exe", "url": ""}),
            json!({"app": "code.exe", "extra": {"url": "private"}}),
            json!({"app": "https://example.invalid/a.exe"}),
            json!({"app": "C:\\private.exe"}),
            json!({"app": false}),
            json!({"status": "afk"}),
        ] {
            let mut invalid = window();
            invalid["events"][0]["data"] = data;
            let valid = bucket("aw-watcher-afk", "afkstatus", "1", json!({"status": "afk"}));
            assert!(export(vec![valid, invalid]).is_err());
        }
        for (client, kind, data) in [
            ("aw-watcher-afk", "afkstatus", json!({"status": "unknown"})),
            (
                "aw-watcher-afk",
                "afkstatus",
                json!({"status": "afk", "url": "private"}),
            ),
            ("aw-watcher-activity", "activity", json!({"active": "true"})),
            (
                "aw-watcher-activity",
                "activity",
                json!({"active": true, "title": ""}),
            ),
        ] {
            assert!(export(vec![bucket(client, kind, "1", data)]).is_err());
        }
    }

    #[test]
    fn rejects_unknown_fields_and_invalid_native_values() {
        for (path, value) in [
            ("/client", json!("untrusted")),
            ("/type", json!("unknown")),
            ("/data", json!({"note": "private"})),
            ("/metadata", json!({"url": "private"})),
            ("/metadata", json!([null, null])),
            ("/created", json!("private")),
            ("/events/0/id", json!("private")),
            ("/events/0/duration_ns", json!("0001")),
            ("/events/0/duration", json!(5)),
            ("/events/0/timestamp", json!("private")),
        ] {
            let mut input = window();
            *input.pointer_mut(path).unwrap() = value;
            assert!(export(vec![input]).is_err(), "{path}");
        }
        for path in ["", "/events/0"] {
            let mut input = window();
            input.pointer_mut(path).unwrap()["extra"] = json!("private");
            assert!(export(vec![input]).is_err());
        }
        assert!(sanitize(br#"{"buckets":{},"extra":false}"#.to_vec()).is_err());
        assert!(sanitize(b"[{}]".to_vec()).is_err());
        assert!(sanitize(vec![b' '; MAX_BYTES + 1]).is_err());
    }

    #[test]
    fn rejects_identity_mismatches_collisions_and_duplicate_keys() {
        let afk = bucket(
            "aw-watcher-afk",
            "afkstatus",
            "9007199254740993",
            json!({"status":"afk"}),
        );
        assert!(export(vec![window(), afk]).is_err());
        let mut second = window();
        second["id"] = json!("aw-watcher-window_other");
        second["hostname"] = json!("other");
        second["events"][0]["id"] = json!("2");
        assert!(export(vec![window(), second]).is_err());
        let mismatched = json!({"buckets": {"other": window()}});
        assert!(sanitize(mismatched.to_string().into_bytes()).is_err());
        let bucket = window();
        let pair = format!(r#""aw-watcher-window_local":{bucket}"#);
        let duplicate = format!(r#"{{"buckets":{{{pair},{pair}}}}}"#);
        assert!(sanitize(duplicate.into_bytes()).is_err());
        let duplicate = format!(r#"{{"buckets":{{{pair}}}}}"#)
            .replace(r#""title":"""#, r#""title":"private","title":"""#);
        assert!(sanitize(duplicate.into_bytes()).is_err());
    }
}
