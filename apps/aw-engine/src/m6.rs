//! Profile-bound контракт M6. Настройки и их receipts фиксируются Datastore.

use std::collections::HashSet;
use std::iter::Peekable;
use std::str::Chars;
use std::sync::Mutex;

use aw_datastore::{Datastore, DatastoreError, DurableSettingReceipt};
use axum::extract::rejection::{JsonRejection, PathRejection};
use axum::extract::{DefaultBodyLimit, Path, State};
use axum::http::StatusCode;
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::{json, Value};

use super::{
    datastore_call, fingerprint, map_json_rejection, require_durable, valid_key, valid_profile_id,
    ApiError, AppState, API_VERSION,
};

const MAX_BODY_BYTES: usize = 256 * 1024;
const MAX_STORED_BYTES: usize = MAX_BODY_BYTES;

// Внутри spawn_blocking: отмена HTTP-запроса не освобождает lock, пока
// операция с Datastore не завершится. Один lock покрывает все M6-ресурсы.
static SETTINGS_LOCK: Mutex<()> = Mutex::new(());

pub(super) fn m6_routes(prefix: &str) -> Router<AppState> {
    Router::new()
        .route(&format!("{prefix}/m6/capabilities"), get(capabilities))
        .route(
            &format!("{prefix}/m6/settings/{{resource}}"),
            get(read_setting)
                .post(write_setting)
                .layer(DefaultBodyLimit::max(MAX_BODY_BYTES)),
        )
        .route(
            &format!("{prefix}/m6/settings/{{resource}}/receipts/{{request_id}}"),
            get(read_receipt),
        )
        .route(
            &format!("{prefix}/m6/actions/{{action}}"),
            post(unsupported_action),
        )
}

#[derive(Clone, Copy)]
enum Resource {
    Categories,
    Views,
    Alerts,
    Preferences,
    Privacy,
}

impl Resource {
    const ALL: [Self; 5] = [
        Self::Categories,
        Self::Views,
        Self::Alerts,
        Self::Preferences,
        Self::Privacy,
    ];

    fn resolve(name: &str) -> Result<Self, ApiError> {
        Self::ALL
            .into_iter()
            .find(|resource| resource.name() == name)
            .ok_or_else(ApiError::not_found)
    }

    const fn name(self) -> &'static str {
        match self {
            Self::Categories => "categories",
            Self::Views => "views",
            Self::Alerts => "alerts",
            Self::Preferences => "preferences",
            Self::Privacy => "privacy",
        }
    }

    const fn storage_key(self) -> &'static str {
        match self {
            Self::Categories => "settings.m6.categories",
            Self::Views => "settings.m6.views",
            Self::Alerts => "settings.m6.alerts",
            Self::Preferences => "settings.m6.preferences",
            Self::Privacy => "settings.m6.privacy",
        }
    }

    fn default_value(self) -> Value {
        match self {
            Self::Categories => json!({"sets": [], "active_set_ids": []}),
            Self::Views | Self::Alerts | Self::Privacy => json!([]),
            Self::Preferences => json!({
                "locale": "ru-RU", "startOfDay": "00:00", "startOfWeek": 1, "hostOrder": []
            }),
        }
    }

    fn normalize(self, value: Value) -> Result<Value, ()> {
        match self {
            Self::Categories => normalize::<CategoryConfig>(value, CategoryConfig::valid),
            Self::Views => normalize::<Vec<SavedView>>(value, |views| {
                views.len() <= 100
                    && unique(views.iter().map(|view| view.id.as_str()))
                    && views.iter().all(SavedView::valid)
            }),
            Self::Alerts => normalize::<Vec<AlertGoal>>(value, |goals| {
                goals.len() <= 100
                    && unique(goals.iter().map(|goal| goal.id.as_str()))
                    && goals.iter().all(AlertGoal::valid)
            }),
            Self::Preferences => normalize::<Preferences>(value, Preferences::valid),
            Self::Privacy => {
                if !privacy_patterns_supported(&value) {
                    return Err(());
                }
                Datastore::validate_m6_privacy_rules(&value).map_err(|_| ())
            }
        }
    }
}

// Контракт WebUI принимает общий синтаксис JS/Rust; окончательную проверку
// паттерна выполняет Datastore тем же regex-движком, что фильтрует события.
fn privacy_patterns_supported(value: &Value) -> bool {
    value.as_array().is_some_and(|rules| {
        rules.len() <= 100
            && rules.iter().all(|rule| {
                rule.get("pattern")
                    .and_then(Value::as_str)
                    .is_some_and(valid_pattern)
            })
    })
}

