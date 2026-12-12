//! Временные части живут только внутри экземпляра открытого профиля.
use super::*;
use axum::body::Bytes;
use axum::extract::DefaultBodyLimit;
use std::io::{Seek, SeekFrom};
use std::sync::atomic::{AtomicBool, Ordering};
use tokio::sync::OwnedSemaphorePermit;

const PART: usize = 2 * 1024 * 1024;
const TOTAL: usize = 256 * 1024 * 1024;
const TTL: Duration = Duration::from_secs(600);

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Part {
    bytes: usize,
    sha256: String,
    events: usize,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    format: String,
    parts: Vec<Part>,
}

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn invalid() -> ApiError {
    ApiError::new(
        StatusCode::UNPROCESSABLE_ENTITY,
        "invalid_archive",
        "Invalid archive manifest, part or event",
    )
}

fn unavailable() -> ApiError {
    ApiError::new(
        StatusCode::GONE,
        "archive_expired",
        "Archive expired or cancelled",
    )
}

fn limits() -> ApiError {
    ApiError::new(
        StatusCode::UNPROCESSABLE_ENTITY,
        "archive_limit",
        "Archive exceeds size or count limits",
    )
}

impl Manifest {
    fn check(&self) -> Result<(), ApiError> {
        if self.format != "awarchive-1" || self.parts.is_empty() {
            return Err(invalid());
        }
        if self.parts.len() > 4096 {
            return Err(limits());
        }
        let (mut bytes, mut events) = (0, 0);
        for p in &self.parts {
            if p.bytes == 0
                || p.sha256.len() != 64
                || !p
                    .sha256
                    .bytes()
                    .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
            {
                return Err(invalid());
            }
            if p.bytes > PART || p.events > MAX_IMPORT_EVENTS {
                return Err(limits());
            }
            bytes += p.bytes;
            events += p.events;
            if bytes > TOTAL || events > 1_000_000 {
                return Err(limits());
            }
        }
        Ok(())
    }

    fn encoded(&self) -> Result<String, ApiError> {
        self.check()?;
        serde_json::to_string(self).map_err(|_| invalid())
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chunk {
    #[serde(deserialize_with = "unique_buckets")]
    buckets: BTreeMap<String, ImportBucket>,
}

fn decode(bytes: &[u8], part: &Part) -> Result<DurableImportBucket, ApiError> {
    if part.bytes != bytes.len() || sha(bytes) != part.sha256 {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "archive_hash_mismatch",
            "Archive part checksum mismatch",
        ));
    }
    let mut chunk: Chunk = serde_json::from_slice(bytes).map_err(|_| invalid())?;
    if chunk.buckets.len() != 1 {
        return Err(invalid());
    }
    let (id, input) = chunk.buckets.pop_first().ok_or_else(invalid)?;
    if input.events.len() != part.events
        || input
            .events
            .iter()
            .any(|e| e.id.is_some() || e.id_str.is_some() || e.duration_ns.is_none())
        || input
            .metadata
            .as_ref()
            .is_some_and(|m| m.start.is_some() || m.end.is_some())
    {
        return Err(invalid());
    }
    typed_bucket(id, input).map_err(|error| {
        if error.status == StatusCode::PAYLOAD_TOO_LARGE {
            error
        } else {
            invalid()
        }
    })
}

struct Session {
    _permit: OwnedSemaphorePermit,
    file: File,
    manifest: Manifest,
    received: Option<usize>,
    started: Instant,
}

pub(crate) struct Sessions {
    slots: Arc<Semaphore>,
    items: Mutex<BTreeMap<String, Arc<Mutex<Session>>>>,
}

impl Default for Sessions {
    fn default() -> Self {
        Self {
            slots: Arc::new(Semaphore::new(2)),
            items: Mutex::default(),
        }
    }
}

impl Sessions {
    fn new_file(&self, manifest: Manifest, received: Option<usize>) -> Result<Session, ApiError> {
        Ok(Session {
            _permit: self
                .slots
                .clone()
                .try_acquire_owned()
                .map_err(|_| ApiError::overloaded())?,
            file: tempfile::tempfile().map_err(|_| ApiError::internal_error())?,
            manifest,
            received,
            started: Instant::now(),
        })
    }

