use std::collections::{BTreeMap, VecDeque};
use std::fs::{File, OpenOptions};
use std::io;
use std::io::{Read, Write};
use std::path::PathBuf;
use std::str::FromStr;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use aw_datastore::{
    Datastore, DatastoreError, DurableMutation, DurableReceipt, DurableSettingReceipt, EventCursor,
};
use aw_models::{Bucket, BucketMetadata, Event, Info, Query};
use aw_query::datatype::DataType;
use aw_query::QueryError;
use axum::body::Body;
use axum::extract::rejection::{JsonRejection, PathRejection, QueryRejection};
use axum::extract::{Path, Query as QueryParams, Request, State};
use axum::http::header::{AUTHORIZATION, CONTENT_TYPE, HOST, ORIGIN, WWW_AUTHENTICATE};
use axum::http::uri::{Authority, Uri};
use axum::http::{HeaderValue, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tokio::sync::Semaphore;
use tokio::time::timeout;

mod m6;
mod research_export;
mod sync_replica;
mod v1_mutations;
#[cfg(feature = "embedded-webui")]
mod webui;
use v1_mutations::*;
mod profile_backup;
pub use profile_backup::{backup_native_profile, restore_native_profile};

const API_VERSION: &str = "v1";
const DATA_MODE: &str = "synthetic";
const MAX_REQUEST_BODY_BYTES: usize = 16 * 1024;
const MAX_WRITE_BODY_BYTES: usize = 256 * 1024;
const MAX_RESPONSE_BYTES: usize = 64 * 1024;
const MAX_EVENT_RESPONSE_BYTES: usize = 512 * 1024;
const MAX_EVENTS_PER_RESPONSE: u64 = 100;
const MAX_QUERY_PERIODS: usize = 8;
const MAX_QUERY_BYTES: usize = 4 * 1024;
const QUERY_BUDGET: Duration = Duration::from_millis(250);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(3);
const MAX_CONCURRENT_REQUESTS: usize = 16;
const MAX_DATASTORE_TASKS: usize = 4;
const PROFILE_MARKER: &str = "aw-engine-v1.profile";
const PROFILE_MARKER_CONTENT: &[u8] = b"aw-engine durable profile v1\n";
const PROFILE_DATABASE: &str = "engine.sqlite3";

/// Версия продукта, общая для CLI и HTTP info. При разработке без
/// релизных метаданных используется версия пакета Cargo.
pub fn product_version() -> &'static str {
    option_env!("AW_VERSION")
        .map(|version| version.strip_prefix('v').unwrap_or(version))
        .filter(|version| !version.is_empty())
        .unwrap_or(env!("CARGO_PKG_VERSION"))
}

pub fn research_edition() -> bool {
    product_version().ends_with("-research")
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DataMode {
    Synthetic,
    ReadOnly,
    Durable,
}

impl DataMode {
    const fn as_str(self) -> &'static str {
        match self {
            Self::Synthetic => DATA_MODE,
            Self::ReadOnly => "read_only",
            Self::Durable => "durable",
        }
    }
}

#[derive(Clone)]
pub struct AppState {
    archive_db: Option<PathBuf>,
    archives: Arc<v1_mutations::archive::Sessions>,
    datastore: Arc<Datastore>,
    mode: DataMode,
    profile_id: Option<Arc<str>>,
    request_slots: Arc<Semaphore>,
    datastore_slots: Arc<Semaphore>,
    _profile_lock: Option<Arc<File>>,
    diagnostics: Arc<Mutex<VecDeque<DiagnosticEntry>>>,
}

impl AppState {
    pub fn new(datastore: Datastore) -> Self {
        Self::with_mode(datastore, DataMode::Synthetic)
    }

    pub fn read_only(datastore: Datastore) -> Self {
        Self::with_mode(datastore, DataMode::ReadOnly)
    }

    fn with_mode(datastore: Datastore, mode: DataMode) -> Self {
        Self {
            archive_db: None,
            archives: Arc::default(),
            datastore: Arc::new(datastore),
            mode,
            profile_id: None,
            request_slots: Arc::new(Semaphore::new(MAX_CONCURRENT_REQUESTS)),
            datastore_slots: Arc::new(Semaphore::new(MAX_DATASTORE_TASKS)),
            _profile_lock: None,
            diagnostics: Arc::new(Mutex::new(VecDeque::new())),
        }
    }

    pub async fn close(&self) -> Result<(), tokio::task::JoinError> {
        let active = self.clone();
        tokio::task::spawn_blocking(move || {
            let state = active;
            state.datastore.close();
        })
        .await
    }
}

/// Открывает только отдельный управляемый каталог native v1. Путь к legacy
/// SQLite и произвольная существующая БД никогда не выбираются автоматически.
pub fn open_durable_profile(path: PathBuf) -> io::Result<AppState> {
    const MARKER: &str = PROFILE_MARKER;
    const CONTENT: &[u8] = PROFILE_MARKER_CONTENT;
    const DB: &str = PROFILE_DATABASE;
    if !path.is_absolute() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "AW_ENGINE_WRITE_DIR must be absolute",
        ));
    }
    std::fs::create_dir_all(&path)?;
    if !std::fs::symlink_metadata(&path)?.file_type().is_dir() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "Native profile must be a real directory",
        ));
    }
    let path = path.canonicalize()?;
    let marker_path = path.join(MARKER);
    let new_profile = !marker_path.exists();
    for entry in std::fs::read_dir(&path)? {
        let entry = entry?;
        let allowed = !new_profile
            && matches!(
                entry.file_name().to_str(),
                Some(
                    MARKER
                        | DB
                        | "engine.sqlite3-wal"
                        | "engine.sqlite3-shm"
                        | "engine.sqlite3-journal"
                )
            );
        if !allowed || !entry.file_type()?.is_file() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Native profile contains unexpected files",
            ));
        }
    }
    let mut marker = if new_profile {
        OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .open(&marker_path)?
    } else {
        OpenOptions::new()
            .read(true)
            .write(true)
            .open(&marker_path)?
    };
    marker.try_lock().map_err(io::Error::other)?;
    if new_profile {
        marker.write_all(CONTENT)?;
        marker.sync_all()?;
    } else {
        let mut content = Vec::new();
        (&mut marker).take(128).read_to_end(&mut content)?;
        if content != CONTENT {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Native profile marker is invalid",
            ));
        }
        // Never silently recreate a missing profile or adopt a legacy DB.
        if !path.join(DB).is_file() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Native profile database is missing",
            ));
        }
        let connection = rusqlite::Connection::open_with_flags(
            path.join(DB),
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .map_err(io::Error::other)?;
        let native: bool = connection.query_row("SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='aw_v1_receipts')", [], |row| row.get(0)).map_err(io::Error::other)?;
        if !native {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Native profile database has no receipt ledger",
            ));
        }
    }
    let db = path
        .join(DB)
        .to_str()
        .ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::InvalidInput,
                "Native profile must use a Unicode path",
            )
        })?
        .to_owned();
    let datastore = if research_edition() {
        Datastore::new_with_durable_policy(db, research_export::POLICY)
    } else {
        Datastore::new(db, false)
    };
    if datastore.initialize_durable().is_err() {
        datastore.close();
        return Err(io::Error::other(
            "Native durable datastore initialization failed",
        ));
    }
    let mut state = AppState::with_mode(datastore, DataMode::Durable);
    match load_profile_id(&state.datastore) {
        Ok(id) => state.profile_id = Some(Arc::from(id)),
        Err(error) => {
            state.datastore.close();
            return Err(error);
        }
    }
    state._profile_lock = Some(Arc::new(marker));
    state.archive_db = Some(path.join(DB));
    Ok(state)
}

const PROFILE_ID_KEY: &str = "internal.native.profile_id";
const PROFILE_ID_HEADER: &str = "x-aw-profile-id";
const PRODUCT_VERSION_HEADER: &str = "x-aw-product-version";
const PROFILE_BOUND_PREFIX: &str = "/api/v1/profile-bound";
const VERSION_BOUND_PREFIX: &str = "/api/v1/version-bound";

fn valid_profile_id(id: &str) -> bool {
    id.len() == 32
        && id
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

/// Идентификатор хранится в самом профиле и не зависит от пути или порта.
/// Инициализация происходит под эксклюзивной блокировкой профиля.
fn load_profile_id(datastore: &Datastore) -> io::Result<String> {
    let id = match datastore.get_key_value(PROFILE_ID_KEY) {
        Ok(id) => id,
        Err(DatastoreError::NoSuchKey(_)) => {
            let connection = rusqlite::Connection::open_in_memory().map_err(io::Error::other)?;
            let id: String = connection
                .query_row("SELECT lower(hex(randomblob(16)))", [], |row| row.get(0))
                .map_err(io::Error::other)?;
            datastore
                .set_key_value_and_commit(PROFILE_ID_KEY, &id)
                .map_err(|_| io::Error::other("Native profile identity could not be committed"))?;
            id
        }
        Err(_) => {
            return Err(io::Error::other(
                "Native profile identity could not be read",
            ))
        }
    };
    if !valid_profile_id(&id) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "Native profile identity is invalid",
        ));
    }
    Ok(id)
}

/// Создаёт изолированное хранилище только с фиксированными синтетическими данными.
/// `new_in_memory` не открывает profile path и не затрагивает существующую БД.
pub fn seed_synthetic_datastore() -> io::Result<Datastore> {
    let datastore = Datastore::new_in_memory(false);
    let first_at = DateTime::parse_from_rfc3339("2025-01-01T00:00:00Z")
        .map_err(io::Error::other)?
        .with_timezone(&Utc);

    let bucket = Bucket {
        bid: None,
        id: "aw-engine.synthetic".to_owned(),
        _type: "synthetic".to_owned(),
        client: "aw-engine".to_owned(),
        hostname: "synthetic".to_owned(),
        created: Some(first_at),
        data: serde_json::json!({ "mode": DATA_MODE, "source": "aw-engine" })
            .as_object()
            .cloned()
            .unwrap_or_default(),
        metadata: BucketMetadata::default(),
        events: None,
        last_updated: None,
    };

    if let Err(error) = datastore.create_bucket(&bucket) {
        datastore.close();
        return Err(io::Error::other(format!(
            "synthetic bucket setup failed: {error:?}"
        )));
    }

    let events = vec![
        Event::new(
            first_at,
            ChronoDuration::seconds(30),
            serde_json::json!({ "app": "synthetic-editor", "title": "Synthetic event one" })
                .as_object()
                .cloned()
                .unwrap_or_default(),
        ),
        Event::new(
            first_at + ChronoDuration::minutes(1),
            ChronoDuration::seconds(60),
            serde_json::json!({ "app": "synthetic-browser", "title": "Synthetic event two" })
                .as_object()
                .cloned()
                .unwrap_or_default(),
        ),
    ];

    if let Err(error) = datastore.insert_events("aw-engine.synthetic", &events) {
        datastore.close();
        return Err(io::Error::other(format!(
            "synthetic event setup failed: {error:?}"
        )));
    }

    Ok(datastore)
}

/// Открывает только уже существующую совместимую БД в immutable read-only режиме.
/// Конструктор datastore проверяет версию схемы и не выполняет миграции.
pub fn open_read_only_datastore(path: String) -> io::Result<Datastore> {
    let path = PathBuf::from(path);
    if !path.is_absolute() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "AW_ENGINE_DB_PATH must be an absolute path",
        ));
    }

    // The immutable SQLite reader ignores WAL frames and rollback journals.
    // Require a checkpointed, quiescent copy instead of serving stale history.
    for suffix in ["-wal", "-shm", "-journal"] {
        let mut sidecar = path.as_os_str().to_os_string();
        sidecar.push(suffix);
        match std::fs::symlink_metadata(PathBuf::from(sidecar)) {
            Ok(_) => {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "read-only datastore requires a quiescent checkpointed snapshot without SQLite sidecars",
                ));
            }
            Err(error) if error.kind() == io::ErrorKind::NotFound => (),
            Err(error) => return Err(error),
        }
    }
    let datastore = Datastore::open_read_only(path.to_string_lossy().into_owned())
        .map_err(|error| io::Error::other(format!("read-only datastore open failed: {error:?}")))?;
    // Opening the datastore starts an asynchronous worker. Verify readiness
    // before advertising a working engine to callers.
    if datastore.get_buckets().is_err() {
        datastore.close();
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "read-only datastore failed to initialize",
        ));
    }
    Ok(datastore)
}

