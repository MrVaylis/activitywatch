use super::*;
pub(super) mod archive;
use aw_datastore::{DurableImportBucket, DurableImportReceipt};
use serde_json::{Map, Value};

const MAX_IMPORT_BODY_BYTES: usize = 4 * 1024 * 1024;
const MAX_IMPORT_BUCKETS: usize = 128;
const MAX_IMPORT_EVENTS: usize = 4096;
const MAX_DELETE_EVENTS: usize = 128;
// Leave headroom for f64 seconds conversion and JSON round-trip rounding.
// Longer CAS durations must carry their exact nanosecond representation.
const MAX_NUMERIC_CAS_DURATION_NS: i64 = 1 << 50;

pub(super) fn v1_extra_routes(prefix: &str) -> Router<AppState> {
    Router::new()
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/events/delete"),
            post(delete_events),
        )
        .route(
            &format!("{prefix}/import"),
            post(import_buckets).layer(axum::extract::DefaultBodyLimit::max(MAX_IMPORT_BODY_BYTES)),
        )
        .route(
            &format!("{prefix}/import/receipts/{{request_id}}"),
            get(import_receipt),
        )
        .route(&format!("{prefix}/export"), get(export_all))
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/export"),
            get(export_bucket),
        )
        .route(
            &format!("{prefix}/buckets/{{bucket_id}}/export/csv"),
            get(export_csv),
        )
        .route(&format!("{prefix}/log"), get(diagnostics))
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct UpdateBucketRequest {
    request_id: String,
    client: String,
    #[serde(rename = "type")]
    bucket_type: String,
    data: Map<String, Value>,
}