fn normalize<T: DeserializeOwned + Serialize>(
    value: Value,
    valid: impl FnOnce(&T) -> bool,
) -> Result<Value, ()> {
    let value: T = serde_json::from_value(value).map_err(|_| ())?;
    if !valid(&value) {
        return Err(());
    }
    serde_json::to_value(value).map_err(|_| ())
}

fn bounded(value: &str, max: usize) -> bool {
    value.encode_utf16().count() <= max
}

fn short(value: &str, max: usize) -> bool {
    !value
        .trim_matches(|ch: char| ch.is_whitespace() || ch == '\u{feff}')
        .is_empty()
        && bounded(value, max)
}

fn unique<'a>(values: impl IntoIterator<Item = &'a str>) -> bool {
    let mut seen = HashSet::new();
    values.into_iter().all(|value| seen.insert(value))
}

// Для optional полей null не является допустимым значением.
fn present<'de, D: serde::Deserializer<'de>, T: Deserialize<'de>>(
    deserializer: D,
) -> Result<Option<T>, D::Error> {
    T::deserialize(deserializer).map(Some)
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct CategoryConfig {
    sets: Vec<CategorySet>,
    active_set_ids: Vec<String>,
}

impl CategoryConfig {
    fn valid(&self) -> bool {
        if self.sets.len() > 100
            || self.active_set_ids.len() > self.sets.len()
            || !unique(self.sets.iter().map(|set| set.id.as_str()))
            || !unique(self.active_set_ids.iter().map(String::as_str))
        {
            return false;
        }
        self.sets.iter().all(CategorySet::valid)
            && self
                .active_set_ids
                .iter()
                .all(|id| self.sets.iter().any(|set| &set.id == id))
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct CategorySet {
    id: String,
    name: String,
    categories: Vec<CategoryRule>,
}

impl CategorySet {
    fn valid(&self) -> bool {
        short(&self.id, 200)
            && short(&self.name, 200)
            && self.categories.len() <= 1000
            && self.categories.iter().all(CategoryRule::valid)
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct CategoryRule {
    name: Vec<String>,
    rule: Rule,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    color: Option<String>,
}

impl CategoryRule {
    fn valid(&self) -> bool {
        !self.name.is_empty()
            && self.name.len() <= 10
            && self.name.iter().all(|part| short(part, 200))
            && self.color.as_deref().is_none_or(|color| short(color, 200))
            && match &self.rule {
                Rule::None => true,
                Rule::Regex { regex, .. } => valid_pattern(regex),
            }
    }
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "type", rename_all = "lowercase", deny_unknown_fields)]
enum Rule {
    None,
    Regex {
        regex: String,
        #[serde(
            default,
            deserialize_with = "present",
            skip_serializing_if = "Option::is_none"
        )]
        ignore_case: Option<bool>,
    },
}

// Без отдельного regex-движка принимаем ограниченный общий синтаксис JS/Rust:
// литералы, обычные/незахватывающие группы, классы, якоря, альтернативы и
// квантификаторы. Не исполняем шаблон и не передаём его в query DSL.
fn valid_pattern(pattern: &str) -> bool {
    if !short(pattern, 500) || pattern == "(?i)" || pattern.chars().any(char::is_control) {
        return false;
    }
    let mut chars = pattern
        .strip_prefix("(?i)")
        .unwrap_or(pattern)
        .chars()
        .peekable();
    let mut groups = 0usize;
    let mut quantifiable = false;
    let mut lazy = false;
    while let Some(ch) = chars.next() {
        match ch {
            '*' | '+' | '?' if quantifiable => {
                quantifiable = false;
                lazy = true;
                continue;
            }
            '?' if lazy => {
                lazy = false;
                continue;
            }
            '{' if quantifiable && valid_repeat(&mut chars) => {
                quantifiable = false;
                lazy = true;
                continue;
            }
            '*' | '+' | '?' | '{' | '}' | ']' => return false,
            '(' => {
                if chars.next_if_eq(&'?').is_some() && chars.next() != Some(':') {
                    return false;
                }
                groups += 1;
                quantifiable = false;
            }
            ')' => {
                if groups == 0 {
                    return false;
                }
                groups -= 1;
                quantifiable = true;
            }
            '|' | '^' | '$' => quantifiable = false,
            '[' => {
                if !valid_class(&mut chars) {
                    return false;
                }
                quantifiable = true;
            }
            '\\' => match chars.next() {
                Some('b' | 'B') => quantifiable = false,
                Some(escaped) if regex_escape(escaped, false).is_some() => quantifiable = true,
                _ => return false,
            },
            _ => quantifiable = true,
        }
        lazy = false;
    }
    groups == 0
}

fn repeat_number(chars: &mut Peekable<Chars<'_>>) -> Option<u32> {
    let mut value = chars.next_if(|ch| ch.is_ascii_digit())?.to_digit(10)?;
    while let Some(digit) = chars.next_if(|ch| ch.is_ascii_digit()) {
        value = value.checked_mul(10)?.checked_add(digit.to_digit(10)?)?;
        if value > 10_000 {
            return None;
        }
    }
    Some(value)
}

fn valid_repeat(chars: &mut Peekable<Chars<'_>>) -> bool {
    let Some(min) = repeat_number(chars) else {
        return false;
    };
    if chars.next_if_eq(&',').is_some() && chars.peek() != Some(&'}') {
        if repeat_number(chars).is_none_or(|max| max < min) {
            return false;
        }
    }
    chars.next() == Some('}')
}

// Some(None) — класс символов, Some(Some(ch)) — одиночный символ.
fn regex_escape(ch: char, in_class: bool) -> Option<Option<char>> {
    match ch {
        'd' | 'D' | 's' | 'S' | 'w' | 'W' => Some(None),
        'n' => Some(Some('\n')),
        'r' => Some(Some('\r')),
        't' => Some(Some('\t')),
        'f' => Some(Some('\u{000c}')),
        'v' => Some(Some('\u{000b}')),
        'b' if in_class => Some(Some('\u{0008}')),
        '-' if in_class => Some(Some(ch)),
        '^' | '$' | '\\' | '.' | '*' | '+' | '?' | '(' | ')' | '[' | ']' | '{' | '}' | '|'
        | '/' => Some(Some(ch)),
        _ => None,
    }
}

fn class_atom(ch: char, chars: &mut Peekable<Chars<'_>>) -> Option<Option<char>> {
    match ch {
        '\\' => regex_escape(chars.next()?, true),
        '[' | ']' => None,
        _ => Some(Some(ch)),
    }
}

fn valid_class(chars: &mut Peekable<Chars<'_>>) -> bool {
    chars.next_if_eq(&'^');
    while let Some(ch) = chars.next() {
        if ch == ']' {
            return true;
        }
        let Some(start) = class_atom(ch, chars) else {
            return false;
        };
        if chars.next_if_eq(&'-').is_some() {
            let Some(end) = chars.next() else {
                return false;
            };
            if end == ']' {
                return true;
            }
            let Some(Some(end)) = class_atom(end, chars) else {
                return false;
            };
            if start.is_none_or(|start| start > end) {
                return false;
            }
        }
    }
    false
}

#[derive(Clone, Copy, PartialEq, Eq, Hash, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum ViewWidget {
    Categories,
    Apps,
    Titles,
    Events,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct SavedView {
    id: String,
    name: String,
    widgets: Vec<ViewWidget>,
    filters: ViewFilters,
}

impl SavedView {
    fn valid(&self) -> bool {
        !self.id.is_empty()
            && self.id.len() <= 200
            && self
                .id
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
            && !matches!(self.id.as_str(), "default" | "summary")
            && short(&self.name, 200)
            && !self.widgets.is_empty()
            && self.widgets.len() <= 4
            && self.widgets.iter().collect::<HashSet<_>>().len() == self.widgets.len()
            && bounded(&self.filters.search, 200)
            && bounded(&self.filters.category, 200)
    }
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct ViewFilters {
    search: String,
    category: String,
    exclude_afk: bool,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct AlertGoal {
    id: String,
    name: String,
    category: String,
    seconds: f64,
}

impl AlertGoal {
    fn valid(&self) -> bool {
        short(&self.id, 200)
            && short(&self.name, 200)
            && short(&self.category, 200)
            && self.seconds.is_finite()
            && self.seconds > 0.0
            && self.seconds <= 86400.0 * 31.0
    }
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Preferences {
    locale: String,
    start_of_day: String,
    start_of_week: u8,
    host_order: Vec<String>,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    category_builder_ignored_words: Option<Vec<String>>,
}

impl Preferences {
    fn valid(&self) -> bool {
        let time = self.start_of_day.as_bytes();
        let valid_time = time.len() == 5
            && time[2] == b':'
            && time[0..2].iter().all(u8::is_ascii_digit)
            && time[3..5].iter().all(u8::is_ascii_digit)
            && (time[0] - b'0') * 10 + time[1] - b'0' < 24
            && (time[3] - b'0') * 10 + time[4] - b'0' < 60;
        short(&self.locale, 32)
            && valid_time
            && self.start_of_week <= 6
            && self.host_order.len() <= 100
            && self.host_order.iter().all(|host| short(host, 256))
            && unique(self.host_order.iter().map(String::as_str))
            && self
                .category_builder_ignored_words
                .as_ref()
                .is_none_or(|words| {
                    words.len() <= 1000
                        && unique(words.iter().map(String::as_str))
                        && words.iter().all(|word| {
                            (2..=64).contains(&word.encode_utf16().count())
                                && !word.chars().any(|ch| {
                                    ch.is_control() || ch.is_whitespace() || ch == '\u{feff}'
                                })
                        })
                })
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct StoredSetting {
    revision: String,
    value: Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct WriteRequest {
    request_id: String,
    expected_revision: String,
    value: Value,
}

fn revision(value: &str) -> Option<u64> {
    if value.len() > 20 {
        return None;
    }
    let number = value.parse::<u64>().ok()?;
    (number.to_string() == value).then_some(number)
}

fn profile_id(state: &AppState) -> Result<&str, ApiError> {
    require_durable(state)?;
    state
        .profile_id
        .as_deref()
        .filter(|id| valid_profile_id(id))
        .ok_or_else(ApiError::datastore_unavailable)
}

async fn capabilities(State(state): State<AppState>) -> Result<Json<Value>, ApiError> {
    let profile_id = profile_id(&state)?.to_owned();
    // У повреждённой или ещё не мигрированной legacy-политики capability
    // отсутствует. Никаких записей при проверке capabilities.
    let privacy_available = datastore_call(&state, |datastore| {
        let _lock = settings_lock()?;
        Ok(load_setting(datastore, Resource::Privacy).is_ok())
    })
    .await
    .unwrap_or(false);
    let capabilities: Vec<_> = Resource::ALL
        .into_iter()
        .filter(|resource| !matches!(resource, Resource::Privacy) || privacy_available)
        .map(Resource::name)
        .collect();
    let mut result = json!({
        "api_version": API_VERSION, "mode": state.mode.as_str(), "profile_id": profile_id,
        "contract_version": 1, "capabilities": capabilities,
    });
    if privacy_available {
        result["privacy_scope"] = json!({
            "stage": "server_after_receive_before_storage",
            "retroactive": false,
            "replaces_consent": false,
            "replaces_agent_policy": false,
        });
    }
    Ok(Json(result))
}

// Fail-closed: ни один неподключённый action не получает durable receipt.
async fn unsupported_action(State(state): State<AppState>) -> Result<Json<Value>, ApiError> {
    profile_id(&state)?;
    Err(ApiError::not_found())
}

fn load_setting(
    datastore: &Datastore,
    resource: Resource,
) -> Result<StoredSetting, DatastoreError> {
    if matches!(resource, Resource::Privacy) {
        return load_privacy_setting(datastore);
    }
    let raw = match datastore.get_key_value(resource.storage_key()) {
        Ok(raw) => raw,
        Err(DatastoreError::NoSuchKey(_)) => {
            return Ok(StoredSetting {
                revision: "0".into(),
                value: resource.default_value(),
            })
        }
        Err(error) => return Err(error),
    };
    let corrupt = || DatastoreError::InternalError("Invalid stored M6 setting".into());
    if raw.len() > MAX_STORED_BYTES {
        return Err(corrupt());
    }
    let mut stored: StoredSetting = serde_json::from_str(&raw).map_err(|_| corrupt())?;
    if revision(&stored.revision).is_none_or(|number| number == 0) {
        return Err(corrupt());
    }
    stored.value = resource.normalize(stored.value).map_err(|_| corrupt())?;
    Ok(stored)
}

fn load_privacy_setting(datastore: &Datastore) -> Result<StoredSetting, DatastoreError> {
    let raw = datastore.get_m6_privacy_snapshot()?;
    let corrupt = || DatastoreError::InternalError("Privacy policy integrity check failed".into());
    if raw.len() > MAX_STORED_BYTES {
        return Err(corrupt());
    }
    let stored: StoredSetting = serde_json::from_str(&raw).map_err(|_| corrupt())?;
    if revision(&stored.revision).is_none() || !privacy_patterns_supported(&stored.value) {
        return Err(corrupt());
    }
    Ok(stored)
}

fn settings_lock() -> Result<std::sync::MutexGuard<'static, ()>, DatastoreError> {
    SETTINGS_LOCK
        .lock()
        .map_err(|_| DatastoreError::InternalError("M6 setting lock poisoned".into()))
}

async fn read_setting(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Json<Value>, ApiError> {
    let profile_id = profile_id(&state)?.to_owned();
    let Path(name) = path.map_err(|_| ApiError::bad_request())?;
    let resource = Resource::resolve(&name)?;
    let stored = datastore_call(&state, move |datastore| {
        let _lock = settings_lock()?;
        load_setting(datastore, resource)
    })
    .await?;
    Ok(Json(json!({
        "api_version": API_VERSION, "mode": state.mode.as_str(), "profile_id": profile_id,
        "resource": resource.name(), "revision": stored.revision, "value": stored.value,
    })))
}

fn revision_conflict() -> ApiError {
    ApiError::new(
        StatusCode::CONFLICT,
        "revision_conflict",
        "The setting revision changed",
    )
}

async fn write_setting(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    payload: Result<Json<WriteRequest>, JsonRejection>,
) -> Result<Json<Value>, ApiError> {
    let profile_id = profile_id(&state)?.to_owned();
    let Path(name) = path.map_err(|_| ApiError::bad_request())?;
    let resource = Resource::resolve(&name)?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&request.request_id, 64) {
        return Err(ApiError::bad_request());
    }
    let expected = revision(&request.expected_revision).ok_or_else(ApiError::bad_request)?;
    let next = expected.checked_add(1).ok_or_else(revision_conflict)?;
    let value = resource
        .normalize(request.value)
        .map_err(|_| ApiError::bad_request())?;
    let hash = fingerprint(
        "m6-setting-v1",
        &(
            &profile_id,
            resource.name(),
            &request.expected_revision,
            &value,
        ),
    )?;
    let encoded = serde_json::to_string(&StoredSetting {
        revision: next.to_string(),
        value,
    })
    .map_err(|_| ApiError::bad_request())?;
    if encoded.len() > MAX_STORED_BYTES {
        return Err(ApiError::payload_too_large());
    }

    let request_id = request.request_id;
    let durable_id = request_id.clone();
    let receipt = datastore_call(&state, move |datastore| {
        let _lock = settings_lock()?;
        write_locked(
            datastore,
            resource,
            &durable_id,
            &hash,
            &request.expected_revision,
            encoded,
        )
    })
    .await?
    .ok_or_else(revision_conflict)?;

    receipt_response(&state, resource, &request_id, receipt)
}

async fn read_receipt(
    State(state): State<AppState>,
    path: Result<Path<(String, String)>, PathRejection>,
) -> Result<Json<Value>, ApiError> {
    profile_id(&state)?;
    let Path((name, request_id)) = path.map_err(|_| ApiError::bad_request())?;
    let resource = Resource::resolve(&name)?;
    if !valid_key(&request_id, 64) {
        return Err(ApiError::bad_request());
    }
    let durable_id = request_id.clone();
    let receipt = datastore_call(&state, move |datastore| {
        datastore.get_durable_setting_receipt(resource.storage_key(), &durable_id)
    })
    .await?;
    receipt_response(&state, resource, &request_id, receipt)
}

fn receipt_response(
    state: &AppState,
    resource: Resource,
    request_id: &str,
    receipt: DurableSettingReceipt,
) -> Result<Json<Value>, ApiError> {
    let profile_id = profile_id(state)?;
    if !receipt.exists || receipt.key != resource.storage_key() || receipt.request_id != request_id
    {
        return Err(ApiError::internal_error());
    }
    Ok(Json(json!({
        "api_version": API_VERSION, "mode": state.mode.as_str(), "profile_id": profile_id,
        "durable": true, "receipt": {"request_id": receipt.request_id, "resource": resource.name()},
    })))
}

fn write_locked(
    datastore: &Datastore,
    resource: Resource,
    request_id: &str,
    hash: &str,
    expected: &str,
    encoded: String,
) -> Result<Option<DurableSettingReceipt>, DatastoreError> {
    let key = resource.storage_key();
    // Receipt проверяется до CAS, поэтому повтор успешно завершённой операции
    // работает даже после записи следующей ревизии. Datastore проверяет hash
    // и возвращает прежний receipt, не меняя значение и ревизию.
    match datastore.get_durable_setting_receipt(key, request_id) {
        Ok(_) => {}
        Err(DatastoreError::NoSuchKey(_)) => {
            if load_setting(datastore, resource)?.revision != expected {
                return Ok(None);
            }
        }
        Err(error) => return Err(error),
    }
    // Запись значения и receipt проходит через одну durable транзакцию.
    datastore
        .durable_setting_write(key, request_id, hash, Some(encoded))
        .map(Some)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_resources_match_schema() {
        for resource in Resource::ALL {
            assert!(resource.normalize(resource.default_value()).is_ok());
        }
        assert!(Resource::resolve("privacy").is_ok());
    }

    #[test]
    fn rejects_invalid_and_duplicate_values() {
        assert!(Resource::Categories
            .normalize(json!({"sets": [], "active_set_ids": ["missing"]}))
            .is_err());
        assert!(Resource::Views.normalize(json!([{"id":"summary","name":"test","widgets":["apps"],"filters":{"search":"","category":"","excludeAfk":true}}])).is_err());
        assert!(Resource::Alerts
            .normalize(json!([{"id":"a","name":"goal","category":"x","seconds":0}]))
            .is_err());
        assert!(Resource::Preferences
            .normalize(
                json!({"locale":"ru-RU","startOfDay":"24:00","startOfWeek":1,"hostOrder":[]})
            )
            .is_err());
        assert!(Resource::Preferences
            .normalize(
                json!({"locale":"ru-RU","startOfDay":"00:00","startOfWeek":1,"hostOrder":["a","a"]})
            )
            .is_err());
    }

    #[test]
    fn ignored_words_preserve_old_preferences_and_validate_utf16() {
        let resource = Resource::Preferences;
        let old = resource.default_value();
        assert_eq!(resource.normalize(old.clone()).unwrap(), old);
        let mut value = old;
        for words in [json!([]), json!(["Код", "код", "C++", "𐐀".repeat(32)])] {
            value["categoryBuilderIgnoredWords"] = words;
            assert_eq!(resource.normalize(value.clone()).unwrap(), value);
        }
        for invalid in [
            Value::Null,
            json!("Код"),
            json!([42]),
            json!(["Код", "Код"]),
            json!(["a"]),
            json!(["два слова"]),
            json!(["a\0b"]),
            json!(["𐐀".repeat(33)]),
            json!((0..1001).map(|i| format!("w{i}")).collect::<Vec<_>>()),
        ] {
            value["categoryBuilderIgnoredWords"] = invalid;
            assert!(resource.normalize(value.clone()).is_err());
        }
    }

    #[test]
    fn bounded_regex_subset() {
        for pattern in [r"(?i)^(foo|bar)\.[a-z]+$", r"a{2,4}?", r"\w+", "Пример"] {
            assert!(valid_pattern(pattern), "{pattern}");
        }
        for pattern in ["(", "[z-a]", "a**", "a{4,2}", r"\q", "(?=a)"] {
            assert!(!valid_pattern(pattern), "{pattern}");
        }
    }

    #[test]
    fn revision_is_canonical_and_monotonic() {
        assert_eq!(revision("0"), Some(0));
        assert_eq!(revision("42"), Some(42));
        for invalid in ["", "00", "01", "+1", "-1", "1.0", "18446744073709551616"] {
            assert_eq!(revision(invalid), None);
        }
    }

    #[test]
    fn privacy_rejects_invalid_policy() {
        let valid = json!([{"enabled":true,"action":"redact","pattern":"^private","field":"title","replacement":"MASKED"}]);
        assert!(Resource::Privacy.normalize(valid.clone()).is_ok());
        for (field, invalid) in [
            ("field", json!("data..title")),
            ("pattern", json!("[z-a]")),
            ("replacement", json!("")),
            ("replacement", Value::Null),
            ("bucket_prefix", json!(" ")),
            ("enabled", json!("true")),
        ] {
            let mut draft = valid.clone();
            draft[0][field] = invalid;
            assert!(Resource::Privacy.normalize(draft).is_err());
        }
        let mut unknown = valid;
        unknown[0]["unknown"] = json!(true);
        assert!(Resource::Privacy.normalize(unknown).is_err());
    }

    fn privacy_test_event(title: &str) -> aw_models::Event {
        aw_models::Event {
            id: None,
            timestamp: chrono::Utc::now(),
            duration: chrono::Duration::seconds(1),
            data: serde_json::from_value(json!({"title": title})).unwrap(),
        }
    }

    #[tokio::test]
    async fn privacy_revision_receipt_mirror_filter_and_corruption() {
        use aw_datastore::DurableMutation;
        use aw_models::{Bucket, BucketMetadata};

        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("native");
        let resource = Resource::Privacy;
        let key = resource.storage_key();
        let bucket = "m6-privacy-test";
        let first = json!([
            {"enabled":true,"action":"drop","pattern":"^drop","field":"title"},
            {"enabled":true,"action":"redact","pattern":"^redact","field":"title","replacement":"MASKED"}
        ]);
        let mut second = first.clone();
        second[1]["replacement"] = json!("SECOND");
        let encode = |revision: &str, value: &Value| {
            serde_json::to_string(&json!({"revision": revision, "value": value})).unwrap()
        };

        let state = super::super::open_durable_profile(path.clone()).unwrap();
        let ds = &state.datastore;
        ds.create_bucket(&Bucket {
            bid: None,
            id: bucket.into(),
            _type: "currentwindow".into(),
            client: "test".into(),
            hostname: "!local".into(),
            created: None,
            data: Default::default(),
            metadata: BucketMetadata::default(),
            events: None,
            last_updated: None,
        })
        .unwrap();
        assert_eq!(load_setting(ds, resource).unwrap().revision, "0");
        let first_receipt = ds
            .durable_setting_write(
                key,
                "privacy-first",
                &"a".repeat(64),
                Some(encode("1", &first)),
            )
            .unwrap();
        assert!(first_receipt.exists);
        assert_eq!(load_setting(ds, resource).unwrap().value, first);
        assert_eq!(
            serde_json::from_str::<Value>(&ds.get_key_value("settings.privacy_filters").unwrap())
                .unwrap(),
            first
        );

        let receipt = ds
            .durable_write(
                bucket,
                "privacy-events",
                &"b".repeat(64),
                DurableMutation::Events(vec![
                    privacy_test_event("drop-event"),
                    privacy_test_event("redact-event"),
                    privacy_test_event("keep-event"),
                ]),
            )
            .unwrap();
        assert_eq!(receipt.event_ids.len(), 2);
        let heartbeat = ds
            .durable_write(
                bucket,
                "privacy-heartbeat",
                &"c".repeat(64),
                DurableMutation::Heartbeat(privacy_test_event("drop-heartbeat"), 1.0),
            )
            .unwrap();
        assert!(heartbeat.event_ids.is_empty());
        let events = ds.get_events_unclipped(bucket, None, None, None).unwrap();
        assert_eq!(events.len(), 2);
        assert!(events
            .iter()
            .any(|event| event.data.get("title") == Some(&json!("MASKED"))));
        assert!(events
            .iter()
            .any(|event| event.data.get("title") == Some(&json!("keep-event"))));
        assert!(matches!(
            ds.durable_setting_write(
                key,
                "privacy-stale",
                &"d".repeat(64),
                Some(encode("1", &second))
            ),
            Err(DatastoreError::InvalidEvent(_))
        ));
        assert!(ds
            .get_durable_setting_receipt(key, "privacy-stale")
            .is_err());
        assert!(ds.set_key_value("settings.privacy_filters", "[]").is_err());
        assert!(ds.delete_key_value(key).is_err());
        state.close().await.unwrap();
        drop(state);

        // Только временный тестовый профиль. Ошибка записи effective mirror
        // должна откатить также M6 revision и durable receipt.
        let conn = rusqlite::Connection::open(path.join("engine.sqlite3")).unwrap();
        conn.execute_batch("CREATE TRIGGER test_fail_privacy_mirror BEFORE INSERT ON key_value WHEN NEW.key = 'settings.privacy_filters' BEGIN SELECT RAISE(ABORT, 'test mirror failure'); END;").unwrap();
        drop(conn);
        let state = super::super::open_durable_profile(path.clone()).unwrap();
        let ds = &state.datastore;
        assert_eq!(load_setting(ds, resource).unwrap().revision, "1");
        assert!(ds
            .durable_setting_write(
                key,
                "privacy-second",
                &"e".repeat(64),
                Some(encode("2", &second))
            )
            .is_err());
        assert!(ds
            .get_durable_setting_receipt(key, "privacy-second")
            .is_err());
        assert_eq!(load_setting(ds, resource).unwrap().value, first);
        let receipt = ds
            .durable_write(
                bucket,
                "privacy-after-rollback",
                &"f".repeat(64),
                DurableMutation::Events(vec![privacy_test_event("redact-after-rollback")]),
            )
            .unwrap();
        assert_eq!(receipt.event_ids.len(), 1);
        assert!(ds
            .get_events_unclipped(bucket, None, None, None)
            .unwrap()
            .iter()
            .all(|event| event.data.get("title") != Some(&json!("SECOND"))));
        state.close().await.unwrap();
        drop(state);

        let conn = rusqlite::Connection::open(path.join("engine.sqlite3")).unwrap();
        conn.execute_batch("DROP TRIGGER test_fail_privacy_mirror;")
            .unwrap();
        drop(conn);
        let state = super::super::open_durable_profile(path.clone()).unwrap();
        let ds = &state.datastore;
        ds.durable_setting_write(
            key,
            "privacy-second",
            &"e".repeat(64),
            Some(encode("2", &second)),
        )
        .unwrap();
        let replay = ds
            .durable_setting_write(
                key,
                "privacy-first",
                &"a".repeat(64),
                Some(encode("1", &first)),
            )
            .unwrap();
        assert_eq!(replay.request_id, first_receipt.request_id);
        assert_eq!(load_setting(ds, resource).unwrap().revision, "2");
        assert_eq!(load_setting(ds, resource).unwrap().value, second);
        let receipt = ds
            .durable_write(
                bucket,
                "privacy-after-replay",
                &"1".repeat(64),
                DurableMutation::Events(vec![privacy_test_event("redact-after-replay")]),
            )
            .unwrap();
        assert_eq!(receipt.event_ids.len(), 1);
        assert!(ds
            .get_events_unclipped(bucket, None, None, None)
            .unwrap()
            .iter()
            .any(|event| event.data.get("title") == Some(&json!("SECOND"))));
        let count = ds.get_event_count(bucket, None, None).unwrap();
        state.close().await.unwrap();
        drop(state);

        // Повреждение durable mirror при остановленном worker должно привести
        // к отсутствию capability и drop-all после следующего открытия.
        let conn = rusqlite::Connection::open(path.join("engine.sqlite3")).unwrap();
        conn.execute(
            "UPDATE key_value SET value = '[]' WHERE key = 'settings.privacy_filters'",
            [],
        )
        .unwrap();
        drop(conn);
        let state = super::super::open_durable_profile(path).unwrap();
        let ds = &state.datastore;
        assert!(load_setting(ds, resource).is_err());
        let receipt = ds
            .durable_write(
                bucket,
                "privacy-corrupt-events",
                &"2".repeat(64),
                DurableMutation::Events(vec![privacy_test_event("ordinary-event")]),
            )
            .unwrap();
        assert!(receipt.event_ids.is_empty());
        let receipt = ds
            .durable_write(
                bucket,
                "privacy-corrupt-heartbeat",
                &"3".repeat(64),
                DurableMutation::Heartbeat(privacy_test_event("ordinary-heartbeat"), 1.0),
            )
            .unwrap();
        assert!(receipt.event_ids.is_empty());
        assert_eq!(ds.get_event_count(bucket, None, None).unwrap(), count);
        state.close().await.unwrap();
    }

    #[tokio::test]
    async fn stale_revision_and_replay_after_restart_preserve_latest_value() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("native");
        let resource = Resource::Preferences;
        let first = resource.default_value();
        let mut second = first.clone();
        second["locale"] = json!("en-US");
        second["categoryBuilderIgnoredWords"] = json!(["Код", "C++"]);
        let encode = |revision: &str, value: &Value| {
            serde_json::to_string(&json!({"revision": revision, "value": value})).unwrap()
        };
        let hash_first = "a".repeat(64);
        let hash_second = "b".repeat(64);
        let state = super::super::open_durable_profile(path.clone()).unwrap();
        {
            let _lock = settings_lock().unwrap();
            assert_eq!(
                load_setting(&state.datastore, resource).unwrap().revision,
                "0"
            );
            assert!(write_locked(
                &state.datastore,
                resource,
                "first",
                &hash_first,
                "0",
                encode("1", &first)
            )
            .unwrap()
            .is_some());
            assert!(write_locked(
                &state.datastore,
                resource,
                "stale",
                &hash_second,
                "0",
                encode("1", &second)
            )
            .unwrap()
            .is_none());
            assert!(write_locked(
                &state.datastore,
                resource,
                "second",
                &hash_second,
                "1",
                encode("2", &second)
            )
            .unwrap()
            .is_some());
        }
        state.close().await.unwrap();
        drop(state);

        let state = super::super::open_durable_profile(path).unwrap();
        {
            let _lock = settings_lock().unwrap();
            let replay = write_locked(
                &state.datastore,
                resource,
                "first",
                &hash_first,
                "0",
                encode("1", &first),
            )
            .unwrap()
            .unwrap();
            assert_eq!(replay.request_id, "first");
            assert!(matches!(
                write_locked(
                    &state.datastore,
                    resource,
                    "first",
                    &hash_second,
                    "0",
                    encode("1", &second)
                ),
                Err(DatastoreError::InvalidEvent(_))
            ));
            let stored = load_setting(&state.datastore, resource).unwrap();
            assert_eq!(stored.revision, "2");
            assert_eq!(stored.value, second);
        }
        state.close().await.unwrap();
    }
}