/// Router v1 обслуживает встроенный WebUI при сборке с `embedded-webui`.
pub fn router(state: AppState, port: u16) -> Router {
    router_with_api_key(state, port, None)
}

/// Optional bearer authentication for local API clients; no key is logged.
pub fn router_with_api_key(state: AppState, port: u16, api_key: Option<&str>) -> Router {
    let app = Router::new()
        .route("/api/v1/health", get(health))
        .merge(common_api_routes("/api/v1"));
    // Отдельные маршруты гарантируют, что старый engine, не проверяющий
    // заголовок профиля, не примет отложенную мутацию нового клиента.
    let app = app
        .merge(bound_api_routes(PROFILE_BOUND_PREFIX))
        // A pre-version-pin Engine knows no version-bound route and cannot
        // execute a delayed desktop mutation on this distinct namespace.
        .merge(bound_api_routes(VERSION_BOUND_PREFIX));
    #[cfg(feature = "embedded-webui")]
    let app = app.fallback(webui::serve);
    #[cfg(not(feature = "embedded-webui"))]
    let app = app.fallback(not_found);
    app.method_not_allowed_fallback(method_not_allowed)
        .layer(axum::extract::DefaultBodyLimit::max(MAX_REQUEST_BODY_BYTES))
        .layer(middleware::from_fn_with_state(
            Arc::clone(&state.request_slots),
            request_limits,
        ))
        .layer(middleware::from_fn_with_state(
            state.profile_id.clone(),
            profile_guard,
        ))
        .layer(middleware::from_fn_with_state(
            SecurityPolicy {
                port,
                api_key_digest: api_key.map(|key| Sha256::digest(key.as_bytes()).into()),
            },
            host_origin_guard,
        ))
        .layer(middleware::from_fn_with_state(
            Arc::clone(&state.diagnostics),
            record_diagnostic,
        ))
        .with_state(state)
}

fn bound_api_routes(prefix: &str) -> Router<AppState> {
    let routes = common_api_routes(prefix)
        .merge(m6::m6_routes(prefix))
        .merge(v1_mutations::archive::routes(prefix));
    if research_edition() {
        // Публикация реплики пишет снимок в обход проверки отдельных событий.
        routes.route(
            &format!("{prefix}/sync/publish"),
            post(|| async {
                ApiError::new(
                    StatusCode::FORBIDDEN,
                    "research_sync_disabled",
                    "Research Edition does not accept sync replicas",
                )
            }),
        )
    } else {
        routes.merge(sync_replica::routes(prefix))
    }
}

fn common_api_routes(prefix: &str) -> Router<AppState> {
    Router::new()
        .route(&format!("{prefix}/info"), get(info))
        .route(&format!("{prefix}/buckets"), get(list_buckets))
        .route(&format!("{prefix}/query"), post(query))
        .route(
            &format!("{prefix}/settings"),
            get(get_settings).post(missing_setting_key),
        )
        .route(
            &format!("{prefix}/settings/{{key}}"),
            get(get_setting).post(set_setting).delete(delete_setting),
        )
        .route(
            &format!("{prefix}/settings/{{key}}/receipts/{{request_id}}"),
            get(get_setting_receipt),
        )
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}"),
            get(get_bucket)
                .post(create_bucket)
                .put(update_bucket)
                .delete(delete_bucket),
        )
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/events"),
            get(get_events)
                .post(insert_events)
                .layer(axum::extract::DefaultBodyLimit::max(MAX_WRITE_BODY_BYTES)),
        )
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/heartbeat"),
            post(heartbeat).layer(axum::extract::DefaultBodyLimit::max(MAX_WRITE_BODY_BYTES)),
        )
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/events/count"),
            get(get_event_count),
        )
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/events/{{event_id}}"),
            // При условной записи клиент присылает исходное и новое событие.
            get(get_event).put(update_event).delete(delete_event).layer(
                axum::extract::DefaultBodyLimit::max(
                    2 * MAX_WRITE_BODY_BYTES + MAX_REQUEST_BODY_BYTES,
                ),
            ),
        )
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/receipts/{{request_id}}"),
            get(get_receipt),
        )
        .merge(v1_extra_routes(prefix))
}

#[derive(Serialize)]
struct HealthResponse {
    api_version: &'static str,
    status: &'static str,
}

#[derive(Serialize)]
struct InfoResponse {
    api_version: &'static str,
    mode: &'static str,
    product_version: &'static str,
    server: Info,
    durable_writes: bool,
    profile_id: Option<String>,
    embedded_webui: bool,
    webui_build_id: Option<&'static str>,
}

#[derive(Serialize)]
struct BucketsResponse {
    api_version: &'static str,
    mode: &'static str,
    buckets: BTreeMap<String, Bucket>,
}

#[derive(Serialize)]
struct BucketResponse {
    api_version: &'static str,
    mode: &'static str,
    bucket: Bucket,
}

#[derive(Serialize)]
struct EventsResponse {
    api_version: &'static str,
    mode: &'static str,
    #[serde(serialize_with = "v1_mutations::serialize_native_events")]
    events: Vec<Event>,
    next_cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EventPageParams {
    start: Option<DateTime<Utc>>,
    end: Option<DateTime<Utc>>,
    limit: Option<u64>,
    cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EventCountParams {
    start: Option<DateTime<Utc>>,
    end: Option<DateTime<Utc>>,
}

fn validate_event_range(
    start: Option<DateTime<Utc>>,
    end: Option<DateTime<Utc>>,
) -> Result<(), ApiError> {
    if start.zip(end).is_some_and(|(start, end)| start > end) {
        return Err(ApiError::bad_request());
    }
    Ok(())
}

fn decode_event_cursor(value: &str) -> Result<EventCursor, ApiError> {
    let mut parts = value.split(':');
    let mut next = || {
        parts
            .next()
            .and_then(|part| part.parse::<i64>().ok())
            .ok_or_else(ApiError::bad_request)
    };
    let cursor = EventCursor {
        start_ns: next()?,
        end_ns: next()?,
        id: next()?,
    };
    if parts.next().is_some() || cursor.start_ns > cursor.end_ns {
        return Err(ApiError::bad_request());
    }
    Ok(cursor)
}

fn encode_event_cursor(event: &Event) -> Result<String, ApiError> {
    let start = event
        .timestamp
        .timestamp_nanos_opt()
        .ok_or_else(ApiError::internal_error)?;
    let end = event
        .calculate_endtime()
        .timestamp_nanos_opt()
        .ok_or_else(ApiError::internal_error)?;
    let id = event.id.ok_or_else(ApiError::internal_error)?;
    Ok(format!("{start}:{end}:{id}"))
}

#[derive(Serialize)]
struct EventCountResponse {
    api_version: &'static str,
    mode: &'static str,
    count: i64,
}

#[derive(Serialize)]
struct EventResponse {
    api_version: &'static str,
    mode: &'static str,
    #[serde(serialize_with = "v1_mutations::serialize_native_event")]
    event: Event,
}

#[derive(Serialize)]
struct QueryResponse {
    api_version: &'static str,
    mode: &'static str,
    results: Vec<DataType>,
}

#[derive(Serialize)]
struct ErrorResponse {
    api_version: &'static str,
    error: ErrorDetail,
}

#[derive(Serialize)]
struct ErrorDetail {
    code: &'static str,
    message: &'static str,
}

#[derive(Clone, Copy, Debug)]
struct ApiError {
    status: StatusCode,
    code: &'static str,
    message: &'static str,
}

impl ApiError {
    const fn new(status: StatusCode, code: &'static str, message: &'static str) -> Self {
        Self {
            status,
            code,
            message,
        }
    }

    const fn bad_request() -> Self {
        Self::new(
            StatusCode::BAD_REQUEST,
            "bad_request",
            "The request is invalid",
        )
    }

    const fn invalid_host() -> Self {
        Self::new(
            StatusCode::BAD_REQUEST,
            "invalid_host",
            "The Host header is not allowed",
        )
    }

    const fn invalid_origin() -> Self {
        Self::new(
            StatusCode::FORBIDDEN,
            "invalid_origin",
            "The Origin is not allowed",
        )
    }

    const fn not_found() -> Self {
        Self::new(
            StatusCode::NOT_FOUND,
            "not_found",
            "The requested resource was not found",
        )
    }

    const fn method_not_allowed() -> Self {
        Self::new(
            StatusCode::METHOD_NOT_ALLOWED,
            "method_not_allowed",
            "The HTTP method is not supported for this route",
        )
    }

    const fn payload_too_large() -> Self {
        Self::new(
            StatusCode::PAYLOAD_TOO_LARGE,
            "payload_too_large",
            "The request body exceeds the configured limit",
        )
    }

    const fn unsupported_media_type() -> Self {
        Self::new(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            "unsupported_media_type",
            "The request must use application/json",
        )
    }

    const fn invalid_query() -> Self {
        Self::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "invalid_query",
            "The query could not be evaluated",
        )
    }

    const fn overloaded() -> Self {
        Self::new(
            StatusCode::SERVICE_UNAVAILABLE,
            "server_busy",
            "The server is at its request capacity",
        )
    }

    const fn datastore_unavailable() -> Self {
        Self::new(
            StatusCode::SERVICE_UNAVAILABLE,
            "datastore_unavailable",
            "The datastore is temporarily unavailable",
        )
    }

    const fn query_unavailable() -> Self {
        Self::new(
            StatusCode::SERVICE_UNAVAILABLE,
            "query_unavailable",
            "The query exceeded its execution budget or the datastore is unavailable",
        )
    }

    const fn request_timeout() -> Self {
        Self::new(
            StatusCode::GATEWAY_TIMEOUT,
            "request_timeout",
            "The request exceeded its execution deadline",
        )
    }

    const fn internal_error() -> Self {
        Self::new(
            StatusCode::INTERNAL_SERVER_ERROR,
            "internal_error",
            "The server could not complete the request",
        )
    }

    const fn response_too_large() -> Self {
        Self::new(
            StatusCode::INTERNAL_SERVER_ERROR,
            "response_too_large",
            "The query result exceeds the configured response limit",
        )
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let body = ErrorResponse {
            api_version: API_VERSION,
            error: ErrorDetail {
                code: self.code,
                message: self.message,
            },
        };
        (self.status, Json(body)).into_response()
    }
}

fn map_datastore_error(error: DatastoreError) -> ApiError {
    match error {
        DatastoreError::NoSuchBucket(_) | DatastoreError::NoSuchEvent(_, _) => {
            ApiError::not_found()
        }
        DatastoreError::NoSuchKey(_) => ApiError::not_found(),
        DatastoreError::BucketAlreadyExists(_) => conflict(),
        DatastoreError::InvalidEvent(message) if message == "idempotency conflict" => conflict(),
        DatastoreError::InvalidEvent(message) if message == "archive metadata limit" => {
            ApiError::new(
                StatusCode::PAYLOAD_TOO_LARGE,
                "archive_metadata_limit",
                "Bucket metadata leaves insufficient room for an event",
            )
        }
        DatastoreError::InvalidEvent(message) if message == "filtered event exceeds limits" => {
            ApiError::new(
                StatusCode::PAYLOAD_TOO_LARGE,
                "filtered_event_limit",
                "Privacy replacement exceeds event size limit",
            )
        }
        DatastoreError::InvalidEvent(message) if message == "archive profile mismatch" => {
            ApiError::new(
                StatusCode::CONFLICT,
                "profile_mismatch",
                "The archive source changed",
            )
        }
        DatastoreError::InvalidEvent(message) if message == "invalid archive part" => {
            ApiError::new(
                StatusCode::UNPROCESSABLE_ENTITY,
                "archive_order",
                "Invalid archive order or bucket metadata",
            )
        }
        DatastoreError::InvalidEvent(message) if message == "import exceeds limits" => {
            ApiError::new(
                StatusCode::UNPROCESSABLE_ENTITY,
                "archive_limit",
                "Import exceeds limits",
            )
        }
        DatastoreError::InvalidEvent(message) if message == "import rejected by privacy policy" => {
            ApiError::new(
                StatusCode::BAD_REQUEST,
                "privacy_rejected",
                "Import rejected by privacy policy",
            )
        }
        DatastoreError::InvalidEvent(message) if message == "event conflict" => ApiError::new(
            StatusCode::CONFLICT,
            "event_conflict",
            "Event no longer matches expected_event",
        ),
        DatastoreError::InvalidEvent(message) if message == "sync conflict" => ApiError::new(
            StatusCode::CONFLICT,
            "sync_conflict",
            "The destination replica or its base revision changed",
        ),
        DatastoreError::InvalidEvent(message) if message == "export exceeds limits" => {
            ApiError::new(
                StatusCode::UNPROCESSABLE_ENTITY,
                "export_limit_exceeded",
                "Export exceeds the limit of 4096 events, 128 buckets or the maximum output size",
            )
        }
        DatastoreError::InvalidEvent(_) => ApiError::bad_request(),
        _ => ApiError::datastore_unavailable(),
    }
}

fn map_query_error(error: QueryError) -> ApiError {
    match error {
        QueryError::BucketQueryError(_) | QueryError::TimeBudgetExceeded(_) => {
            ApiError::query_unavailable()
        }
        _ => ApiError::invalid_query(),
    }
}

fn map_json_rejection(rejection: JsonRejection) -> ApiError {
    match rejection.status() {
        StatusCode::PAYLOAD_TOO_LARGE => ApiError::payload_too_large(),
        StatusCode::UNSUPPORTED_MEDIA_TYPE => ApiError::unsupported_media_type(),
        _ => ApiError::bad_request(),
    }
}

async fn datastore_call<T, F>(state: &AppState, operation: F) -> Result<T, ApiError>
where
    T: Send + 'static,
    F: FnOnce(&Datastore) -> Result<T, DatastoreError> + Send + 'static,
{
    let permit = state
        .datastore_slots
        .clone()
        .try_acquire_owned()
        .map_err(|_| ApiError::overloaded())?;
    // Таймаут HTTP не отменяет spawn_blocking. Блокировка профиля должна
    // оставаться у задачи до завершения операции с хранилищем.
    let active = state.clone();
    let result = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let state = active;
        operation(&state.datastore)
    })
    .await
    .map_err(|_| ApiError::datastore_unavailable())?;
    result.map_err(map_datastore_error)
}