    fn put(self: &Arc<Self>, mut session: Session) -> Result<Json<Value>, ApiError> {
        let manifest = session.manifest.encoded()?;
        let id: String = rusqlite::Connection::open_in_memory()
            .and_then(|db| db.query_row("SELECT lower(hex(randomblob(16)))", [], |row| row.get(0)))
            .map_err(|_| ApiError::internal_error())?;
        session.started = Instant::now();
        self.items
            .lock()
            .map_err(|_| ApiError::internal_error())?
            .insert(id.clone(), Arc::new(Mutex::new(session)));
        let weak = Arc::downgrade(self);
        let key = id.clone();
        tokio::spawn(async move {
            tokio::time::sleep(TTL).await;
            if let Some(sessions) = weak.upgrade() {
                if let Ok(mut items) = sessions.items.lock() {
                    items.remove(&key);
                }
            }
        });
        Ok(Json(
            serde_json::json!({"id":id, "manifest":manifest, "research":research_edition()}),
        ))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Selection {
    bucket: Option<String>,
}

struct Stop(Arc<AtomicBool>);
impl Drop for Stop {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Release);
    }
}

async fn export(
    State(state): State<AppState>,
    Json(query): Json<Selection>,
) -> Result<Json<Value>, ApiError> {
    require_durable(&state)?;
    let stop = Stop(Arc::default());
    let cancelled = stop.0.clone();
    let sessions = state.archives.clone();
    let session = tokio::task::spawn_blocking(move || {
        let mut session = state.archives.new_file(
            Manifest {
                format: "awarchive-1".into(),
                parts: vec![],
            },
            None,
        )?;
        let mut conn = rusqlite::Connection::open_with_flags(
            state
                .archive_db
                .as_ref()
                .ok_or_else(ApiError::internal_error)?,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .map_err(|_| ApiError::datastore_unavailable())?;
        let mut policy = research_export::ArchivePolicy::default();
        let mut failure = None;
        let mut total = 0;
        let mut events = 0;
        // Верхняя оценка времени снимка без открытия БД, очереди и передачи HTTP.
        let snapshot = Instant::now();
        let result = aw_datastore::export_archive(
            &mut conn,
            state.profile_id.as_deref().ok_or_else(unavailable)?,
            query.bucket.as_deref(),
            |bytes| {
                let append = || -> Result<(), ApiError> {
                    if cancelled.load(Ordering::Acquire)
                        || session.started.elapsed() > Duration::from_secs(115)
                    {
                        return Err(unavailable());
                    }
                    let bytes = if research_edition() {
                        policy.apply(bytes).map_err(|_| {
                            ApiError::new(
                                StatusCode::CONFLICT,
                                "research_export_refused",
                                "Archive contains unsupported study data",
                            )
                        })?
                    } else {
                        bytes
                    };
                    let mut chunk: Value = serde_json::from_slice(&bytes).map_err(|_| invalid())?;
                    let rows = chunk["buckets"]
                        .as_object_mut()
                        .and_then(|b| b.values_mut().next())
                        .and_then(|b| b["events"].as_array_mut())
                        .ok_or_else(invalid)?;
                    let count = rows.len();
                    // Переносимый P07 не переносит физические идентификаторы.
                    for event in rows {
                        event.as_object_mut().ok_or_else(invalid)?.remove("id");
                    }
                    let bytes = serde_json::to_vec(&chunk).map_err(|_| invalid())?;
                    events += count;
                    total += bytes.len();
                    if session.manifest.parts.len() == 4096
                        || events > 1_000_000
                        || total > TOTAL
                        || bytes.len() > PART
                        || count > MAX_IMPORT_EVENTS
                    {
                        return Err(limits());
                    }
                    let part = Part {
                        bytes: bytes.len(),
                        sha256: sha(&bytes),
                        events: count,
                    };
                    decode(&bytes, &part)?;
                    session
                        .file
                        .write_all(&bytes)
                        .map_err(|_| ApiError::internal_error())?;
                    session.manifest.parts.push(part);
                    Ok(())
                };
                append().map_err(|reason| {
                    failure = Some(reason);
                    DatastoreError::InvalidEvent("archive refused".into())
                })
            },
        );
        let snapshot_us = snapshot.elapsed().as_micros() as u64;
        result.map_err(|e| failure.unwrap_or_else(|| map_datastore_error(e)))?;
        drop(state);
        let mut response = sessions.put(session)?;
        response.0["snapshot_us"] = Value::from(snapshot_us);
        Ok::<_, ApiError>(response)
    })
    .await
    .map_err(|_| ApiError::internal_error())??;
    Ok(session)
}

async fn begin(
    State(state): State<AppState>,
    Json(manifest): Json<Manifest>,
) -> Result<Json<Value>, ApiError> {
    require_durable(&state)?;
    manifest.check()?;
    tokio::task::spawn_blocking(move || {
        state
            .archives
            .put(state.archives.new_file(manifest, Some(0))?)
    })
    .await
    .map_err(|_| ApiError::internal_error())?
}

async fn with_part<T: Send + 'static>(
    state: AppState,
    id: String,
    work: impl FnOnce(&mut Session) -> Result<T, ApiError> + Send + 'static,
) -> Result<T, ApiError> {
    let session = state
        .archives
        .items
        .lock()
        .map_err(|_| ApiError::internal_error())?
        .get(&id)
        .cloned()
        .ok_or_else(unavailable)?;
    tokio::task::spawn_blocking(move || {
        let mut session = session.try_lock().map_err(|_| ApiError::overloaded())?;
        if session.started.elapsed() >= TTL {
            return Err(unavailable());
        }
        work(&mut session)
    })
    .await
    .map_err(|_| ApiError::internal_error())?
}

