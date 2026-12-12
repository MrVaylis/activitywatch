//! Explicit local sync publication. No network discovery, background sync or
//! unbound mutation routes are exposed here.

use super::*;
use aw_models::native_sync::{SyncPublication, SyncReceipt, MAX_BYTES};

pub(super) fn routes(prefix: &str) -> Router<AppState> {
    Router::new().route(
        &format!("{prefix}/sync/publish"),
        post(publish).layer(axum::extract::DefaultBodyLimit::max(MAX_BYTES)),
    )
}

#[derive(Serialize)]
struct SyncResponse {
    api_version: &'static str,
    mode: &'static str,
    durable: bool,
    profile_id: String,
    receipt: SyncReceipt,
}

async fn publish(
    State(state): State<AppState>,
    payload: Result<Json<SyncPublication>, JsonRejection>,
) -> Result<Json<SyncResponse>, ApiError> {
    require_durable(&state)?;
    let publication = payload.map_err(map_json_rejection)?.0;
    publication
        .validate()
        .map_err(|_| ApiError::bad_request())?;
    let profile_id = publication.snapshot.scope.destination_profile.clone();
    if state.profile_id.as_deref() != Some(profile_id.as_str()) {
        return Err(ApiError::new(
            StatusCode::CONFLICT,
            "profile_mismatch",
            "The selected native profile changed",
        ));
    }
    let receipt = datastore_call(&state, move |datastore| {
        datastore.durable_sync_publication(publication)
    })
    .await?;
    Ok(Json(SyncResponse {
        api_version: API_VERSION,
        mode: state.mode.as_str(),
        durable: true,
        profile_id,
        receipt,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use aw_models::native_sync::{SyncEvent, SyncScope, SyncSnapshot};
    use axum::body::to_bytes;
    use axum::http::{Method, Request as HttpRequest};
    use serde_json::{json, Map, Value};
    use tower::ServiceExt;

    #[tokio::test]
    async fn sync_publication_requires_bound_destination_and_replays_exactly() {
        let directory = tempfile::tempdir().unwrap();
        let state = open_durable_profile(directory.path().join("native")).unwrap();
        let profile_id = state.profile_id.as_deref().unwrap().to_owned();
        let source_profile = if profile_id == "a".repeat(32) {
            "b".repeat(32)
        } else {
            "a".repeat(32)
        };
        let start = "2026-01-01T00:00:00Z".parse().unwrap();
        let scope = SyncScope {
            source_profile,
            destination_profile: profile_id.clone(),
            bucket: "synthetic".into(),
            start,
            end: start + ChronoDuration::days(1),
        };
        let event = SyncEvent {
            id: 9007199254740993,
            timestamp: start,
            duration_ns: 9007199254740993,
            data: Map::new(),
        };
        let mut publication = SyncPublication {
            confirm_local_sync: true,
            base: None,
            snapshot: SyncSnapshot::new(
                scope.clone(),
                1,
                "currentwindow".into(),
                vec![event.clone()],
            )
            .unwrap(),
        };
        let app = router(state.clone(), 5600);
        let request = |path: &str, profile: Option<&str>, body: &SyncPublication| {
            let mut builder = HttpRequest::builder()
                .method(Method::POST)
                .uri(path)
                .header(HOST, "127.0.0.1:5600")
                .header(CONTENT_TYPE, "application/json");
            if let Some(profile) = profile {
                builder = builder.header(PROFILE_ID_HEADER, profile);
            }
            builder
                .body(Body::from(serde_json::to_vec(body).unwrap()))
                .unwrap()
        };
        let path = "/api/v1/profile-bound/sync/publish";
        assert_eq!(
            app.clone()
                .oneshot(request(path, None, &publication))
                .await
                .unwrap()
                .status(),
            StatusCode::BAD_REQUEST
        );
        assert_eq!(
            app.clone()
                .oneshot(request(
                    "/api/v1/sync/publish",
                    Some(&profile_id),
                    &publication
                ))
                .await
                .unwrap()
                .status(),
            StatusCode::NOT_FOUND
        );
        publication.confirm_local_sync = false;
        assert_eq!(
            app.clone()
                .oneshot(request(path, Some(&profile_id), &publication))
                .await
                .unwrap()
                .status(),
            StatusCode::BAD_REQUEST
        );
        publication.confirm_local_sync = true;
        let mut wrong = publication.clone();
        let mut wrong_scope = scope.clone();
        wrong_scope.destination_profile = "c".repeat(32);
        if wrong_scope.destination_profile == profile_id {
            wrong_scope.destination_profile = "d".repeat(32);
        }
        wrong.snapshot =
            SyncSnapshot::new(wrong_scope, 1, "currentwindow".into(), vec![event.clone()]).unwrap();
        assert_eq!(
            app.clone()
                .oneshot(request(path, Some(&profile_id), &wrong))
                .await
                .unwrap()
                .status(),
            StatusCode::CONFLICT
        );
        let response = app
            .clone()
            .oneshot(request(path, Some(&profile_id), &publication))
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let body: Value = serde_json::from_slice(
            &to_bytes(response.into_body(), MAX_RESPONSE_BYTES)
                .await
                .unwrap(),
        )
        .unwrap();
        let receipt: SyncReceipt = serde_json::from_value(body["receipt"].clone()).unwrap();
        assert!(receipt.matches(&publication).unwrap());
        assert_eq!(body["profile_id"], json!(profile_id));
        let replay = app
            .clone()
            .oneshot(request(path, Some(&profile_id), &publication))
            .await
            .unwrap();
        assert_eq!(replay.status(), StatusCode::OK);
        assert_eq!(
            serde_json::from_slice::<Value>(
                &to_bytes(replay.into_body(), MAX_RESPONSE_BYTES)
                    .await
                    .unwrap()
            )
            .unwrap(),
            body
        );
        let original = publication.snapshot.identity();
        let mut next = event;
        next.duration_ns -= 1;
        publication.snapshot =
            SyncSnapshot::new(scope, 2, "currentwindow".into(), vec![next]).unwrap();
        publication.base = Some(original);
        let response = app
            .clone()
            .oneshot(request(path, Some(&profile_id), &publication))
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let next_body: Value = serde_json::from_slice(
            &to_bytes(response.into_body(), MAX_RESPONSE_BYTES)
                .await
                .unwrap(),
        )
        .unwrap();
        assert_eq!(
            next_body["receipt"]["event_ids"],
            body["receipt"]["event_ids"]
        );
        drop(app);
        state.close().await.unwrap();
    }
}