async fn health() -> Json<HealthResponse> {
    Json(HealthResponse {
        api_version: API_VERSION,
        status: "ok",
    })
}

async fn info(State(state): State<AppState>) -> Json<InfoResponse> {
    let synthetic = state.mode == DataMode::Synthetic;
    Json(InfoResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        product_version: product_version(),
        durable_writes: state.mode == DataMode::Durable,
        profile_id: state.profile_id.as_deref().map(str::to_owned),
        embedded_webui: cfg!(feature = "embedded-webui"),
        #[cfg(feature = "embedded-webui")]
        webui_build_id: Some(webui::build_identity()),
        #[cfg(not(feature = "embedded-webui"))]
        webui_build_id: None,
        server: Info {
            hostname: if synthetic {
                "aw-engine-synthetic".to_owned()
            } else if state.mode == DataMode::Durable {
                "aw-engine-native".to_owned()
            } else {
                "aw-engine-read-only".to_owned()
            },
            version: format!("v{} (aw-engine)", product_version()),
            testing: synthetic,
            profile: if synthetic { DATA_MODE } else { "unavailable" }.to_owned(),
            device_id: if synthetic { DATA_MODE } else { "unavailable" }.to_owned(),
        },
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CreateBucketRequest {
    #[serde(default, deserialize_with = "v1_mutations::optional_non_null")]
    request_id: Option<String>,
    client: String,
    #[serde(rename = "type")]
    bucket_type: String,
    hostname: String,
    #[serde(default)]
    data: serde_json::Map<String, serde_json::Value>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct InsertRequest {
    request_id: String,
    #[serde(deserialize_with = "deserialize_write_events")]
    events: Vec<Event>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct HeartbeatRequest {
    request_id: String,
    #[serde(deserialize_with = "deserialize_write_event")]
    event: Event,
    pulsetime: f64,
}

#[derive(Serialize)]
struct ReceiptResponse {
    api_version: &'static str,
    mode: &'static str,
    durable: bool,
    bucket_id: String,
    receipt: DurableReceipt,
}

fn require_durable(state: &AppState) -> Result<(), ApiError> {
    if state.mode == DataMode::Durable {
        Ok(())
    } else {
        Err(ApiError::method_not_allowed())
    }
}

fn conflict() -> ApiError {
    ApiError::new(
        StatusCode::CONFLICT,
        "conflict",
        "Bucket metadata or idempotency key conflicts",
    )
}

fn valid_key(value: &str, max: usize) -> bool {
    !value.is_empty()
        && value.len() <= max
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
}

fn valid_event(event: &Event) -> bool {
    event.id.is_none()
        && event.duration >= ChronoDuration::zero()
        && event.duration.num_nanoseconds().is_some()
        && event.timestamp.timestamp_nanos_opt().is_some()
        && event
            .timestamp
            .checked_add_signed(event.duration)
            .and_then(|end| end.timestamp_nanos_opt())
            .is_some()
}

fn fingerprint<T: Serialize>(kind: &str, request: &T) -> Result<String, ApiError> {
    let bytes = serde_json::to_vec(&(kind, request)).map_err(|_| ApiError::bad_request())?;
    Ok(format!("{:x}", Sha256::digest(bytes)))
}

async fn create_bucket(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    payload: Result<Json<CreateBucketRequest>, JsonRejection>,
) -> Result<Response, ApiError> {
    require_durable(&state)?;
    let Path(id) = path.map_err(|_| ApiError::bad_request())?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&id, 512)
        || !valid_key(&request.client, 128)
        || !valid_key(&request.bucket_type, 128)
        || request.hostname != "!local"
        || (research_edition()
            && !research_export::valid_bucket(&request.bucket_type, &request.client, &request.data))
    {
        return Err(ApiError::bad_request());
    }
    if let Some(request_id) = request.request_id {
        if !valid_key(&request_id, 64) {
            return Err(ApiError::bad_request());
        }
        let hash = fingerprint(
            "bucket-create",
            &(
                &id,
                &request.client,
                &request.bucket_type,
                &request.hostname,
                &request.data,
            ),
        )?;
        return Ok(write_receipt(
            state,
            id,
            request_id,
            hash,
            DurableMutation::CreateBucket {
                client: request.client,
                bucket_type: request.bucket_type,
                data: request.data,
            },
        )
        .await?
        .into_response());
    }
    let bucket = Bucket {
        bid: None,
        id,
        _type: request.bucket_type,
        client: request.client,
        hostname: "!local".into(),
        created: None,
        data: request.data,
        metadata: BucketMetadata::default(),
        events: None,
        last_updated: None,
    };
    let bucket = datastore_call(&state, move |datastore| {
        match datastore.create_bucket(&bucket) {
            Ok(()) | Err(DatastoreError::BucketAlreadyExists(_)) => (),
            Err(error) => return Err(error),
        }
        let existing = datastore.get_bucket(&bucket.id)?;
        if existing.client != bucket.client
            || existing._type != bucket._type
            || existing.hostname != bucket.hostname
            || existing.data != bucket.data
        {
            return Err(DatastoreError::BucketAlreadyExists(bucket.id));
        }
        Ok(existing)
    })
    .await?;
    Ok(Json(BucketResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        bucket,
    })
    .into_response())
}

async fn insert_events(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    payload: Result<Json<InsertRequest>, JsonRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path(bucket) = path.map_err(|_| ApiError::bad_request())?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&bucket, 512)
        || !valid_key(&request.request_id, 64)
        || request.events.is_empty()
        || request.events.len() > 16
        || !request.events.iter().all(valid_event)
    {
        return Err(ApiError::bad_request());
    }
    let hash = write_fingerprint("events", &request, &request.events)?;
    write_receipt(
        state,
        bucket,
        request.request_id,
        hash,
        DurableMutation::Events(request.events),
    )
    .await
}

async fn heartbeat(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    payload: Result<Json<HeartbeatRequest>, JsonRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path(bucket) = path.map_err(|_| ApiError::bad_request())?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&bucket, 512)
        || !valid_key(&request.request_id, 64)
        || !valid_event(&request.event)
        || !request.pulsetime.is_finite()
        || !(0.0..=60.0).contains(&request.pulsetime)
    {
        return Err(ApiError::bad_request());
    }
    let hash = write_fingerprint("heartbeat", &request, std::slice::from_ref(&request.event))?;
    write_receipt(
        state,
        bucket,
        request.request_id,
        hash,
        DurableMutation::Heartbeat(request.event, request.pulsetime),
    )
    .await
}

async fn write_receipt(
    state: AppState,
    bucket: String,
    request_id: String,
    hash: String,
    mutation: DurableMutation,
) -> Result<Json<ReceiptResponse>, ApiError> {
    let bucket_id = bucket.clone();
    let receipt = datastore_call(&state, move |datastore| {
        datastore.durable_write(&bucket, &request_id, &hash, mutation)
    })
    .await?;
    Ok(Json(ReceiptResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        durable: true,
        bucket_id,
        receipt,
    }))
}

async fn get_receipt(
    State(state): State<AppState>,
    path: Result<Path<(String, String)>, PathRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path((bucket, request_id)) = path.map_err(|_| ApiError::bad_request())?;
    if !valid_key(&bucket, 512) || !valid_key(&request_id, 64) {
        return Err(ApiError::bad_request());
    }
    let bucket_id = bucket.clone();
    let receipt = datastore_call(&state, move |datastore| {
        datastore.get_durable_receipt(&bucket, &request_id)
    })
    .await?;
    Ok(Json(ReceiptResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        durable: true,
        bucket_id,
        receipt,
    }))
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum AppearancePreference {
    System,
    Light,
    Dark,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(untagged)]
enum SettingValue {
    Appearance(AppearancePreference),
    Enabled(bool),
}

#[derive(Clone, Copy)]
struct SettingSpec {
    key: &'static str,
    storage_key: &'static str,
}

impl SettingSpec {
    fn resolve(key: &str) -> Result<Self, ApiError> {
        match key {
            "webui.appearance" => Ok(Self {
                key: "webui.appearance",
                storage_key: "settings.webui.appearance",
            }),
            "aw-notify.enabled" => Ok(Self {
                key: "aw-notify.enabled",
                storage_key: "settings.aw-notify.enabled",
            }),
            _ => Err(ApiError::not_found()),
        }
    }

    fn accepts(self, value: &SettingValue) -> bool {
        matches!(
            (self.key, value),
            ("webui.appearance", SettingValue::Appearance(_))
                | ("aw-notify.enabled", SettingValue::Enabled(_))
        )
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct SettingRequest {
    request_id: String,
    value: serde_json::Value,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct DeleteSettingRequest {
    request_id: String,
}

#[derive(Serialize)]
struct SettingResponse {
    api_version: &'static str,
    mode: &'static str,
    key: &'static str,
    value: SettingValue,
}

#[derive(Serialize)]
struct SettingReceiptResponse {
    api_version: &'static str,
    mode: &'static str,
    durable: bool,
    receipt: DurableSettingReceipt,
}

#[derive(Serialize)]
struct SettingsResponse {
    api_version: &'static str,
    mode: &'static str,
    settings: BTreeMap<&'static str, SettingValue>,
}

async fn get_settings(State(state): State<AppState>) -> Result<Json<SettingsResponse>, ApiError> {
    let values = datastore_call(&state, |datastore| datastore.get_native_settings()).await?;
    let mut settings = BTreeMap::new();
    for key in ["webui.appearance", "aw-notify.enabled"] {
        let spec = SettingSpec::resolve(key)?;
        if let Some(raw) = values.get(spec.storage_key) {
            let value = serde_json::from_str(raw).map_err(|_| ApiError::internal_error())?;
            if !spec.accepts(&value) {
                return Err(ApiError::internal_error());
            }
            settings.insert(spec.key, value);
        }
    }
    Ok(Json(SettingsResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        settings,
    }))
}

async fn missing_setting_key() -> ApiError {
    ApiError::bad_request()
}

async fn get_setting(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Json<SettingResponse>, ApiError> {
    let Path(key) = path.map_err(|_| ApiError::bad_request())?;
    let spec = SettingSpec::resolve(&key)?;
    let raw = datastore_call(&state, move |datastore| {
        datastore.get_key_value(spec.storage_key)
    })
    .await?;
    let value = serde_json::from_str(&raw).map_err(|_| ApiError::internal_error())?;
    if !spec.accepts(&value) {
        return Err(ApiError::internal_error());
    }
    Ok(Json(SettingResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        key: spec.key,
        value,
    }))
}

async fn set_setting(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    payload: Result<Json<SettingRequest>, JsonRejection>,
) -> Result<Json<SettingReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path(key) = path.map_err(|_| ApiError::bad_request())?;
    let spec = SettingSpec::resolve(&key)?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&request.request_id, 64) {
        return Err(ApiError::bad_request());
    }
    if request.value.is_null() {
        let delete = DeleteSettingRequest {
            request_id: request.request_id,
        };
        let hash = fingerprint("setting-delete", &delete)?;
        return write_setting_receipt(state, spec.storage_key, delete.request_id, hash, None).await;
    }
    let value: SettingValue =
        serde_json::from_value(request.value.clone()).map_err(|_| ApiError::bad_request())?;
    if !spec.accepts(&value) {
        return Err(ApiError::bad_request());
    }
    let hash = fingerprint("setting-set", &request)?;
    let value = serde_json::to_string(&value).map_err(|_| ApiError::bad_request())?;
    write_setting_receipt(
        state,
        spec.storage_key,
        request.request_id,
        hash,
        Some(value),
    )
    .await
}