async fn fetch(
    State(state): State<AppState>,
    Path((id, index)): Path<(String, usize)>,
) -> Result<Response, ApiError> {
    with_part(state, id, move |session| {
        if session.received.is_some() {
            return Err(unavailable());
        }
        let part = session.manifest.parts.get(index).ok_or_else(invalid)?;
        let offset = session.manifest.parts[..index]
            .iter()
            .map(|p| p.bytes as u64)
            .sum();
        let mut bytes = vec![0; part.bytes];
        session
            .file
            .seek(SeekFrom::Start(offset))
            .and_then(|_| session.file.read_exact(&mut bytes))
            .map_err(|_| ApiError::internal_error())?;
        if sha(&bytes) != part.sha256 {
            return Err(invalid());
        }
        Ok(download(
            bytes,
            "application/json; charset=utf-8",
            "aw-part.json",
        ))
    })
    .await
}

async fn upload(
    State(state): State<AppState>,
    Path((id, index)): Path<(String, usize)>,
    bytes: Bytes,
) -> Result<StatusCode, ApiError> {
    with_part(state, id, move |session| {
        let next = session.received.ok_or_else(invalid)?;
        let part = session.manifest.parts.get(index).ok_or_else(invalid)?;
        if index > next {
            return Err(invalid());
        }
        decode(&bytes, part)?;
        if index == next {
            let offset = session.manifest.parts[..index]
                .iter()
                .map(|p| p.bytes as u64)
                .sum();
            session
                .file
                .seek(SeekFrom::Start(offset))
                .and_then(|_| session.file.write_all(&bytes))
                .map_err(|_| ApiError::internal_error())?;
            session.received = Some(next + 1);
        }
        Ok(StatusCode::NO_CONTENT)
    })
    .await
}