pub(super) async fn update_bucket(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    payload: Result<Json<UpdateBucketRequest>, JsonRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path(bucket) = path.map_err(|_| ApiError::bad_request())?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&bucket, 512)
        || !valid_key(&request.request_id, 64)
        || !valid_key(&request.client, 128)
        || !valid_key(&request.bucket_type, 128)
    {
        return Err(ApiError::bad_request());
    }
    let hash = fingerprint("bucket-update", &request)?;
    write_receipt(
        state,
        bucket,
        request.request_id,
        hash,
        DurableMutation::UpdateBucket {
            client: request.client,
            bucket_type: request.bucket_type,
            data: request.data,
        },
    )
    .await
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct MutationRequest {
    request_id: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ForceParams {
    force: u8,
}

fn require_force(params: Result<QueryParams<ForceParams>, QueryRejection>) -> Result<(), ApiError> {
    if params.map_err(|_| ApiError::bad_request())?.0.force != 1 {
        return Err(ApiError::bad_request());
    }
    Ok(())
}

pub(super) async fn delete_bucket(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    params: Result<QueryParams<ForceParams>, QueryRejection>,
    payload: Result<Json<MutationRequest>, JsonRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    require_force(params)?;
    let Path(bucket) = path.map_err(|_| ApiError::bad_request())?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&bucket, 512) || !valid_key(&request.request_id, 64) {
        return Err(ApiError::bad_request());
    }
    let hash = fingerprint("bucket-delete", &request)?;
    write_receipt(
        state,
        bucket,
        request.request_id,
        hash,
        DurableMutation::DeleteBucket,
    )
    .await
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct LegacyUpdateEventRequest {
    request_id: String,
    #[serde(deserialize_with = "deserialize_write_event")]
    event: Event,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ConditionalUpdateEventRequest {
    request_id: String,
    event: CasEvent,
    expected_event: CasEvent,
}

#[derive(Deserialize)]
#[serde(untagged)]
pub(super) enum UpdateEventRequest {
    Conditional(ConditionalUpdateEventRequest),
    Legacy(LegacyUpdateEventRequest),
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CasEvent {
    #[serde(default, deserialize_with = "optional_non_null")]
    id: Option<ImportEventId>,
    #[serde(default, deserialize_with = "optional_non_null")]
    id_str: Option<String>,
    timestamp: DateTime<Utc>,
    duration: f64,
    #[serde(default, deserialize_with = "optional_non_null")]
    duration_ns: Option<String>,
    #[serde(deserialize_with = "research_export::input_data")]
    data: Map<String, Value>,
}

impl CasEvent {
    fn into_event(self, expected: bool) -> Result<Event, ApiError> {
        let precise = self.duration_ns.is_some();
        let event = InputEvent {
            id: self.id,
            id_str: self.id_str,
            timestamp: self.timestamp,
            duration: Some(self.duration),
            duration_ns: self.duration_ns,
            data: self.data,
        }
        .into_event()?;
        if (expected && event.id.is_none())
            || (!precise
                && event.duration >= ChronoDuration::nanoseconds(MAX_NUMERIC_CAS_DURATION_NS))
        {
            return Err(ApiError::bad_request());
        }
        Ok(event)
    }
}

fn event_fingerprint_fields(
    event: &Event,
) -> (
    Option<i64>,
    &DateTime<Utc>,
    Option<i64>,
    &Map<String, Value>,
) {
    (
        event.id,
        &event.timestamp,
        event.duration.num_nanoseconds(),
        &event.data,
    )
}

/// Preserve the existing numeric id and seconds while adding exact decimal
/// fields for clients that cannot represent all i64 values as JSON numbers.
#[derive(Serialize)]
struct NativeEventWire<'a> {
    #[serde(flatten)]
    event: &'a Event,
    id_str: String,
    duration_ns: String,
}

impl<'a> NativeEventWire<'a> {
    fn new<E: serde::ser::Error>(event: &'a Event) -> Result<Self, E> {
        Ok(Self {
            event,
            id_str: event
                .id
                .ok_or_else(|| E::custom("stored event has no ID"))?
                .to_string(),
            duration_ns: event
                .duration
                .num_nanoseconds()
                .ok_or_else(|| E::custom("stored event duration is out of range"))?
                .to_string(),
        })
    }
}

pub(super) fn serialize_native_event<S: serde::Serializer>(
    event: &Event,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    NativeEventWire::new::<S::Error>(event)?.serialize(serializer)
}

pub(super) fn serialize_native_events<S: serde::Serializer>(
    events: &[Event],
    serializer: S,
) -> Result<S::Ok, S::Error> {
    use serde::ser::SerializeSeq;
    let mut sequence = serializer.serialize_seq(Some(events.len()))?;
    for event in events {
        sequence.serialize_element(&NativeEventWire::new::<S::Error>(event)?)?;
    }
    sequence.end()
}

pub(super) async fn update_event(
    State(state): State<AppState>,
    path: Result<Path<(String, i64)>, PathRejection>,
    payload: Result<Json<UpdateEventRequest>, JsonRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    let Path((bucket, id)) = path.map_err(|_| ApiError::bad_request())?;
    if id <= 0 || !valid_key(&bucket, 512) {
        return Err(ApiError::bad_request());
    }
    let (request_id, hash, mutation) = match payload.map_err(map_json_rejection)?.0 {
        UpdateEventRequest::Legacy(mut request) => {
            if !valid_key(&request.request_id, 64)
                || request.event.id.is_some_and(|body_id| body_id != id)
            {
                return Err(ApiError::bad_request());
            }
            request.event.id = None;
            if !valid_event(&request.event) {
                return Err(ApiError::bad_request());
            }
            request.event.id = Some(id);
            let hash = write_fingerprint(
                "event-update",
                &request,
                std::slice::from_ref(&request.event),
            )?;
            (
                request.request_id,
                hash,
                DurableMutation::UpdateEvent(request.event),
            )
        }
        UpdateEventRequest::Conditional(request) => {
            let mut event = request.event.into_event(false)?;
            if !valid_key(&request.request_id, 64) || event.id.is_some_and(|body_id| body_id != id)
            {
                return Err(ApiError::bad_request());
            }
            event.id = Some(id);
            let expected_event = request.expected_event.into_event(true)?;
            let hash = fingerprint(
                "event-update-cas",
                &(
                    &request.request_id,
                    event_fingerprint_fields(&event),
                    event_fingerprint_fields(&expected_event),
                ),
            )?;
            (
                request.request_id,
                hash,
                DurableMutation::CompareAndUpdateEvent {
                    event,
                    expected_event,
                },
            )
        }
    };
    write_receipt(state, bucket, request_id, hash, mutation).await
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct DeleteEventRequest {
    request_id: String,
    #[serde(default, deserialize_with = "optional_non_null")]
    expected_event: Option<CasEvent>,
}

pub(super) async fn delete_event(
    State(state): State<AppState>,
    path: Result<Path<(String, i64)>, PathRejection>,
    params: Result<QueryParams<ForceParams>, QueryRejection>,
    payload: Result<Json<DeleteEventRequest>, JsonRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    require_force(params)?;
    let Path((bucket, id)) = path.map_err(|_| ApiError::bad_request())?;
    let request = payload.map_err(map_json_rejection)?.0;
    if let Some(expected) = request.expected_event {
        if id <= 0 || !valid_key(&bucket, 512) || !valid_key(&request.request_id, 64) {
            return Err(ApiError::bad_request());
        }
        let expected_event = expected.into_event(true)?;
        let hash = fingerprint(
            "event-delete-cas",
            &(id, event_fingerprint_fields(&expected_event)),
        )?;
        return write_receipt(
            state,
            bucket,
            request.request_id,
            hash,
            DurableMutation::CompareAndDeleteEvent {
                event_id: id,
                expected_event,
            },
        )
        .await;
    }
    delete_selected(state, bucket, request.request_id, vec![id]).await
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DeleteEventsRequest {
    request_id: String,
    event_ids: Vec<String>,
}

async fn delete_events(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    params: Result<QueryParams<ForceParams>, QueryRejection>,
    payload: Result<Json<DeleteEventsRequest>, JsonRejection>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    require_durable(&state)?;
    require_force(params)?;
    let Path(bucket) = path.map_err(|_| ApiError::bad_request())?;
    let request = payload.map_err(map_json_rejection)?.0;
    let ids = request
        .event_ids
        .iter()
        .map(|value| {
            let id = value.parse::<i64>().map_err(|_| ApiError::bad_request())?;
            if id.to_string() != *value {
                return Err(ApiError::bad_request());
            }
            Ok(id)
        })
        .collect::<Result<Vec<_>, ApiError>>()?;
    delete_selected(state, bucket, request.request_id, ids).await
}

async fn delete_selected(
    state: AppState,
    bucket: String,
    request_id: String,
    mut ids: Vec<i64>,
) -> Result<Json<ReceiptResponse>, ApiError> {
    if !valid_key(&bucket, 512)
        || !valid_key(&request_id, 64)
        || ids.is_empty()
        || ids.len() > MAX_DELETE_EVENTS
        || ids.iter().any(|id| *id <= 0)
    {
        return Err(ApiError::bad_request());
    }
    ids.sort_unstable();
    if ids.windows(2).any(|pair| pair[0] == pair[1]) {
        return Err(ApiError::bad_request());
    }
    let hash = fingerprint("events-delete", &ids)?;
    write_receipt(
        state,
        bucket,
        request_id,
        hash,
        DurableMutation::DeleteEvents(ids),
    )
    .await
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct ImportBucket {
    id: String,
    #[serde(rename = "type")]
    bucket_type: String,
    client: String,
    hostname: String,
    created: Option<DateTime<Utc>>,
    #[serde(default)]
    data: Map<String, Value>,
    #[serde(default)]
    metadata: Option<ImportMetadata>,
    last_updated: Option<DateTime<Utc>>,
    name: Option<String>,
    events: Vec<InputEvent>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct ImportMetadata {
    start: Option<DateTime<Utc>>,
    end: Option<DateTime<Utc>>,
}

#[derive(Deserialize, Serialize)]
#[serde(untagged)]
enum ImportEventId {
    Decimal(String),
    Integer(i64),
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct InputEvent {
    id: Option<ImportEventId>,
    #[serde(
        default,
        deserialize_with = "optional_non_null",
        skip_serializing_if = "Option::is_none"
    )]
    id_str: Option<String>,
    timestamp: DateTime<Utc>,
    #[serde(default, deserialize_with = "optional_non_null")]
    duration: Option<f64>,
    #[serde(default, deserialize_with = "optional_non_null")]
    duration_ns: Option<String>,
    #[serde(deserialize_with = "research_export::input_data")]
    data: Map<String, Value>,
}

pub(super) fn optional_non_null<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: serde::Deserializer<'de>,
    T: Deserialize<'de>,
{
    T::deserialize(deserializer).map(Some)
}

fn decimal_i64(value: &str) -> Result<i64, ApiError> {
    let number = value.parse::<i64>().map_err(|_| ApiError::bad_request())?;
    if number.to_string() != value {
        return Err(ApiError::bad_request());
    }
    Ok(number)
}

impl InputEvent {
    fn into_event(self) -> Result<Event, ApiError> {
        let id = self
            .id
            .map(|id| match id {
                ImportEventId::Integer(value) => Ok(value),
                ImportEventId::Decimal(value) => decimal_i64(&value),
            })
            .transpose()?;
        let exact_id = self.id_str.as_deref().map(decimal_i64).transpose()?;
        if id.zip(exact_id).is_some_and(|(id, exact)| id != exact)
            || self
                .duration
                .is_some_and(|seconds| !seconds.is_finite() || seconds < 0.0)
        {
            return Err(ApiError::bad_request());
        }
        let id = exact_id.or(id);
        if id.is_some_and(|id| id <= 0) {
            return Err(ApiError::bad_request());
        }
        let nanos = if let Some(exact) = &self.duration_ns {
            let exact = decimal_i64(exact)?;
            let expected = exact as f64 / 1_000_000_000.0;
            if self.duration.is_some_and(|seconds| {
                (seconds - expected).abs() > expected.abs().max(1.0) * f64::EPSILON
            }) {
                return Err(ApiError::bad_request());
            }
            exact
        } else {
            aw_models::seconds_to_nanos(self.duration.unwrap_or(0.0))
                .ok_or_else(ApiError::bad_request)?
        };
        let mut event = Event {
            id: None,
            timestamp: self.timestamp,
            duration: ChronoDuration::nanoseconds(nanos),
            data: self.data,
        };
        if !valid_event(&event) {
            return Err(ApiError::bad_request());
        }
        // Одна крупная запись не должна блокировать чтение всей страницы.
        // Оставляем место для служебных полей, точного ID и курсора.
        if serde_json::to_vec(&event.data)
            .map_err(|_| ApiError::bad_request())?
            .len()
            > MAX_EVENT_RESPONSE_BYTES - MAX_REQUEST_BODY_BYTES
        {
            return Err(ApiError::payload_too_large());
        }
        event.id = id;
        Ok(event)
    }
}

pub(super) fn deserialize_write_event<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> Result<Event, D::Error> {
    InputEvent::deserialize(deserializer)?
        .into_event()
        .map_err(|_| serde::de::Error::custom("invalid native event"))
}

pub(super) fn deserialize_write_events<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> Result<Vec<Event>, D::Error> {
    Vec::<InputEvent>::deserialize(deserializer)?
        .into_iter()
        .map(|event| {
            event
                .into_event()
                .map_err(|_| serde::de::Error::custom("invalid native event"))
        })
        .collect()
}

// Сохраняем старые отпечатки для запросов без потери точности. Если JSON
// в секундах склеивает разные наносекунды, добавляем точные значения.
pub(super) fn write_fingerprint<T: Serialize>(
    kind: &str,
    request: &T,
    events: &[Event],
) -> Result<String, ApiError> {
    let nanos = events
        .iter()
        .map(|event| {
            event
                .duration
                .num_nanoseconds()
                .ok_or_else(ApiError::bad_request)
        })
        .collect::<Result<Vec<_>, _>>()?;
    if nanos
        .iter()
        .any(|&ns| aw_models::seconds_to_nanos(ns as f64 / 1e9) != Some(ns))
    {
        fingerprint(kind, &(request, nanos))
    } else {
        fingerprint(kind, request)
    }
}

// Duplicate object keys are invalid, even if they would deserialize to the
// same bucket. A normal map deserializer would silently overwrite the first.
fn unique_buckets<'de, D>(deserializer: D) -> Result<BTreeMap<String, ImportBucket>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    struct Visitor;
    impl<'de> serde::de::Visitor<'de> for Visitor {
        type Value = BTreeMap<String, ImportBucket>;
        fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            formatter.write_str("a map of unique buckets")
        }
        fn visit_map<A: serde::de::MapAccess<'de>>(
            self,
            mut map: A,
        ) -> Result<Self::Value, A::Error> {
            let mut buckets = BTreeMap::new();
            while let Some((key, value)) = map.next_entry()? {
                if buckets.len() >= MAX_IMPORT_BUCKETS || buckets.insert(key, value).is_some() {
                    return Err(serde::de::Error::custom("invalid import bucket map"));
                }
            }
            Ok(buckets)
        }
    }
    deserializer.deserialize_map(Visitor)
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct ImportRequest {
    request_id: String,
    #[serde(deserialize_with = "unique_buckets")]
    buckets: BTreeMap<String, ImportBucket>,
}

#[derive(Serialize)]
struct ImportResponse {
    api_version: &'static str,
    mode: &'static str,
    durable: bool,
    receipt: DurableImportReceipt,
}

fn typed_bucket(id: String, input: ImportBucket) -> Result<DurableImportBucket, ApiError> {
    if id != input.id || input.name.is_some() {
        return Err(ApiError::bad_request());
    }
    let events = input
        .events
        .into_iter()
        .map(InputEvent::into_event)
        .collect::<Result<Vec<_>, _>>()?;
    let item = DurableImportBucket {
        bucket: Bucket {
            bid: None,
            id,
            _type: input.bucket_type,
            client: input.client,
            hostname: input.hostname,
            created: input.created,
            data: input.data,
            metadata: input
                .metadata
                .map(|metadata| BucketMetadata {
                    start: metadata.start,
                    end: metadata.end,
                })
                .unwrap_or_default(),
            events: None,
            last_updated: input.last_updated,
        },
        events,
    };
    item.validate().map_err(map_datastore_error)?;
    if research_edition() && !research_export::valid_batch(&item.bucket, &item.events) {
        return Err(ApiError::bad_request());
    }
    Ok(item)
}

async fn import_buckets(
    State(state): State<AppState>,
    payload: Result<Json<ImportRequest>, JsonRejection>,
) -> Result<Json<ImportResponse>, ApiError> {
    require_durable(&state)?;
    let request = payload.map_err(map_json_rejection)?.0;
    if !valid_key(&request.request_id, 64)
        || request
            .buckets
            .values()
            .map(|b| b.events.len())
            .sum::<usize>()
            > MAX_IMPORT_EVENTS
    {
        return Err(ApiError::bad_request());
    }
    let hash = fingerprint("import", &request)?;
    let mut buckets = Vec::with_capacity(request.buckets.len());
    for (id, input) in request.buckets {
        buckets.push(typed_bucket(id, input)?);
    }
    let receipt = datastore_call(&state, move |datastore| {
        datastore.durable_import(&request.request_id, &hash, buckets)
    })
    .await?;
    Ok(Json(ImportResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        durable: true,
        receipt,
    }))
}

async fn import_receipt(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Json<ImportResponse>, ApiError> {
    require_durable(&state)?;
    let Path(request_id) = path.map_err(|_| ApiError::bad_request())?;
    if !valid_key(&request_id, 64) {
        return Err(ApiError::bad_request());
    }
    let receipt = datastore_call(&state, move |datastore| {
        datastore.get_durable_import_receipt(&request_id)
    })
    .await?;
    Ok(Json(ImportResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        durable: true,
        receipt,
    }))
}

fn export_payload(bytes: Vec<u8>) -> Result<Vec<u8>, ApiError> {
    if !research_edition() {
        return Ok(bytes);
    }
    research_export::sanitize(bytes).map_err(|_| {
        ApiError::new(
            StatusCode::CONFLICT,
            "research_export_refused",
            "Export contains unsupported or unfiltered study data",
        )
    })
}

async fn export_all(State(state): State<AppState>) -> Result<Response, ApiError> {
    let bytes = datastore_call(&state, |datastore| datastore.native_export(None)).await?;
    Ok(download(
        export_payload(bytes)?,
        "application/json; charset=utf-8",
        "aw-buckets-export.json",
    ))
}

async fn export_bucket(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Response, ApiError> {
    let Path(bucket) = path.map_err(|_| ApiError::bad_request())?;
    let bytes = datastore_call(&state, move |datastore| {
        datastore.native_export(Some(&bucket))
    })
    .await?;
    Ok(download(
        export_payload(bytes)?,
        "application/json; charset=utf-8",
        "aw-bucket-export.json",
    ))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CsvParams {
    start: Option<DateTime<Utc>>,
    end: Option<DateTime<Utc>>,
    limit: Option<u64>,
}

async fn export_csv(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    params: Result<QueryParams<CsvParams>, QueryRejection>,
) -> Result<Response, ApiError> {
    if research_edition() {
        return Err(ApiError::new(
            StatusCode::FORBIDDEN,
            "research_csv_disabled",
            "Research Edition permits sanitized JSON export only",
        ));
    }
    let Path(bucket) = path.map_err(|_| ApiError::bad_request())?;
    let params = params.map_err(|_| ApiError::bad_request())?.0;
    validate_event_range(params.start, params.end)?;
    if params
        .limit
        .is_some_and(|limit| limit > MAX_IMPORT_EVENTS as u64)
    {
        return Err(ApiError::bad_request());
    }
    let bytes = datastore_call(&state, move |datastore| {
        datastore.native_export_csv(&bucket, params.start, params.end, params.limit)
    })
    .await?;
    Ok(download(
        bytes,
        "text/csv; charset=utf-8",
        "aw-bucket-export.csv",
    ))
}

fn download(bytes: Vec<u8>, content_type: &'static str, filename: &'static str) -> Response {
    let mut response = Response::new(Body::from(bytes));
    let headers = response.headers_mut();
    if research_edition() {
        headers.insert(
            "x-aw-export-policy",
            HeaderValue::from_static("research-v1"),
        );
    }
    headers.insert(CONTENT_TYPE, HeaderValue::from_static(content_type));
    headers.insert(
        axum::http::header::CONTENT_DISPOSITION,
        HeaderValue::from_str(&format!("attachment; filename=\"{filename}\""))
            .expect("fixed download filename"),
    );
    headers.insert(
        axum::http::header::CACHE_CONTROL,
        HeaderValue::from_static("no-store"),
    );
    response
}

async fn diagnostics(State(state): State<AppState>) -> Json<Value> {
    let entries = state
        .diagnostics
        .lock()
        .map(|entries| entries.clone())
        .unwrap_or_default();
    Json(
        serde_json::json!({"api_version": API_VERSION, "mode": state.mode.as_str(), "entries": entries}),
    )
}