async fn delete_setting(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    payload: Result<Json<DeleteSettingRequest>, JsonRejection>,
) -> Result<Json<SettingReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path(key) = path.map_err(|_| ApiError::bad_request())?;
    let spec = SettingSpec::resolve(&key)?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&request.request_id, 64) {
        return Err(ApiError::bad_request());
    }
    let hash = fingerprint("setting-delete", &request)?;
    write_setting_receipt(state, spec.storage_key, request.request_id, hash, None).await
}

async fn write_setting_receipt(
    state: AppState,
    key: &'static str,
    request_id: String,
    hash: String,
    value: Option<String>,
) -> Result<Json<SettingReceiptResponse>, ApiError> {
    let receipt = datastore_call(&state, move |datastore| {
        datastore.durable_setting_write(key, &request_id, &hash, value)
    })
    .await?;
    Ok(Json(SettingReceiptResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        durable: true,
        receipt,
    }))
}

async fn get_setting_receipt(
    State(state): State<AppState>,
    path: Result<Path<(String, String)>, PathRejection>,
) -> Result<Json<SettingReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path((key, request_id)) = path.map_err(|_| ApiError::bad_request())?;
    let key = SettingSpec::resolve(&key)?.storage_key;
    if !valid_key(&request_id, 64) {
        return Err(ApiError::bad_request());
    }
    let receipt = datastore_call(&state, move |datastore| {
        datastore.get_durable_setting_receipt(key, &request_id)
    })
    .await?;
    Ok(Json(SettingReceiptResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        durable: true,
        receipt,
    }))
}

async fn list_buckets(State(state): State<AppState>) -> Result<Json<BucketsResponse>, ApiError> {
    let buckets = datastore_call(&state, |datastore| datastore.get_buckets()).await?;
    Ok(Json(BucketsResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        buckets: buckets.into_iter().collect(),
    }))
}

async fn get_bucket(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Json<BucketResponse>, ApiError> {
    let Path(bucket_id) = path.map_err(|_| ApiError::bad_request())?;
    let bucket = datastore_call(&state, move |datastore| datastore.get_bucket(&bucket_id)).await?;
    Ok(Json(BucketResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        bucket,
    }))
}

async fn get_events(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    params: Result<QueryParams<EventPageParams>, QueryRejection>,
) -> Result<Response, ApiError> {
    let Path(bucket_id) = path.map_err(|_| ApiError::bad_request())?;
    let QueryParams(params) = params.map_err(|_| ApiError::bad_request())?;
    validate_event_range(params.start, params.end)?;
    let limit = params.limit.unwrap_or(MAX_EVENTS_PER_RESPONSE);
    if !(1..=MAX_EVENTS_PER_RESPONSE).contains(&limit) {
        return Err(ApiError::bad_request());
    }
    let cursor = params
        .cursor
        .as_deref()
        .map(decode_event_cursor)
        .transpose()?;
    let mut events = datastore_call(&state, move |datastore| {
        datastore.get_event_page(&bucket_id, params.start, params.end, limit + 1, cursor)
    })
    .await?;
    let mut has_more = events.len() > limit as usize;
    events.truncate(limit as usize);
    loop {
        let next_cursor = if has_more {
            events.last().map(encode_event_cursor).transpose()?
        } else {
            None
        };
        let payload = EventsResponse {
            api_version: API_VERSION,
            mode: state.mode.as_str(),
            events,
            next_cursor,
        };
        let bytes = serde_json::to_vec(&payload).map_err(|_| ApiError::internal_error())?;
        if bytes.len() <= MAX_EVENT_RESPONSE_BYTES {
            return Ok(json_response_bytes(bytes));
        }
        events = payload.events;
        if events.len() <= 1 {
            return Err(ApiError::response_too_large());
        }
        events.truncate(events.len() / 2);
        has_more = true;
    }
}

async fn get_event_count(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    params: Result<QueryParams<EventCountParams>, QueryRejection>,
) -> Result<Json<EventCountResponse>, ApiError> {
    let Path(bucket_id) = path.map_err(|_| ApiError::bad_request())?;
    let QueryParams(params) = params.map_err(|_| ApiError::bad_request())?;
    validate_event_range(params.start, params.end)?;
    let count = datastore_call(&state, move |datastore| {
        datastore.get_event_count(&bucket_id, params.start, params.end)
    })
    .await?;
    Ok(Json(EventCountResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        count,
    }))
}

async fn get_event(
    State(state): State<AppState>,
    path: Result<Path<(String, String)>, PathRejection>,
) -> Result<Json<EventResponse>, ApiError> {
    let Path((bucket_id, event_id)) = path.map_err(|_| ApiError::bad_request())?;
    let event_id = event_id
        .parse::<i64>()
        .map_err(|_| ApiError::bad_request())?;
    let event = datastore_call(&state, move |datastore| {
        datastore.get_event(&bucket_id, event_id)
    })
    .await?;
    Ok(Json(EventResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        event,
    }))
}

async fn query(
    State(state): State<AppState>,
    payload: Result<Json<Query>, JsonRejection>,
) -> Result<Response, ApiError> {
    let Query { timeperiods, query } = payload.map_err(map_json_rejection)?.0;

    if timeperiods.len() > MAX_QUERY_PERIODS {
        return Err(ApiError::invalid_query());
    }

    let query_code = query.join("\n");
    if query_code.len() > MAX_QUERY_BYTES
        || timeperiods
            .iter()
            .any(|interval| interval.end() < interval.start())
    {
        return Err(ApiError::invalid_query());
    }

    if timeperiods.is_empty() {
        return bounded_json_response(&QueryResponse {
            api_version: API_VERSION,
            mode: state.mode.as_str(),
            results: Vec::new(),
        });
    }

    let permit = state
        .datastore_slots
        .clone()
        .try_acquire_owned()
        .map_err(|_| ApiError::overloaded())?;
    let active = state.clone();
    let deadline = Instant::now() + QUERY_BUDGET;
    let results = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let state = active;
        timeperiods
            .iter()
            .map(|interval| {
                aw_query::query_with_deadline(
                    &query_code,
                    interval,
                    &state.datastore,
                    Some(deadline),
                )
                .map_err(map_query_error)
            })
            .collect::<Result<Vec<_>, _>>()
    })
    .await
    .map_err(|_| ApiError::query_unavailable())??;

    bounded_json_response(&QueryResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        results,
    })
}

fn bounded_json_response<T: Serialize>(payload: &T) -> Result<Response, ApiError> {
    let bytes = serde_json::to_vec(payload).map_err(|_| ApiError::internal_error())?;
    if bytes.len() > MAX_RESPONSE_BYTES {
        return Err(ApiError::response_too_large());
    }

    Ok(json_response_bytes(bytes))
}

fn json_response_bytes(bytes: Vec<u8>) -> Response {
    let mut response = Response::new(Body::from(bytes));
    response
        .headers_mut()
        .insert(CONTENT_TYPE, HeaderValue::from_static("application/json"));
    response
}

#[cfg(not(feature = "embedded-webui"))]
async fn not_found() -> ApiError {
    ApiError::not_found()
}

async fn method_not_allowed() -> ApiError {
    ApiError::method_not_allowed()
}

#[derive(Clone, Copy)]
struct SecurityPolicy {
    port: u16,
    api_key_digest: Option<[u8; 32]>,
}

#[derive(Clone, Serialize)]
struct DiagnosticEntry {
    method: &'static str,
    status: u16,
    elapsed_ms: u64,
}

async fn record_diagnostic(
    State(entries): State<Arc<Mutex<VecDeque<DiagnosticEntry>>>>,
    request: Request,
    next: Next,
) -> Response {
    let method = match *request.method() {
        axum::http::Method::GET => "GET",
        axum::http::Method::POST => "POST",
        axum::http::Method::PUT => "PUT",
        axum::http::Method::DELETE => "DELETE",
        _ => "OTHER",
    };
    let start = Instant::now();
    let response = next.run(request).await;
    if let Ok(mut entries) = entries.lock() {
        if entries.len() >= 64 {
            entries.pop_front();
        }
        entries.push_back(DiagnosticEntry {
            method,
            status: response.status().as_u16(),
            elapsed_ms: u64::try_from(start.elapsed().as_millis()).unwrap_or(u64::MAX),
        });
    }
    response
}

fn bearer_matches(request: &Request, expected: &[u8; 32]) -> bool {
    let mut headers = request.headers().get_all(AUTHORIZATION).iter();
    let Some(value) = headers.next().and_then(|value| value.to_str().ok()) else {
        return false;
    };
    if headers.next().is_some() {
        return false;
    }
    let Some((scheme, key)) = value.split_once(' ') else {
        return false;
    };
    if !scheme.eq_ignore_ascii_case("bearer")
        || key.is_empty()
        || key.bytes().any(|b| b.is_ascii_whitespace())
    {
        return false;
    }
    let actual = Sha256::digest(key.as_bytes());
    actual
        .iter()
        .zip(expected)
        .fold(0u8, |diff, (a, b)| diff | (*a ^ *b))
        == 0
}

#[derive(Debug, PartialEq, Eq)]
struct LocalAuthority {
    host: String,
    port: u16,
}

fn allowed_local_authority(value: &str, expected_port: u16) -> Option<LocalAuthority> {
    let authority = Authority::from_str(value).ok()?;
    if authority.as_str().contains('@') {
        return None;
    }

    let host = authority.host().to_ascii_lowercase();
    if host != "127.0.0.1" && host != "localhost" {
        return None;
    }

    let port = authority.port_u16()?;
    (port == expected_port).then_some(LocalAuthority { host, port })
}

fn origin_matches_host(origin: &str, host: &LocalAuthority, expected_port: u16) -> bool {
    let Ok(uri) = Uri::from_str(origin) else {
        return false;
    };
    if uri.scheme_str() != Some("http")
        || !(uri.path().is_empty() || uri.path() == "/")
        || uri.query().is_some()
    {
        return false;
    }

    uri.authority()
        .and_then(|authority| allowed_local_authority(authority.as_str(), expected_port))
        .is_some_and(|origin_authority| &origin_authority == host)
}