async fn commit(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> Result<Json<Value>, ApiError> {
    require_durable(&state)?;
    let session = {
        let mut items = state
            .archives
            .items
            .lock()
            .map_err(|_| ApiError::internal_error())?;
        if items.get(&id).is_some_and(|s| Arc::strong_count(s) > 1) {
            return Err(ApiError::overloaded());
        }
        let entry = items.remove(&id).ok_or_else(unavailable)?;
        Arc::try_unwrap(entry)
            .map_err(|_| ApiError::overloaded())?
            .into_inner()
            .map_err(|_| ApiError::internal_error())?
    };
    if session.started.elapsed() >= TTL {
        return Err(unavailable());
    }
    if session.received != Some(session.manifest.parts.len()) {
        return Err(invalid());
    }
    let digest = sha(session.manifest.encoded()?.as_bytes());
    let receipt = digest.clone();
    let mut file = session.file;
    let expected = (
        session.manifest.parts.len(),
        session.manifest.parts.iter().map(|p| p.events).sum(),
    );
    let parts = session
        .manifest
        .parts
        .into_iter()
        .enumerate()
        .map(move |(index, part)| {
            if index == 0 {
                file.rewind()
                    .map_err(|_| DatastoreError::InternalError("Archive rewind failed".into()))?;
            }
            let mut bytes = vec![0; part.bytes];
            file.read_exact(&mut bytes)
                .map_err(|_| DatastoreError::InternalError("Archive read failed".into()))?;
            decode(&bytes, &part)
                .map_err(|_| DatastoreError::InvalidEvent("invalid archive".into()))
        });
    datastore_call(&state, move |db| db.import_archive(digest, expected, parts)).await?;
    Ok(Json(serde_json::json!({"durable":true,"receipt":receipt})))
}

async fn cancel(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> Result<StatusCode, ApiError> {
    // Изъятую для commit сессию уже нельзя подтвердить как отменённую.
    state
        .archives
        .items
        .lock()
        .map_err(|_| ApiError::internal_error())?
        .remove(&id)
        .ok_or_else(|| {
            ApiError::new(
                StatusCode::CONFLICT,
                "archive_not_cancellable",
                "Session expired or commit already started",
            )
        })?;
    Ok(StatusCode::NO_CONTENT)
}

async fn receipt(
    State(state): State<AppState>,
    Path(digest): Path<String>,
) -> Result<Json<Value>, ApiError> {
    require_durable(&state)?;
    if digest.len() != 64 || !digest.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(invalid());
    }
    let key = format!("archive:{digest}");
    datastore_call(&state, move |db| db.get_durable_import_receipt(&key)).await?;
    Ok(Json(serde_json::json!({"durable":true,"receipt":digest})))
}

pub(crate) fn routes(prefix: &str) -> Router<AppState> {
    use axum::routing::delete;
    Router::new()
        .route(
            &format!("{prefix}/archives/receipts/{{digest}}"),
            get(receipt),
        )
        .route(&format!("{prefix}/archives/export"), post(export))
        .route(
            &format!("{prefix}/archives/import"),
            post(begin).layer(DefaultBodyLimit::max(512 * 1024)),
        )
        .route(&format!("{prefix}/archives/{{id}}"), delete(cancel))
        .route(&format!("{prefix}/archives/{{id}}/commit"), post(commit))
        .route(
            &format!("{prefix}/archives/{{id}}/parts/{{index}}"),
            get(fetch).put(upload).layer(DefaultBodyLimit::max(PART)),
        )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn expired_download_and_upload_never_reach_the_writer() {
        let dir = tempfile::tempdir().unwrap();
        let state = open_durable_profile(dir.path().join("archive")).unwrap();
        for received in [None, Some(1)] {
            let manifest = Manifest {
                format: "awarchive-1".into(),
                parts: vec![Part {
                    bytes: 2,
                    sha256: sha(b"{}"),
                    events: 0,
                }],
            };
            let mut session = state.archives.new_file(manifest, received).unwrap();
            session.started -= TTL;
            let id = "expired".to_owned();
            state
                .archives
                .items
                .lock()
                .unwrap()
                .insert(id.clone(), Arc::new(Mutex::new(session)));
            let response = fetch(State(state.clone()), Path((id.clone(), 0)))
                .await
                .into_response();
            assert_eq!(response.status(), StatusCode::GONE);
            let response = commit(State(state.clone()), Path(id)).await.into_response();
            assert_eq!(response.status(), StatusCode::GONE);
        }
        state.close().await.unwrap();
    }
}
