use super::*;
use axum::body::Bytes;

const PREFIX: &str = "/api/v1/profile-bound/archives";
const SOURCE: &str = "aw-watcher-window_research-participant";

async fn call(app: &Router, profile: &str, method: Method, path: &str, body: &str) -> Response {
    app.clone()
        .oneshot(
            HttpRequest::builder()
                .method(method)
                .uri(format!("{PREFIX}/{path}"))
                .header(HOST, TEST_HOST)
                .header(PROFILE_ID_HEADER, profile)
                .header(CONTENT_TYPE, "application/json")
                .body(Body::from(body.to_owned()))
                .unwrap(),
        )
        .await
        .unwrap()
}

fn part(app: &str) -> String {
    json!({"buckets":{(SOURCE):{
        "id":SOURCE,"client":"aw-watcher-window","hostname":"research-participant",
        "type":"currentwindow","data":{},"metadata":{"start":null,"end":null},
        "events":[{"timestamp":"2026-01-01T00:00:00.123456789Z",
            "duration_ns":"9007199254740993","data":{"app":app}}]
    }}})
    .to_string()
}

async fn begin(app: &Router, profile: &str, parts: &[String]) -> (String, String) {
    let list: Vec<_> = parts
        .iter()
        .map(|p| {
            json!({
                "bytes":p.len(), "events":1, "sha256":format!("{:x}",Sha256::digest(p.as_bytes()))
            })
        })
        .collect();
    let body = json!({"format":"awarchive-1","parts":list}).to_string();
    let response = call(app, profile, Method::POST, "import", &body).await;
    assert_eq!(response.status(), StatusCode::OK);
    let value = response_json(response).await;
    let manifest = value["manifest"].as_str().unwrap();
    (
        value["id"].as_str().unwrap().into(),
        format!("{:x}", Sha256::digest(manifest.as_bytes())),
    )
}

async fn read_part(app: &Router, profile: &str, id: &str) -> Bytes {
    let response = call(app, profile, Method::GET, &format!("{id}/parts/0"), "").await;
    assert_eq!(response.status(), StatusCode::OK);
    to_bytes(response.into_body(), 2 * 1024 * 1024)
        .await
        .unwrap()
}

#[tokio::test]
async fn bound_archive_retries_tamper_restart_and_csv_policy() {
    let directory = tempfile::tempdir().unwrap();
    let path = directory.path().join("archive");
    let parts = [part("app-1.exe"), part("app-2.exe")];
    for run in 0..3 {
        let current = if run == 2 {
            let backup = directory.path().join("backup");
            let restored = directory.path().join("restored");
            backup_native_profile(&path, &backup).unwrap();
            restore_native_profile(&backup, &restored).unwrap();
            restored
        } else {
            path.clone()
        };
        let state = open_durable_profile(current).unwrap();
        let profile = state.profile_id.as_deref().unwrap();
        let app = router(state.clone(), TEST_PORT);
        let (id, digest) = begin(&app, profile, &parts).await;
        let first = format!("{id}/parts/0");
        assert_eq!(
            call(&app, &"0".repeat(32), Method::PUT, &first, &parts[0])
                .await
                .status(),
            StatusCode::CONFLICT
        );
        assert_eq!(
            call(&app, profile, Method::PUT, &first, &parts[1])
                .await
                .status(),
            StatusCode::UNPROCESSABLE_ENTITY
        );
        for index in [0, 0, 1] {
            assert_eq!(
                call(
                    &app,
                    profile,
                    Method::PUT,
                    &format!("{id}/parts/{index}"),
                    &parts[index]
                )
                .await
                .status(),
                StatusCode::NO_CONTENT
            );
        }
        let count = || state.datastore.get_event_count(SOURCE, None, None).unwrap();
        if run == 0 {
            assert!(state.datastore.get_bucket(SOURCE).is_err());
        }
        let committed = call(&app, profile, Method::POST, &format!("{id}/commit"), "").await;
        assert_eq!(committed.status(), StatusCode::OK);
        // Первый ответ потерян, после рестарта повторяем загрузку всего файла.
        if run != 0 {
            assert_eq!(
                response_json(committed).await,
                json!({"durable":true,"receipt":digest})
            );
        }
        assert_eq!(
            call(&app, profile, Method::DELETE, &id, "").await.status(),
            StatusCode::CONFLICT
        );
        let found = call(
            &app,
            profile,
            Method::GET,
            &format!("receipts/{digest}"),
            "",
        )
        .await;
        assert_eq!(
            response_json(found).await,
            json!({"durable":true,"receipt":digest})
        );
        assert_eq!(count(), 2);
        let response = call(&app, profile, Method::POST, "export", "{}").await;
        assert_eq!(response.status(), StatusCode::OK);
        let session = response_json(response).await;
        assert!(session["snapshot_us"].is_u64());
        let key = session["id"].as_str().unwrap();
        let bytes = read_part(&app, profile, key).await;
        assert_eq!(bytes, read_part(&app, profile, key).await);
        let value: Value = serde_json::from_slice(&bytes).unwrap();
        let rows = value["buckets"][SOURCE]["events"].as_array().unwrap();
        assert_eq!(rows.len(), 2);
        assert!(rows.iter().all(|e| e.get("id").is_none()
            && e["duration_ns"] == "9007199254740993"
            && e["timestamp"] == "2026-01-01T00:00:00.123456789Z"));
        assert_eq!(
            call(&app, profile, Method::DELETE, key, "").await.status(),
            StatusCode::NO_CONTENT
        );
        assert_eq!(
            call(&app, profile, Method::GET, &format!("{key}/parts/0"), "")
                .await
                .status(),
            StatusCode::GONE
        );
        let csv = send(
            &app,
            Method::GET,
            &format!("/api/v1/buckets/{SOURCE}/export/csv"),
            "",
            TEST_HOST,
            None,
        )
        .await;
        if research_edition() {
            assert_eq!(csv.status(), StatusCode::FORBIDDEN);
            assert_eq!(
                response_json(csv).await["error"]["code"],
                "research_csv_disabled"
            );
        } else {
            assert_eq!(csv.status(), StatusCode::OK);
        }
        drop(app);
        state.close().await.unwrap();
    }
}

#[tokio::test]
async fn last_invalid_part_never_commits_a_prefix() {
    let dir = tempfile::tempdir().unwrap();
    let state = open_durable_profile(dir.path().join("target")).unwrap();
    let profile = state.profile_id.as_deref().unwrap();
    let app = router(state.clone(), TEST_PORT);
    let parts = [
        part("app-1.exe"),
        part("app-2.exe").replace("9007199254740993", "-1"),
    ];
    let (id, _) = begin(&app, profile, &parts).await;
    for (index, body) in parts.iter().enumerate() {
        let result = call(
            &app,
            profile,
            Method::PUT,
            &format!("{id}/parts/{index}"),
            body,
        )
        .await;
        assert_eq!(
            result.status(),
            if index == 0 {
                StatusCode::NO_CONTENT
            } else {
                StatusCode::UNPROCESSABLE_ENTITY
            }
        );
    }
    assert_eq!(
        call(&app, profile, Method::POST, &format!("{id}/commit"), "")
            .await
            .status(),
        StatusCode::UNPROCESSABLE_ENTITY
    );
    assert!(state.datastore.get_bucket(SOURCE).is_err());
    drop(app);
    state.close().await.unwrap();
}