async fn host_origin_guard(
    State(policy): State<SecurityPolicy>,
    request: Request,
    next: Next,
) -> Response {
    let mut hosts = request.headers().get_all(HOST).iter();
    let Some(host_header) = hosts.next() else {
        return ApiError::invalid_host().into_response();
    };
    if hosts.next().is_some() {
        return ApiError::invalid_host().into_response();
    }
    let Ok(host_value) = host_header.to_str() else {
        return ApiError::invalid_host().into_response();
    };
    let Some(host) = allowed_local_authority(host_value, policy.port) else {
        return ApiError::invalid_host().into_response();
    };

    let mut origins = request.headers().get_all(ORIGIN).iter();
    if let Some(origin_header) = origins.next() {
        if origins.next().is_some() {
            return ApiError::invalid_origin().into_response();
        }
        let Ok(origin) = origin_header.to_str() else {
            return ApiError::invalid_origin().into_response();
        };
        if !origin_matches_host(origin, &host, policy.port) {
            return ApiError::invalid_origin().into_response();
        }
    }

    let path = request.uri().path();
    if path.starts_with("/api/v1/") && !matches!(path, "/api/v1/health" | "/api/v1/info") {
        if let Some(expected) = &policy.api_key_digest {
            if !bearer_matches(&request, expected) {
                let mut response = ApiError::new(
                    StatusCode::UNAUTHORIZED,
                    "unauthorized",
                    "Bearer authentication is required",
                )
                .into_response();
                response
                    .headers_mut()
                    .insert(WWW_AUTHENTICATE, HeaderValue::from_static("Bearer"));
                return response;
            }
        }
    }

    next.run(request).await
}

async fn profile_guard(
    State(profile_id): State<Option<Arc<str>>>,
    request: Request,
    next: Next,
) -> Response {
    let path = request.uri().path();
    let version_bound = path.starts_with("/api/v1/version-bound/");
    let profile_bound = path.starts_with("/api/v1/profile-bound/") || version_bound;
    let mut headers = request.headers().get_all(PROFILE_ID_HEADER).iter();
    if let Some(header) = headers.next() {
        let id = header.to_str().ok();
        if headers.next().is_some() || !id.is_some_and(valid_profile_id) {
            return ApiError::bad_request().into_response();
        }
        if id != profile_id.as_deref() {
            return ApiError::new(
                StatusCode::CONFLICT,
                "profile_mismatch",
                "The selected native profile changed",
            )
            .into_response();
        }
    } else if profile_bound {
        return ApiError::bad_request().into_response();
    }
    let mut versions = request.headers().get_all(PRODUCT_VERSION_HEADER).iter();
    let verified_version = if let Some(header) = versions.next() {
        if versions.next().is_some() || !version_bound {
            return ApiError::bad_request().into_response();
        }
        if header.to_str().ok() != Some(product_version()) {
            return ApiError::new(
                StatusCode::CONFLICT,
                "product_version_mismatch",
                "The selected native product version changed",
            )
            .into_response();
        }
        Some(header.clone())
    } else if version_bound {
        return ApiError::bad_request().into_response();
    } else {
        None
    };
    let mut response = next.run(request).await;
    if let Some(version) = verified_version {
        response
            .headers_mut()
            .insert(PRODUCT_VERSION_HEADER, version);
    }
    response
}

async fn request_limits(
    State(slots): State<Arc<Semaphore>>,
    request: Request,
    next: Next,
) -> Response {
    let Ok(_permit) = slots.try_acquire_owned() else {
        return ApiError::overloaded().into_response();
    };

    // Подготовка снимка и однократная фиксация могут занять больше трёх секунд.
    let path = request.uri().path();
    let deadline = if request.method() == axum::http::Method::POST
        && [PROFILE_BOUND_PREFIX, VERSION_BOUND_PREFIX]
            .iter()
            .any(|prefix| {
                path.strip_prefix(*prefix).is_some_and(|tail| {
                    tail == "/archives/export"
                        || tail.starts_with("/archives/") && tail.ends_with("/commit")
                })
            }) {
        Duration::from_secs(120)
    } else {
        REQUEST_TIMEOUT
    };
    match timeout(deadline, next.run(request)).await {
        Ok(response) => response,
        Err(_) => ApiError::request_timeout().into_response(),
    }
}

#[cfg(test)]
mod tests {
    mod archive_tests;
    mod research_write_tests;

    use super::*;
    use axum::body::to_bytes;
    use axum::http::{Method, Request as HttpRequest};
    use serde_json::{json, Value};
    use std::path::{Path, PathBuf};
    use std::time::{SystemTime, UNIX_EPOCH};
    use tower::ServiceExt;

    const TEST_PORT: u16 = 5600;
    const TEST_HOST: &str = "127.0.0.1:5600";

    #[test]
    fn oversized_export_has_a_distinct_client_error() {
        let error =
            map_datastore_error(DatastoreError::InvalidEvent("export exceeds limits".into()));
        assert_eq!(error.status, StatusCode::UNPROCESSABLE_ENTITY);
        assert_eq!(error.code, "export_limit_exceeded");
        assert!(error.message.contains("4096"));
    }

    async fn test_state() -> AppState {
        let datastore = tokio::task::spawn_blocking(seed_synthetic_datastore)
            .await
            .expect("datastore setup task")
            .expect("synthetic datastore setup");
        AppState::new(datastore)
    }

    async fn send(
        app: &Router,
        method: Method,
        uri: &str,
        body: &str,
        host: &str,
        origin: Option<&str>,
    ) -> Response {
        let mut builder = HttpRequest::builder()
            .method(method)
            .uri(uri)
            .header(HOST, host)
            .header(CONTENT_TYPE, "application/json");
        if let Some(origin) = origin {
            builder = builder.header(ORIGIN, origin);
        }
        app.clone()
            .oneshot(builder.body(Body::from(body.to_owned())).expect("request"))
            .await
            .expect("router response")
    }

    async fn response_json(response: Response) -> Value {
        let bytes = to_bytes(response.into_body(), MAX_RESPONSE_BYTES)
            .await
            .expect("bounded response body");
        serde_json::from_slice(&bytes).expect("JSON response")
    }

    #[tokio::test]
    async fn native_mutations_preserve_ids_and_replay_deleted_bucket_receipts() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("native");
        let state = open_durable_profile(path.clone()).unwrap();
        let app = router(state.clone(), TEST_PORT);
        let bucket = "/api/v1/buckets/test-native";
        let create = r#"{"client":"test","type":"test","hostname":"!local"}"#;
        assert_eq!(
            send(&app, Method::POST, bucket, create, TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        let update = r#"{"request_id":"update-bucket","client":"test","type":"test","data":{"label":"тест"}}"#;
        assert_eq!(
            send(&app, Method::PUT, bucket, update, TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        let events = format!("{bucket}/events");
        let inserted = response_json(send(&app, Method::POST, &events,
            r#"{"request_id":"insert","events":[{"timestamp":"2026-01-01T00:00:00Z","duration":1,"data":{}}]}"#, TEST_HOST, None).await).await;
        let id = inserted["receipt"]["event_ids"][0].as_str().unwrap();
        let event = format!("{events}/{id}");
        let updated = response_json(send(&app, Method::PUT, &event,
            r#"{"request_id":"update-event","event":{"timestamp":"2026-01-01T00:00:00Z","duration":2,"data":{"value":1}}}"#, TEST_HOST, None).await).await;
        assert_eq!(updated["receipt"]["event_ids"][0], id);
        assert_eq!(
            response_json(send(&app, Method::GET, &event, "", TEST_HOST, None).await).await
                ["event"]["data"]["value"],
            1
        );
        let delete = r#"{"request_id":"delete"}"#;
        assert_eq!(
            send(&app, Method::DELETE, &event, delete, TEST_HOST, None)
                .await
                .status(),
            StatusCode::BAD_REQUEST
        );
        let mixed =
            json!({"request_id":"mixed","event_ids":[id,"9223372036854775807"]}).to_string();
        assert_eq!(
            send(
                &app,
                Method::POST,
                &format!("{events}/delete?force=1"),
                &mixed,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            send(&app, Method::GET, &event, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        let deleted = response_json(
            send(
                &app,
                Method::DELETE,
                &format!("{event}?force=1"),
                delete,
                TEST_HOST,
                None,
            )
            .await,
        )
        .await;
        assert_eq!(deleted["receipt"]["event_ids"][0], id);
        assert_eq!(
            response_json(
                send(
                    &app,
                    Method::DELETE,
                    &format!("{event}?force=1"),
                    delete,
                    TEST_HOST,
                    None
                )
                .await
            )
            .await,
            deleted
        );
        let delete_bucket = r#"{"request_id":"delete-bucket"}"#;
        let removed = response_json(
            send(
                &app,
                Method::DELETE,
                &format!("{bucket}?force=1"),
                delete_bucket,
                TEST_HOST,
                None,
            )
            .await,
        )
        .await;
        drop(app);
        state.close().await.unwrap();
        drop(state);
        let state = open_durable_profile(path).unwrap();
        let app = router(state.clone(), TEST_PORT);
        assert_eq!(
            response_json(
                send(
                    &app,
                    Method::GET,
                    &format!("{bucket}/receipts/delete-bucket"),
                    "",
                    TEST_HOST,
                    None
                )
                .await
            )
            .await,
            removed
        );
        assert_eq!(
            send(&app, Method::POST, bucket, create, TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        assert_eq!(
            response_json(
                send(
                    &app,
                    Method::DELETE,
                    &format!("{bucket}?force=1"),
                    delete_bucket,
                    TEST_HOST,
                    None
                )
                .await
            )
            .await,
            removed
        );
        assert_eq!(
            send(&app, Method::GET, bucket, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        drop(app);
        state.close().await.unwrap();
    }

    #[test]
    fn heartbeat_checks_exact_fields_and_keeps_numeric_receipt_hashes() {
        let mut input = json!({
            "request_id":"beat", "pulsetime":5,
            "event":{"id":null,"timestamp":"2026-01-01T00:00:00Z","duration":1.25,"data":{}}
        });
        let old: HeartbeatRequest = serde_json::from_value(input.clone()).unwrap();
        let legacy = fingerprint("heartbeat", &old).ok().unwrap();
        input["event"]["duration_ns"] = json!("1250000000");
        let exact: HeartbeatRequest = serde_json::from_value(input.clone()).unwrap();
        assert_eq!(
            write_fingerprint("heartbeat", &exact, std::slice::from_ref(&exact.event)).ok(),
            Some(legacy)
        );
        input["event"]["duration_ns"] = json!("1250000001");
        assert!(serde_json::from_value::<HeartbeatRequest>(input.clone()).is_err());
        input["event"]["duration_ns"] = json!("1250000000");
        input["event"]["id"] = json!(2);
        input["event"]["id_str"] = json!("3");
        assert!(serde_json::from_value::<HeartbeatRequest>(input).is_err());
    }

    #[tokio::test]
    async fn native_import_is_atomic_and_exports_exact_ids_and_unicode() {
        let directory = tempfile::tempdir().unwrap();
        let state = open_durable_profile(directory.path().join("native")).unwrap();
        let app = router(state.clone(), TEST_PORT);
        let bucket = |id: &str| json!({"id":id,"client":"test","type":"test","hostname":"!local","events":[{"id":"9007199254740993","timestamp":"2026-01-01T00:00:00Z","duration_ns":"9007199254740993","data":{"label":"Привет 世界"}}]});
        let mixed =
            json!({"request_id":"mixed","buckets":{"a":bucket("a"),"b":bucket("b")}}).to_string();
        assert_eq!(
            send(
                &app,
                Method::POST,
                "/api/v1/import",
                &mixed,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::CONFLICT
        );
        assert_eq!(
            send(&app, Method::GET, "/api/v1/buckets/a", "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            send(
                &app,
                Method::GET,
                "/api/v1/import/receipts/mixed",
                "",
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::NOT_FOUND
        );
        let body = json!({"request_id":"valid","buckets":{"a":bucket("a")}}).to_string();
        let receipt =
            response_json(send(&app, Method::POST, "/api/v1/import", &body, TEST_HOST, None).await)
                .await;
        assert_eq!(receipt["receipt"]["event_ids"]["a"][0], "9007199254740993");
        assert_eq!(
            response_json(send(&app, Method::POST, "/api/v1/import", &body, TEST_HOST, None).await)
                .await,
            receipt
        );
        let mut export =
            response_json(send(&app, Method::GET, "/api/v1/export", "", TEST_HOST, None).await)
                .await;
        let event = &export["buckets"]["a"]["events"][0];
        assert_eq!(event["id"], "9007199254740993");
        assert_eq!(event["duration_ns"], "9007199254740993");
        assert_eq!(event["data"]["label"], "Привет 世界");
        let csv = send(
            &app,
            Method::GET,
            "/api/v1/buckets/a/export/csv",
            "",
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(csv.status(), StatusCode::OK);
        let bytes = to_bytes(csv.into_body(), MAX_RESPONSE_BYTES).await.unwrap();
        assert!(std::str::from_utf8(&bytes).unwrap().contains("Привет 世界"));
        let other = open_durable_profile(directory.path().join("other")).unwrap();
        let other_app = router(other.clone(), TEST_PORT);
        export["request_id"] = json!("roundtrip");
        let imported = send(
            &other_app,
            Method::POST,
            "/api/v1/import",
            &export.to_string(),
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(imported.status(), StatusCode::OK);
        assert_eq!(
            response_json(imported).await["receipt"]["event_ids"]["a"][0],
            "9007199254740993"
        );
        drop(other_app);
        other.close().await.unwrap();
        drop(app);
        state.close().await.unwrap();
    }

    #[tokio::test]
    async fn native_null_delete_and_backup_restore_fork_preserve_receipts() {
        let directory = tempfile::tempdir().unwrap();
        let source = directory.path().join("native");
        let backup = directory.path().join("backup");
        let target = directory.path().join("restored");
        let state = open_durable_profile(source.clone()).unwrap();
        let profile_id = state.profile_id.as_deref().unwrap().to_owned();
        let app = router(state.clone(), TEST_PORT);
        let url = "/api/v1/settings/webui.appearance";
        assert_eq!(
            send(
                &app,
                Method::POST,
                url,
                r#"{"request_id":"set","value":"dark"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::OK
        );
        let receipt = response_json(
            send(
                &app,
                Method::POST,
                url,
                r#"{"request_id":"remove","value":null}"#,
                TEST_HOST,
                None,
            )
            .await,
        )
        .await;
        assert_eq!(receipt["receipt"]["exists"], false);
        assert_eq!(
            response_json(
                send(
                    &app,
                    Method::DELETE,
                    url,
                    r#"{"request_id":"remove"}"#,
                    TEST_HOST,
                    None
                )
                .await
            )
            .await,
            receipt
        );
        assert_eq!(
            send(&app, Method::GET, url, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        assert!(backup_native_profile(&source, &backup).is_err());
        assert!(!backup.exists());
        drop(app);
        state.close().await.unwrap();
        drop(state);
        backup_native_profile(&source, &backup).unwrap();
        let original_manifest = std::fs::read(backup.join("manifest.json")).unwrap();
        let original_snapshot = std::fs::read(backup.join(PROFILE_DATABASE)).unwrap();
        let mut manifest: serde_json::Value = serde_json::from_slice(&original_manifest).unwrap();
        assert_eq!(manifest["version"], 2);
        assert_eq!(manifest["profile_id"].as_str(), Some(profile_id.as_str()));
        restore_native_profile(&backup, &target).unwrap();
        assert!(restore_native_profile(&backup, &target).is_err());
        let restored = open_durable_profile(target.clone()).unwrap();
        let restored_id = restored.profile_id.as_deref().unwrap().to_owned();
        assert!(valid_profile_id(&restored_id));
        assert_ne!(restored_id, profile_id);
        assert!(restore_native_profile(&backup, &target).is_err());
        let restored_app = router(restored.clone(), TEST_PORT);
        let stale_request = HttpRequest::builder()
            .method(Method::POST)
            .uri("/api/v1/profile-bound/settings/webui.appearance")
            .header(HOST, TEST_HOST)
            .header(CONTENT_TYPE, "application/json")
            .header(PROFILE_ID_HEADER, profile_id.as_str())
            .body(Body::from(
                r#"{"request_id":"after-backup","value":"light"}"#,
            ))
            .unwrap();
        let stale_response = restored_app.clone().oneshot(stale_request).await.unwrap();
        assert_eq!(stale_response.status(), StatusCode::CONFLICT);
        assert_eq!(
            response_json(stale_response).await["error"]["code"],
            "profile_mismatch"
        );
        assert_eq!(
            send(&restored_app, Method::GET, url, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        let bound_receipt = HttpRequest::builder()
            .method(Method::GET)
            .uri("/api/v1/profile-bound/settings/webui.appearance/receipts/remove")
            .header(HOST, TEST_HOST)
            .header(PROFILE_ID_HEADER, restored_id.as_str())
            .body(Body::empty())
            .unwrap();
        assert_eq!(
            response_json(restored_app.clone().oneshot(bound_receipt).await.unwrap()).await,
            receipt
        );
        assert_eq!(
            response_json(
                send(
                    &restored_app,
                    Method::GET,
                    &format!("{url}/receipts/remove"),
                    "",
                    TEST_HOST,
                    None
                )
                .await
            )
            .await,
            receipt
        );
        drop(restored_app);
        restored.close().await.unwrap();
        drop(restored);
        assert_eq!(
            std::fs::read(backup.join("manifest.json")).unwrap(),
            original_manifest
        );
        // Полный V1 snapshot также восстанавливается как отдельный fork.
        manifest["version"] = json!(1);
        let legacy_manifest = serde_json::to_vec(&manifest).unwrap();
        std::fs::write(backup.join("manifest.json"), &legacy_manifest).unwrap();
        let second = directory.path().join("second-restored");
        restore_native_profile(&backup, &second).unwrap();
        let second_state = open_durable_profile(second).unwrap();
        let second_id = second_state.profile_id.as_deref().unwrap();
        assert_ne!(second_id, profile_id.as_str());
        assert_ne!(second_id, restored_id.as_str());
        second_state.close().await.unwrap();
        assert_eq!(
            std::fs::read(backup.join("manifest.json")).unwrap(),
            legacy_manifest
        );
        assert_eq!(
            std::fs::read(backup.join(PROFILE_DATABASE)).unwrap(),
            original_snapshot
        );
        std::fs::write(backup.join("manifest.json"), b"{}").unwrap();
        let invalid = directory.path().join("invalid");
        assert!(restore_native_profile(&backup, &invalid).is_err());
        assert!(!invalid.exists());
    }

    #[tokio::test]
    async fn profile_identity_survives_restart_and_rejects_mismatched_mutations() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("native");
        let state = open_durable_profile(path.clone()).unwrap();
        let app = router(state.clone(), TEST_PORT);
        let info =
            response_json(send(&app, Method::GET, "/api/v1/info", "", TEST_HOST, None).await).await;
        let id = info["profile_id"].as_str().unwrap().to_owned();
        assert!(valid_profile_id(&id));
        drop(app);
        state.close().await.unwrap();
        drop(state);

        let state = open_durable_profile(path).unwrap();
        let other = open_durable_profile(directory.path().join("other")).unwrap();
        assert_eq!(state.profile_id.as_deref(), Some(id.as_str()));
        assert_ne!(other.profile_id.as_deref(), Some(id.as_str()));
        let url = "/api/v1/profile-bound/settings/webui.appearance";
        let request = || {
            HttpRequest::builder()
                .method(Method::POST)
                .uri(url)
                .header(HOST, TEST_HOST)
                .header(CONTENT_TYPE, "application/json")
                .header(PROFILE_ID_HEADER, &id)
                .body(Body::from(
                    r#"{"request_id":"profile-bound","value":"dark"}"#,
                ))
                .unwrap()
        };
        let other_app = router(other.clone(), TEST_PORT);
        let mismatch = other_app.clone().oneshot(request()).await.unwrap();
        assert_eq!(mismatch.status(), StatusCode::CONFLICT);
        assert_eq!(
            response_json(mismatch).await["error"]["code"],
            "profile_mismatch"
        );
        assert_eq!(
            send(
                &other_app,
                Method::GET,
                "/api/v1/settings/webui.appearance",
                "",
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            send(&other_app, Method::GET, url, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::BAD_REQUEST
        );
        let app = router(state.clone(), TEST_PORT);
        assert_eq!(
            app.clone().oneshot(request()).await.unwrap().status(),
            StatusCode::OK
        );
        drop(app);
        drop(other_app);
        state.close().await.unwrap();
        other.close().await.unwrap();
    }

    #[tokio::test]
    async fn desktop_version_pin_rejects_mismatched_mutation_and_echoes_verified_version() {
        let directory = tempfile::tempdir().unwrap();
        let state = open_durable_profile(directory.path().join("native")).unwrap();
        let profile_id = state.profile_id.as_deref().unwrap().to_owned();
        let app = router(state.clone(), TEST_PORT);
        let url = "/api/v1/version-bound/settings/webui.appearance";
        let request = |path: &str, version: Option<&str>| {
            let mut builder = HttpRequest::builder()
                .method(Method::POST)
                .uri(path)
                .header(HOST, TEST_HOST)
                .header(CONTENT_TYPE, "application/json")
                .header(PROFILE_ID_HEADER, &profile_id);
            if let Some(version) = version {
                builder = builder.header(PRODUCT_VERSION_HEADER, version);
            }
            builder
                .body(Body::from(
                    r#"{"request_id":"desktop-version-pin","value":"dark"}"#,
                ))
                .unwrap()
        };
        let mismatch_version = format!("{}-different", product_version());
        let rejected = app
            .clone()
            .oneshot(request(url, Some(&mismatch_version)))
            .await
            .unwrap();
        assert_eq!(rejected.status(), StatusCode::CONFLICT);
        assert_eq!(
            response_json(rejected).await["error"]["code"],
            "product_version_mismatch"
        );
        assert_eq!(
            app.clone()
                .oneshot(request(url, None))
                .await
                .unwrap()
                .status(),
            StatusCode::BAD_REQUEST
        );
        assert_eq!(
            app.clone()
                .oneshot(request(
                    "/api/v1/profile-bound/settings/webui.appearance",
                    Some(product_version())
                ))
                .await
                .unwrap()
                .status(),
            StatusCode::BAD_REQUEST
        );
        assert_eq!(
            send(
                &app,
                Method::GET,
                "/api/v1/settings/webui.appearance",
                "",
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::NOT_FOUND
        );
        let accepted = app
            .clone()
            .oneshot(request(url, Some(product_version())))
            .await
            .unwrap();
        assert_eq!(accepted.status(), StatusCode::OK);
        assert_eq!(
            accepted
                .headers()
                .get(PRODUCT_VERSION_HEADER)
                .unwrap()
                .to_str()
                .unwrap(),
            product_version()
        );
        let _all_slots = Arc::clone(&state.request_slots)
            .acquire_many_owned(MAX_CONCURRENT_REQUESTS as u32)
            .await
            .unwrap();
        let overloaded = app
            .clone()
            .oneshot(request(url, Some(product_version())))
            .await
            .unwrap();
        assert_eq!(overloaded.status(), StatusCode::SERVICE_UNAVAILABLE);
        assert_eq!(
            overloaded
                .headers()
                .get(PRODUCT_VERSION_HEADER)
                .unwrap()
                .to_str()
                .unwrap(),
            product_version()
        );
        drop(app);
        state.close().await.unwrap();
    }

    #[tokio::test]
    async fn native_notify_setting_is_typed_opt_in_and_durable() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("native");
        let state = open_durable_profile(path.clone()).unwrap();
        let app = router(state.clone(), TEST_PORT);
        let url = "/api/v1/settings/aw-notify.enabled";
        assert_eq!(
            send(&app, Method::GET, url, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        for invalid in [
            r#"{"request_id":"bad","value":"true"}"#,
            r#"{"request_id":"bad","value":"dark"}"#,
            r#"{"request_id":"bad"}"#,
        ] {
            assert_eq!(
                send(&app, Method::POST, url, invalid, TEST_HOST, None)
                    .await
                    .status(),
                StatusCode::BAD_REQUEST
            );
        }
        let enabled = r#"{"request_id":"on","value":true}"#;
        let disabled = r#"{"request_id":"off","value":false}"#;
        let first = send(&app, Method::POST, url, enabled, TEST_HOST, None).await;
        assert_eq!(first.status(), StatusCode::OK);
        let receipt = response_json(first).await;
        assert_eq!(receipt["receipt"]["key"], "settings.aw-notify.enabled");
        assert_eq!(
            send(&app, Method::POST, url, disabled, TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        assert_eq!(
            response_json(send(&app, Method::POST, url, enabled, TEST_HOST, None).await).await,
            receipt
        );
        assert_eq!(
            response_json(send(&app, Method::GET, url, "", TEST_HOST, None).await).await["value"],
            false
        );
        drop(app);
        state.close().await.unwrap();
        drop(state);
        let state = open_durable_profile(path).unwrap();
        let app = router(state.clone(), TEST_PORT);
        assert_eq!(
            response_json(send(&app, Method::GET, url, "", TEST_HOST, None).await).await["value"],
            false
        );
        assert_eq!(
            send(
                &app,
                Method::DELETE,
                url,
                r#"{"request_id":"delete"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::OK
        );
        assert_eq!(
            send(&app, Method::GET, url, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        drop(app);
        state.close().await.unwrap();
    }

    #[tokio::test]
    async fn native_appearance_receipts_survive_restart_and_replay_does_not_overwrite_newer_value()
    {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("native");
        let state = open_durable_profile(path.clone()).unwrap();
        let app = router(state.clone(), TEST_PORT);
        let url = "/api/v1/settings/webui.appearance";
        let first = r#"{"request_id":"first","value":"dark"}"#;
        let second = r#"{"request_id":"second","value":"light"}"#;
        let delete = r#"{"request_id":"delete"}"#;
        assert_eq!(
            send(&app, Method::GET, url, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            send(
                &app,
                Method::POST,
                url,
                first,
                TEST_HOST,
                Some("https://example.invalid")
            )
            .await
            .status(),
            StatusCode::FORBIDDEN
        );
        assert_eq!(
            send(
                &app,
                Method::POST,
                url,
                r#"{"request_id":"missing"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::BAD_REQUEST
        );
        assert_eq!(
            send(
                &app,
                Method::POST,
                "/api/v1/settings/privacy_filters",
                first,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::NOT_FOUND
        );
        let response = send(&app, Method::POST, url, first, TEST_HOST, None).await;
        assert_eq!(response.status(), StatusCode::OK);
        let receipt = response_json(response).await;
        assert_eq!(receipt["durable"], true);
        assert_eq!(receipt["receipt"]["exists"], true);
        assert_eq!(
            send(&app, Method::POST, url, second, TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        assert_eq!(
            response_json(send(&app, Method::POST, url, first, TEST_HOST, None).await).await,
            receipt
        );
        assert_eq!(
            response_json(send(&app, Method::GET, url, "", TEST_HOST, None).await).await["value"],
            "light"
        );
        assert_eq!(
            send(
                &app,
                Method::POST,
                url,
                r#"{"request_id":"first","value":"system"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::CONFLICT
        );
        assert_eq!(
            send(
                &app,
                Method::DELETE,
                url,
                r#"{"request_id":"first"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::CONFLICT
        );
        drop(app);
        state.close().await.unwrap();
        drop(state);

        let state = open_durable_profile(path.clone()).unwrap();
        let app = router(state.clone(), TEST_PORT);
        assert_eq!(
            response_json(
                send(
                    &app,
                    Method::GET,
                    &format!("{url}/receipts/first"),
                    "",
                    TEST_HOST,
                    None
                )
                .await
            )
            .await,
            receipt
        );
        assert_eq!(
            response_json(send(&app, Method::GET, url, "", TEST_HOST, None).await).await["value"],
            "light"
        );
        let deleted =
            response_json(send(&app, Method::DELETE, url, delete, TEST_HOST, None).await).await;
        assert_eq!(deleted["receipt"]["exists"], false);
        assert_eq!(
            send(&app, Method::GET, url, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            send(
                &app,
                Method::POST,
                url,
                r#"{"request_id":"third","value":"system"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::OK
        );
        assert_eq!(
            response_json(send(&app, Method::DELETE, url, delete, TEST_HOST, None).await).await,
            deleted
        );
        assert_eq!(
            response_json(send(&app, Method::GET, url, "", TEST_HOST, None).await).await["value"],
            "system"
        );
        drop(app);
        state.close().await.unwrap();
        drop(state);

        let conn = rusqlite::Connection::open(path.join("engine.sqlite3")).unwrap();
        conn.execute_batch("CREATE TRIGGER test_fail_setting_receipt BEFORE INSERT ON aw_v1_setting_receipts BEGIN SELECT RAISE(ABORT, 'test receipt failure'); END;").unwrap();
        drop(conn);
        let state = open_durable_profile(path).unwrap();
        let app = router(state.clone(), TEST_PORT);
        assert_eq!(
            send(
                &app,
                Method::POST,
                url,
                r#"{"request_id":"failure","value":"light"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::SERVICE_UNAVAILABLE
        );
        assert_eq!(
            response_json(send(&app, Method::GET, url, "", TEST_HOST, None).await).await["value"],
            "system"
        );
        assert_eq!(
            send(
                &app,
                Method::GET,
                &format!("{url}/receipts/failure"),
                "",
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::NOT_FOUND
        );
        drop(app);
        state.close().await.unwrap();
    }

    #[tokio::test]
    async fn native_appearance_rejects_mutation_in_synthetic_mode() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);
        let path = "/api/v1/settings/webui.appearance";
        assert_eq!(
            send(
                &app,
                Method::POST,
                path,
                r#"{"request_id":"test","value":"dark"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::METHOD_NOT_ALLOWED
        );
        assert_eq!(
            send(
                &app,
                Method::DELETE,
                path,
                r#"{"request_id":"test"}"#,
                TEST_HOST,
                None
            )
            .await
            .status(),
            StatusCode::METHOD_NOT_ALLOWED
        );
        state.close().await.unwrap();
    }

    #[tokio::test]
    async fn durable_batch_rolls_back_if_receipt_insert_fails() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("native");
        let state = open_durable_profile(path.clone()).unwrap();
        assert!(open_durable_profile(path.clone()).is_err());
        let app = router(state.clone(), TEST_PORT);
        let bucket_path = "/api/v1/buckets/test-native";
        let body = r#"{"client":"test","type":"test","hostname":"!local"}"#;
        assert_eq!(
            send(&app, Method::POST, bucket_path, body, TEST_HOST, None)
                .await
                .status(),
            StatusCode::OK
        );
        drop(app);
        state.close().await.unwrap();
        drop(state);
        let conn = rusqlite::Connection::open(path.join("engine.sqlite3")).unwrap();
        conn.execute_batch("CREATE TRIGGER test_fail_receipt BEFORE INSERT ON aw_v1_receipts BEGIN SELECT RAISE(ABORT, 'test receipt failure'); END;").unwrap();
        drop(conn);

        let state = open_durable_profile(path.clone()).unwrap();
        let app = router(state.clone(), TEST_PORT);
        let events_path = format!("{bucket_path}/events");
        let count_path = format!("{events_path}/count");
        let receipt_path = format!("{bucket_path}/receipts/test-id");
        let payload = json!({"request_id":"test-id","events":[{"timestamp":"2025-01-01T00:00:00Z","duration":0,"data":{"value":1}},{"timestamp":"2025-01-01T00:00:01Z","duration":0,"data":{"value":2}}]}).to_string();
        assert_eq!(
            send(&app, Method::POST, &events_path, &payload, TEST_HOST, None)
                .await
                .status(),
            StatusCode::SERVICE_UNAVAILABLE
        );
        assert_eq!(
            response_json(send(&app, Method::GET, &count_path, "", TEST_HOST, None).await).await
                ["count"],
            0
        );
        assert_eq!(
            send(&app, Method::GET, &receipt_path, "", TEST_HOST, None)
                .await
                .status(),
            StatusCode::NOT_FOUND
        );
        drop(app);
        state.close().await.unwrap();
        drop(state);
        let conn = rusqlite::Connection::open(path.join("engine.sqlite3")).unwrap();
        conn.execute_batch("DROP TRIGGER test_fail_receipt;")
            .unwrap();
        drop(conn);

        let state = open_durable_profile(path).unwrap();
        let app = router(state.clone(), TEST_PORT);
        let response = send(&app, Method::POST, &events_path, &payload, TEST_HOST, None).await;
        assert_eq!(response.status(), StatusCode::OK);
        let receipt = response_json(response).await;
        assert_eq!(receipt["durable"], true);
        assert_eq!(receipt["receipt"]["event_ids"].as_array().unwrap().len(), 2);
        assert_eq!(
            response_json(send(&app, Method::POST, &events_path, &payload, TEST_HOST, None).await)
                .await,
            receipt
        );
        assert_eq!(
            response_json(send(&app, Method::GET, &count_path, "", TEST_HOST, None).await).await
                ["count"],
            2
        );
        drop(app);
        state.close().await.unwrap();
    }

    fn temporary_database_path(label: &str) -> PathBuf {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("system clock")
            .as_nanos();
        std::env::temp_dir().join(format!(
            "aw-engine-{label}-{}-{nonce}.sqlite",
            std::process::id()
        ))
    }

    fn test_bucket(id: &str) -> Bucket {
        let created = DateTime::parse_from_rfc3339("2025-01-01T00:00:00Z")
            .expect("fixed timestamp")
            .with_timezone(&Utc);
        Bucket {
            bid: None,
            id: id.to_owned(),
            _type: "synthetic".to_owned(),
            client: "aw-engine-test".to_owned(),
            hostname: "synthetic".to_owned(),
            created: Some(created),
            data: serde_json::Map::new(),
            metadata: BucketMetadata::default(),
            events: None,
            last_updated: None,
        }
    }

    fn remove_temporary_database(path: &Path) {
        let _ = std::fs::remove_file(path);
        for suffix in ["-wal", "-shm"] {
            let mut sidecar = path.as_os_str().to_os_string();
            sidecar.push(suffix);
            let _ = std::fs::remove_file(PathBuf::from(sidecar));
        }
    }

    #[tokio::test]
    async fn router_preserves_versioned_api_and_uses_configured_root() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);

        let root = send(&app, Method::GET, "/", "", TEST_HOST, None).await;
        #[cfg(not(feature = "embedded-webui"))]
        {
            assert_eq!(root.status(), StatusCode::NOT_FOUND);
            assert_eq!(response_json(root).await["error"]["code"], "not_found");
        }
        #[cfg(feature = "embedded-webui")]
        {
            assert_eq!(root.status(), StatusCode::OK);
            assert_eq!(root.headers()[CONTENT_TYPE], "text/html; charset=utf-8");
        }

        let legacy = send(&app, Method::GET, "/api/0/info", "", TEST_HOST, None).await;
        assert_eq!(legacy.status(), StatusCode::NOT_FOUND);

        let write = send(&app, Method::POST, "/api/v1/buckets", "{}", TEST_HOST, None).await;
        assert_eq!(write.status(), StatusCode::METHOD_NOT_ALLOWED);
        assert_eq!(
            response_json(write).await["error"]["code"],
            "method_not_allowed"
        );

        let buckets = send(&app, Method::GET, "/api/v1/buckets", "", TEST_HOST, None).await;
        assert_eq!(
            response_json(buckets).await["buckets"]
                .as_object()
                .unwrap()
                .len(),
            1
        );
        state.close().await.expect("close synthetic datastore");
    }

    #[tokio::test]
    async fn health_and_info_follow_the_v1_contract() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);

        let health = send(&app, Method::GET, "/api/v1/health", "", TEST_HOST, None).await;
        assert_eq!(health.status(), StatusCode::OK);
        assert_eq!(
            response_json(health).await,
            json!({ "api_version": "v1", "status": "ok" })
        );

        let info = send(&app, Method::GET, "/api/v1/info", "", TEST_HOST, None).await;
        assert_eq!(info.status(), StatusCode::OK);
        let body = response_json(info).await;
        assert_eq!(body["api_version"], "v1");
        assert_eq!(body["mode"], DATA_MODE);
        assert_eq!(body["product_version"], product_version());
        #[cfg(feature = "embedded-webui")]
        assert_eq!(body["webui_build_id"], webui::build_identity());
        #[cfg(not(feature = "embedded-webui"))]
        assert!(body["webui_build_id"].is_null());
        assert_eq!(body["server"]["hostname"], "aw-engine-synthetic");
        assert_eq!(
            body["server"]["version"],
            format!("v{} (aw-engine)", product_version())
        );
        assert_eq!(body["server"]["testing"], true);
        assert_eq!(body["server"]["profile"], DATA_MODE);
        assert_eq!(body["server"]["device_id"], DATA_MODE);
        state.close().await.expect("close synthetic datastore");
    }

    #[tokio::test]
    async fn read_routes_return_the_seeded_datastore_state() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);

        let buckets = send(&app, Method::GET, "/api/v1/buckets", "", TEST_HOST, None).await;
        let buckets = response_json(buckets).await;
        assert_eq!(buckets["mode"], DATA_MODE);
        assert_eq!(
            buckets["buckets"]["aw-engine.synthetic"]["type"],
            "synthetic"
        );

        let bucket = send(
            &app,
            Method::GET,
            "/api/v1/buckets/aw-engine.synthetic",
            "",
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(
            response_json(bucket).await["bucket"]["id"],
            "aw-engine.synthetic"
        );

        let events = send(
            &app,
            Method::GET,
            "/api/v1/buckets/aw-engine.synthetic/events",
            "",
            TEST_HOST,
            None,
        )
        .await;
        let events = response_json(events).await;
        assert_eq!(events["events"].as_array().unwrap().len(), 2);
        let event_id = events["events"][0]["id"].as_i64().expect("stored event id");

        let count = send(
            &app,
            Method::GET,
            "/api/v1/buckets/aw-engine.synthetic/events/count",
            "",
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(response_json(count).await["count"], 2);

        let event = send(
            &app,
            Method::GET,
            &format!("/api/v1/buckets/aw-engine.synthetic/events/{event_id}"),
            "",
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(response_json(event).await["event"]["id"], event_id);
        state.close().await.expect("close synthetic datastore");
    }

    #[tokio::test]
    async fn event_pages_preserve_order_and_range_without_duplicate_rows() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);
        let path = "/api/v1/buckets/aw-engine.synthetic/events";
        let first = response_json(
            send(
                &app,
                Method::GET,
                &format!("{path}?limit=1"),
                "",
                TEST_HOST,
                None,
            )
            .await,
        )
        .await;
        assert_eq!(first["events"][0]["data"]["app"], "synthetic-browser");
        let cursor = first["next_cursor"].as_str().unwrap();
        let second = response_json(
            send(
                &app,
                Method::GET,
                &format!("{path}?limit=1&cursor={cursor}"),
                "",
                TEST_HOST,
                None,
            )
            .await,
        )
        .await;
        assert_eq!(second["events"][0]["data"]["app"], "synthetic-editor");
        assert!(second["next_cursor"].is_null());
        let range = "start=2025-01-01T00:00:10Z&end=2025-01-01T00:00:20Z";
        let result = response_json(
            send(
                &app,
                Method::GET,
                &format!("{path}?{range}"),
                "",
                TEST_HOST,
                None,
            )
            .await,
        )
        .await;
        assert_eq!(result["events"].as_array().unwrap().len(), 1);
        assert_eq!(result["events"][0]["duration"], 30.0);
        let count = response_json(
            send(
                &app,
                Method::GET,
                &format!("{path}/count?{range}"),
                "",
                TEST_HOST,
                None,
            )
            .await,
        )
        .await;
        assert_eq!(count["count"], 1);
        for invalid in [
            "limit=0",
            "limit=-1",
            "limit=101",
            "limit=NaN",
            "cursor=bad",
            "start=invalid",
            "start=2025-01-02T00:00:00Z&end=2025-01-01T00:00:00Z",
        ] {
            let response = send(
                &app,
                Method::GET,
                &format!("{path}?{invalid}"),
                "",
                TEST_HOST,
                None,
            )
            .await;
            assert_eq!(response.status(), StatusCode::BAD_REQUEST, "{invalid}");
            assert_eq!(
                response_json(response).await["error"]["code"],
                "bad_request"
            );
        }
        state.close().await.unwrap();
    }

    #[tokio::test]
    async fn query_dsl_runs_against_the_synthetic_datastore() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);
        let body = json!({
            "timeperiods": ["2025-01-01T00:00:00Z/2025-01-02T00:00:00Z"],
            "query": ["events = query_bucket(\"aw-engine.synthetic\"); RETURN = events;"]
        })
        .to_string();

        let response = send(&app, Method::POST, "/api/v1/query", &body, TEST_HOST, None).await;
        assert_eq!(response.status(), StatusCode::OK);
        let body = response_json(response).await;
        assert_eq!(body["api_version"], "v1");
        assert_eq!(body["results"][0].as_array().unwrap().len(), 2);
        state.close().await.expect("close synthetic datastore");
    }

    #[tokio::test]
    async fn errors_have_stable_json_envelopes() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);

        let missing = send(
            &app,
            Method::GET,
            "/api/v1/buckets/missing",
            "",
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(missing.status(), StatusCode::NOT_FOUND);
        assert_eq!(response_json(missing).await["error"]["code"], "not_found");

        let malformed = send(
            &app,
            Method::POST,
            "/api/v1/query",
            "{bad json",
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(malformed.status(), StatusCode::BAD_REQUEST);
        assert_eq!(
            response_json(malformed).await["error"]["code"],
            "bad_request"
        );

        let invalid_query = send(
            &app,
            Method::POST,
            "/api/v1/query",
            &json!({
                "timeperiods": ["2025-01-01T00:00:00Z/2025-01-02T00:00:00Z"],
                "query": [")"]
            })
            .to_string(),
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(invalid_query.status(), StatusCode::UNPROCESSABLE_ENTITY);
        assert_eq!(
            response_json(invalid_query).await["error"]["code"],
            "invalid_query"
        );
        state.close().await.expect("close synthetic datastore");
    }

    #[tokio::test]
    async fn host_and_origin_are_restricted_to_the_bound_loopback_origin() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);

        let missing_host = app
            .clone()
            .oneshot(
                HttpRequest::builder()
                    .method(Method::GET)
                    .uri("/api/v1/health")
                    .body(Body::empty())
                    .expect("request without Host"),
            )
            .await
            .expect("router response");
        assert_eq!(missing_host.status(), StatusCode::BAD_REQUEST);

        let invalid_host = send(
            &app,
            Method::GET,
            "/api/v1/health",
            "",
            "192.0.2.1:5600",
            None,
        )
        .await;
        assert_eq!(invalid_host.status(), StatusCode::BAD_REQUEST);
        assert_eq!(
            response_json(invalid_host).await["error"]["code"],
            "invalid_host"
        );

        let invalid_origin = send(
            &app,
            Method::GET,
            "/api/v1/health",
            "",
            TEST_HOST,
            Some("https://example.invalid"),
        )
        .await;
        assert_eq!(invalid_origin.status(), StatusCode::FORBIDDEN);
        assert_eq!(
            response_json(invalid_origin).await["error"]["code"],
            "invalid_origin"
        );

        let mismatched_origin = send(
            &app,
            Method::GET,
            "/api/v1/health",
            "",
            TEST_HOST,
            Some("http://localhost:5600"),
        )
        .await;
        assert_eq!(mismatched_origin.status(), StatusCode::FORBIDDEN);

        let same_origin = send(
            &app,
            Method::GET,
            "/api/v1/health",
            "",
            TEST_HOST,
            Some("http://127.0.0.1:5600"),
        )
        .await;
        assert_eq!(same_origin.status(), StatusCode::OK);
        state.close().await.expect("close synthetic datastore");
    }

    #[tokio::test]
    async fn request_body_and_concurrency_limits_fail_closed() {
        let state = test_state().await;
        let app = router(state.clone(), TEST_PORT);
        let oversized_body = "x".repeat(MAX_REQUEST_BODY_BYTES + 1);
        let oversized = send(
            &app,
            Method::POST,
            "/api/v1/query",
            &oversized_body,
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(oversized.status(), StatusCode::PAYLOAD_TOO_LARGE);

        let held_permits = (0..MAX_CONCURRENT_REQUESTS)
            .map(|_| {
                state
                    .request_slots
                    .clone()
                    .try_acquire_owned()
                    .expect("request permit")
            })
            .collect::<Vec<_>>();
        let overloaded = send(&app, Method::GET, "/api/v1/health", "", TEST_HOST, None).await;
        assert_eq!(overloaded.status(), StatusCode::SERVICE_UNAVAILABLE);
        drop(held_permits);

        let too_many_periods = json!({
            "timeperiods": [
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z",
                "2025-01-01T00:00:00Z/2025-01-02T00:00:00Z"
            ],
            "query": ["RETURN = 1;"]
        })
        .to_string();
        let bounded_query = send(
            &app,
            Method::POST,
            "/api/v1/query",
            &too_many_periods,
            TEST_HOST,
            None,
        )
        .await;
        assert_eq!(bounded_query.status(), StatusCode::UNPROCESSABLE_ENTITY);
        state.close().await.expect("close synthetic datastore");
    }

    #[test]
    fn query_response_serialization_enforces_the_response_limit() {
        let payload = "x".repeat(MAX_RESPONSE_BYTES + 1);
        assert!(bounded_json_response(&payload).is_err());
    }

    #[test]
    fn read_only_open_does_not_create_a_missing_database() {
        let path = temporary_database_path("missing");
        assert!(!path.exists());

        let result = open_read_only_datastore(path.to_string_lossy().into_owned());
        assert!(result.is_err());
        assert!(!path.exists());
    }

    #[test]
    fn read_only_open_refuses_sqlite_sidecars_without_mutating_them() {
        let temporary = tempfile::tempdir().unwrap();
        let path = temporary.path().join("snapshot.sqlite");
        create_quiescent_fixture(&path, "synthetic");
        let original = std::fs::read(&path).unwrap();
        for suffix in ["-wal", "-shm", "-journal"] {
            let mut sidecar = path.as_os_str().to_os_string();
            sidecar.push(suffix);
            let sidecar = PathBuf::from(sidecar);
            std::fs::write(&sidecar, b"synthetic sidecar").unwrap();
            let error = open_read_only_datastore(path.to_string_lossy().into_owned()).unwrap_err();
            assert_eq!(error.kind(), io::ErrorKind::InvalidData);
            assert_eq!(std::fs::read(&sidecar).unwrap(), b"synthetic sidecar");
            assert_eq!(std::fs::read(&path).unwrap(), original);
            std::fs::remove_file(sidecar).unwrap();
        }
        open_read_only_datastore(path.to_string_lossy().into_owned())
            .unwrap()
            .close();
    }

    #[tokio::test]
    async fn existing_database_is_served_read_only_without_migration_or_writes() {
        let path = temporary_database_path("read-only");
        let path_string = path.to_string_lossy().into_owned();
        create_quiescent_fixture(&path, "existing.synthetic");

        let original_bytes = std::fs::read(&path).expect("read fixture database");
        let datastore = open_read_only_datastore(path_string).expect("open existing DB read-only");
        let write_attempt = datastore.create_bucket(&test_bucket("must-not-be-created"));
        assert!(write_attempt.is_err());

        let state = AppState::read_only(datastore);
        let app = router(state.clone(), TEST_PORT);
        let buckets = send(&app, Method::GET, "/api/v1/buckets", "", TEST_HOST, None).await;
        assert_eq!(buckets.status(), StatusCode::OK);
        let buckets = response_json(buckets).await;
        assert_eq!(buckets["mode"], "read_only");
        assert_eq!(buckets["buckets"].as_object().unwrap().len(), 1);
        assert!(buckets["buckets"].get("must-not-be-created").is_none());

        let info = send(&app, Method::GET, "/api/v1/info", "", TEST_HOST, None).await;
        let info = response_json(info).await;
        assert_eq!(info["mode"], "read_only");
        assert_eq!(info["server"]["testing"], false);

        state.close().await.expect("close read-only datastore");
        let final_bytes = std::fs::read(&path).expect("read fixture database after requests");
        assert_eq!(original_bytes, final_bytes);
        remove_temporary_database(&path);
    }

    fn create_quiescent_fixture(path: &Path, id: &str) {
        // Прямое создание fixture не запускает фоновый quick_check,
        // который мог бы создавать sidecars после закрытия writer.
        let conn = rusqlite::Connection::open(path).unwrap();
        let mut datastore = aw_datastore::DatastoreInstance::new(&conn, true).unwrap();
        datastore.create_bucket(&conn, test_bucket(id)).unwrap();
    }
}
