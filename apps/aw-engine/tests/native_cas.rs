use aw_engine::{open_durable_profile, router};
use axum::body::{to_bytes, Body};
use axum::http::{header, Method, Request, StatusCode};
use axum::Router;
use serde_json::{json, Value};
use tower::ServiceExt;

const PORT: u16 = 5600;

async fn call(
    app: &Router,
    profile: Option<&str>,
    method: Method,
    path: &str,
    payload: Value,
) -> (StatusCode, Value) {
    let mut request = Request::builder()
        .method(method)
        .uri(path)
        .header(header::HOST, "127.0.0.1:5600")
        .header(header::CONTENT_TYPE, "application/json");
    if let Some(profile) = profile {
        request = request.header("x-aw-profile-id", profile);
    }
    let body = if payload.is_null() {
        Body::empty()
    } else {
        Body::from(payload.to_string())
    };
    let response = app
        .clone()
        .oneshot(request.body(body).unwrap())
        .await
        .unwrap();
    let status = response.status();
    let bytes = to_bytes(response.into_body(), 1024 * 1024).await.unwrap();
    (status, serde_json::from_slice(&bytes).unwrap())
}

async fn read_event(app: &Router, profile: Option<&str>, path: &str) -> Value {
    let (status, response) = call(app, profile, Method::GET, path, Value::Null).await;
    assert_eq!(status, StatusCode::OK);
    response["event"].clone()
}

#[tokio::test]
async fn large_event_edits_and_retries_keep_exact_durations() {
    let directory = tempfile::tempdir().unwrap();
    let state = open_durable_profile(directory.path().join("native")).unwrap();
    let app = router(state.clone(), PORT);
    let (_, info) = call(&app, None, Method::GET, "/api/v1/info", Value::Null).await;
    let profile = info["profile_id"].as_str();
    let bucket = "/api/v1/profile-bound/buckets/large";
    let events = format!("{bucket}/events");
    let (status, _) = call(
        &app,
        profile,
        Method::POST,
        bucket,
        json!({"request_id":"create","client":"test","type":"test","hostname":"!local"}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let mut event = json!({
        "timestamp":"2025-01-01T00:00:00Z",
        "duration_ns":"9007199254740993",
        "data":{"text":"a".repeat(150 * 1024)}
    });
    let insert = json!({"request_id":"insert","events":[event]});
    let (status, receipt) = call(&app, profile, Method::POST, &events, insert.clone()).await;
    assert_eq!(status, StatusCode::OK);
    let path = format!(
        "{events}/{}",
        receipt["receipt"]["event_ids"][0].as_str().unwrap()
    );
    assert_eq!(
        call(&app, profile, Method::POST, &events, insert).await,
        (status, receipt)
    );
    let original = read_event(&app, profile, &path).await;
    assert_eq!(original["duration_ns"], "9007199254740993");
    event["duration_ns"] = json!("9007199254740992");
    assert_eq!(
        call(
            &app,
            profile,
            Method::POST,
            &events,
            json!({"request_id":"insert","events":[event]})
        )
        .await
        .0,
        StatusCode::CONFLICT
    );
    event["duration"] = original["duration"].clone();
    let update = json!({"request_id":"edit","expected_event":original,"event":event});
    let response = call(&app, profile, Method::PUT, &path, update.clone()).await;
    assert_eq!(response.0, StatusCode::OK);
    assert_eq!(
        call(&app, profile, Method::PUT, &path, update).await,
        response
    );
    let current = read_event(&app, profile, &path).await;
    assert_eq!(current["duration_ns"], "9007199254740992");
    assert_eq!(
        call(
            &app,
            profile,
            Method::DELETE,
            &format!("{path}?force=1"),
            json!({"request_id":"delete","expected_event":current})
        )
        .await
        .0,
        StatusCode::OK
    );
    drop(app);
    state.close().await.unwrap();
}

#[tokio::test]
async fn m6_receipt_survives_restart_and_replay_does_not_replace_later_revision() {
    let directory = tempfile::tempdir().unwrap();
    let path = directory.path().join("native");
    let state = open_durable_profile(path.clone()).unwrap();
    let app = router(state.clone(), PORT);
    let (_, info) = call(&app, None, Method::GET, "/api/v1/info", Value::Null).await;
    let profile = info["profile_id"].as_str();
    let resource = "/api/v1/profile-bound/m6/settings/alerts";
    let first = json!({"request_id":"first","expected_revision":"0","value":[
        {"id":"a","name":"Работа","category":"Пример","seconds":60}
    ]});
    let receipt = call(&app, profile, Method::POST, resource, first.clone()).await;
    assert_eq!(receipt.0, StatusCode::OK);
    assert_eq!(
        receipt.1["receipt"],
        json!({"resource":"alerts","request_id":"first"})
    );
    assert_eq!(
        call(
            &app,
            profile,
            Method::POST,
            resource,
            json!({"request_id":"second","expected_revision":"1","value":[]})
        )
        .await
        .0,
        StatusCode::OK
    );
    drop(app);
    state.close().await.unwrap();
    drop(state);

    let state = open_durable_profile(path).unwrap();
    let app = router(state.clone(), PORT);
    let lookup = format!("{resource}/receipts/first");
    assert_eq!(
        call(&app, None, Method::GET, &lookup, Value::Null).await.0,
        StatusCode::BAD_REQUEST
    );
    assert_eq!(
        call(&app, profile, Method::GET, &lookup, Value::Null).await,
        receipt
    );
    assert_eq!(
        call(&app, profile, Method::POST, resource, first).await,
        receipt
    );
    assert_eq!(
        call(
            &app,
            profile,
            Method::POST,
            resource,
            json!({"request_id":"first","expected_revision":"0","value":[]})
        )
        .await
        .0,
        StatusCode::CONFLICT
    );
    let (status, current) = call(&app, profile, Method::GET, resource, Value::Null).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(current["revision"], "2");
    assert_eq!(current["value"], json!([]));
    drop(app);
    state.close().await.unwrap();
}

#[tokio::test]
async fn cas_rejects_stale_fields_and_replays_before_comparison_after_restart() {
    let directory = tempfile::tempdir().unwrap();
    let path = directory.path().join("native");
    let state = open_durable_profile(path.clone()).unwrap();
    let app = router(state.clone(), PORT);
    let (_, info) = call(&app, None, Method::GET, "/api/v1/info", Value::Null).await;
    let profile = info["profile_id"].as_str().unwrap().to_owned();
    let profile = Some(profile.as_str());
    let bucket = "/api/v1/profile-bound/buckets/cas-test";
    let events = format!("{bucket}/events");
    let (status, created) = call(
        &app,
        profile,
        Method::POST,
        bucket,
        json!({"client":"test","type":"test","hostname":"!local"}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(created["bucket"]["id"], "cas-test");
    assert!(created.get("receipt").is_none());
    let (status, inserted) = call(&app, profile, Method::POST, &events,
        json!({"request_id":"insert","events":[{"timestamp":"2026-01-01T00:00:00.123456789Z","duration":2.000000003,"data":{"a":[1,{"value":true}],"b":"fixture"}}]})).await;
    assert_eq!(status, StatusCode::OK);
    let id = inserted["receipt"]["event_ids"][0].as_str().unwrap();
    let event_path = format!("{events}/{id}");
    let original = read_event(&app, profile, &event_path).await;
    assert_eq!(original["id_str"], id);
    assert_eq!(original["duration_ns"], "2000000003");
    let expected = json!({"id":original["id"],"timestamp":original["timestamp"],"duration":original["duration"],"data":original["data"]});
    let replacement =
        json!({"timestamp":original["timestamp"],"duration":3.000000004,"data":{"changed":true}});

    for (field, wrong) in [
        ("id", json!(id.parse::<i64>().unwrap() + 1)),
        ("timestamp", json!("2026-01-01T00:00:00.123456788Z")),
        ("duration", json!(2.000000004)),
        ("data", json!({"a":[1,{"value":false}],"b":"fixture"})),
    ] {
        let mut stale = expected.clone();
        stale[field] = wrong;
        let request_id = format!("stale-{field}");
        let (status, error) = call(
            &app,
            profile,
            Method::PUT,
            &event_path,
            json!({"request_id":request_id,"expected_event":stale,"event":replacement}),
        )
        .await;
        assert_eq!(status, StatusCode::CONFLICT, "{field}");
        assert_eq!(error["error"]["code"], "event_conflict");
        assert_eq!(
            call(
                &app,
                profile,
                Method::GET,
                &format!("{bucket}/receipts/{request_id}"),
                Value::Null
            )
            .await
            .0,
            StatusCode::NOT_FOUND
        );
        assert_eq!(read_event(&app, profile, &event_path).await, original);
    }

    let mut missing_duration = expected.clone();
    missing_duration.as_object_mut().unwrap().remove("duration");
    let mut unknown_field = expected.clone();
    unknown_field["unknown"] = json!(true);
    let mut missing_id = expected.clone();
    missing_id.as_object_mut().unwrap().remove("id");
    for malformed in [Value::Null, missing_duration, unknown_field, missing_id] {
        let (status, _) = call(
            &app,
            profile,
            Method::PUT,
            &event_path,
            json!({"request_id":"malformed","expected_event":malformed,"event":replacement}),
        )
        .await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
    }
    let mut malformed_update = replacement.clone();
    malformed_update["unknown"] = json!(true);
    assert_eq!(
        call(
            &app,
            profile,
            Method::PUT,
            &event_path,
            json!({"request_id":"malformed","expected_event":expected,"event":malformed_update})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );

    let update = json!({"request_id":"update","expected_event":expected,"event":replacement});
    let (status, updated) = call(&app, profile, Method::PUT, &event_path, update.clone()).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(updated["receipt"]["event_ids"], json!([id]));
    let after_update = read_event(&app, profile, &event_path).await;
    assert_eq!(after_update["duration_ns"], "3000000004");
    assert_eq!(after_update["data"], replacement["data"]);
    let changed_expected =
        json!({"request_id":"update","expected_event":after_update,"event":replacement});
    assert_eq!(
        call(&app, profile, Method::PUT, &event_path, changed_expected)
            .await
            .0,
        StatusCode::CONFLICT
    );

    let left = json!({"request_id":"race-left","expected_event":after_update,"event":{"timestamp":after_update["timestamp"],"duration":1,"data":{"race":"left"}}});
    let right = json!({"request_id":"race-right","expected_event":after_update,"event":{"timestamp":after_update["timestamp"],"duration":1,"data":{"race":"right"}}});
    let (a, b) = tokio::join!(
        call(&app, profile, Method::PUT, &event_path, left),
        call(&app, profile, Method::PUT, &event_path, right),
    );
    assert!(matches!(
        (a.0, b.0),
        (StatusCode::OK, StatusCode::CONFLICT) | (StatusCode::CONFLICT, StatusCode::OK)
    ));
    let current = read_event(&app, profile, &event_path).await;
    let delete_path = format!("{event_path}?force=1");
    assert_eq!(
        call(
            &app,
            profile,
            Method::DELETE,
            &delete_path,
            json!({"request_id":"stale-delete","expected_event":after_update})
        )
        .await
        .0,
        StatusCode::CONFLICT
    );
    assert_eq!(
        call(
            &app,
            profile,
            Method::DELETE,
            &event_path,
            json!({"request_id":"delete","expected_event":current})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );
    let delete = json!({"request_id":"delete","expected_event":current});
    let (status, deleted) = call(&app, profile, Method::DELETE, &delete_path, delete.clone()).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(deleted["receipt"]["event_ids"], json!([id]));
    drop(app);
    state.close().await.unwrap();
    drop(state);

    let state = open_durable_profile(path).unwrap();
    let app = router(state.clone(), PORT);
    assert_eq!(
        call(&app, profile, Method::PUT, &event_path, update).await,
        (StatusCode::OK, updated)
    );
    assert_eq!(
        call(&app, profile, Method::DELETE, &delete_path, delete).await,
        (StatusCode::OK, deleted)
    );
    assert_eq!(
        call(&app, profile, Method::GET, &event_path, Value::Null)
            .await
            .0,
        StatusCode::NOT_FOUND
    );
    assert_eq!(
        call(
            &app,
            profile,
            Method::DELETE,
            &delete_path,
            json!({"request_id":"new-delete","expected_event":current})
        )
        .await
        .0,
        StatusCode::CONFLICT
    );
    assert_eq!(
        call(
            &app,
            profile,
            Method::DELETE,
            &delete_path,
            json!({"request_id":"legacy-delete"})
        )
        .await
        .0,
        StatusCode::NOT_FOUND
    );
    drop(app);
    state.close().await.unwrap();
}

#[tokio::test]
async fn native_wire_and_cas_preserve_exact_i64_identity_and_nanoseconds() {
    let directory = tempfile::tempdir().unwrap();
    let state = open_durable_profile(directory.path().join("native")).unwrap();
    let app = router(state.clone(), PORT);
    let id = "9007199254740993";
    let import = json!({"request_id":"import","buckets":{"precise":{"id":"precise","client":"test","type":"test","hostname":"!local","events":[{"id":id,"timestamp":"2026-01-01T00:00:00Z","duration_ns":id,"data":{"value":1}}]}}});
    assert_eq!(
        call(&app, None, Method::POST, "/api/v1/import", import)
            .await
            .0,
        StatusCode::OK
    );
    let events = "/api/v1/buckets/precise/events";
    let path = format!("{events}/{id}");
    let stored = read_event(&app, None, &path).await;
    assert_eq!(stored["id"].as_i64(), Some(id.parse::<i64>().unwrap()));
    assert_eq!(stored["id_str"], id);
    assert_eq!(stored["duration_ns"], id);
    let (status, page) = call(&app, None, Method::GET, events, Value::Null).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(page["events"][0], stored);
    let replacement = json!({"timestamp":stored["timestamp"],"duration":stored["duration"],"duration_ns":id,"data":{"value":2}});
    let mut ambiguous = stored.clone();
    ambiguous.as_object_mut().unwrap().remove("duration_ns");
    assert_eq!(
        call(
            &app,
            None,
            Method::PUT,
            &path,
            json!({"request_id":"ambiguous","expected_event":ambiguous,"event":replacement})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );
    let mut stale = stored.clone();
    stale["duration_ns"] = json!("9007199254740992");
    assert_eq!(
        call(
            &app,
            None,
            Method::PUT,
            &path,
            json!({"request_id":"stale-nanosecond","expected_event":stale,"event":replacement})
        )
        .await
        .0,
        StatusCode::CONFLICT
    );
    let mut exact = stored;
    exact.as_object_mut().unwrap().remove("id");
    let (status, receipt) = call(
        &app,
        None,
        Method::PUT,
        &path,
        json!({"request_id":"exact","expected_event":exact,"event":replacement}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(receipt["receipt"]["event_ids"], json!([id]));
    let current = read_event(&app, None, &path).await;
    assert_eq!(current["duration_ns"], id);
    assert_eq!(current["data"]["value"], 2);
    drop(app);
    state.close().await.unwrap();
}

#[tokio::test]
async fn cas_receipt_failure_rolls_back_mutation_and_legacy_replay_stays_compatible() {
    let directory = tempfile::tempdir().unwrap();
    let profile = directory.path().join("native");
    let state = open_durable_profile(profile.clone()).unwrap();
    let app = router(state.clone(), PORT);
    let bucket = "/api/v1/buckets/cas-fault";
    let events = format!("{bucket}/events");
    assert_eq!(
        call(
            &app,
            None,
            Method::POST,
            bucket,
            json!({"client":"test","type":"test","hostname":"!local"})
        )
        .await
        .0,
        StatusCode::OK
    );
    let (_, inserted) = call(&app, None, Method::POST, &events,
        json!({"request_id":"insert","events":[{"timestamp":"2026-01-01T00:00:00Z","duration":1,"data":{}}]})).await;
    let id = inserted["receipt"]["event_ids"][0].as_str().unwrap();
    let event_path = format!("{events}/{id}");
    let legacy = json!({"request_id":"legacy-put","event":{"timestamp":"2026-01-01T00:00:00Z","duration":2,"data":{"legacy":true}}});
    let (status, legacy_receipt) = call(&app, None, Method::PUT, &event_path, legacy.clone()).await;
    assert_eq!(status, StatusCode::OK);
    let original = read_event(&app, None, &event_path).await;
    drop(app);
    state.close().await.unwrap();
    drop(state);

    let connection = rusqlite::Connection::open(profile.join("engine.sqlite3")).unwrap();
    connection.execute_batch("CREATE TRIGGER test_fail_cas_receipt BEFORE INSERT ON aw_v1_bucket_receipts WHEN NEW.request_id IN ('update-fault','delete-fault') BEGIN SELECT RAISE(ABORT, 'fixture receipt failure'); END;").unwrap();
    drop(connection);
    let state = open_durable_profile(profile).unwrap();
    let app = router(state.clone(), PORT);
    let replacement =
        json!({"timestamp":original["timestamp"],"duration":3,"data":{"changed":true}});
    let delete_path = format!("{event_path}?force=1");
    for (method, path, request_id, payload) in [
        (
            Method::PUT,
            event_path.as_str(),
            "update-fault",
            json!({"request_id":"update-fault","expected_event":original,"event":replacement}),
        ),
        (
            Method::DELETE,
            delete_path.as_str(),
            "delete-fault",
            json!({"request_id":"delete-fault","expected_event":original}),
        ),
    ] {
        assert_eq!(
            call(&app, None, method, path, payload).await.0,
            StatusCode::SERVICE_UNAVAILABLE
        );
        assert_eq!(read_event(&app, None, &event_path).await, original);
        assert_eq!(
            call(
                &app,
                None,
                Method::GET,
                &format!("{bucket}/receipts/{request_id}"),
                Value::Null
            )
            .await
            .0,
            StatusCode::NOT_FOUND
        );
    }
    assert_eq!(
        call(
            &app,
            None,
            Method::PUT,
            &event_path,
            json!({"request_id":"successful-cas","expected_event":original,"event":replacement})
        )
        .await
        .0,
        StatusCode::OK
    );
    let current = read_event(&app, None, &event_path).await;
    assert_eq!(
        call(&app, None, Method::PUT, &event_path, legacy).await,
        (StatusCode::OK, legacy_receipt)
    );
    assert_eq!(read_event(&app, None, &event_path).await, current);
    drop(app);
    state.close().await.unwrap();
}

#[tokio::test]
async fn durable_create_receipts_replay_without_recreating_deleted_buckets() {
    let directory = tempfile::tempdir().unwrap();
    let path = directory.path().join("native");
    let state = open_durable_profile(path.clone()).unwrap();
    let app = router(state.clone(), PORT);
    let bucket = "/api/v1/buckets/durable-create";
    let create = json!({"request_id":"create","client":"test","type":"test","hostname":"!local","data":{"version":1}});
    let (status, created) = call(&app, None, Method::POST, bucket, create.clone()).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(created["durable"], true);
    assert_eq!(
        created["receipt"],
        json!({"request_id":"create","accepted":1,"event_ids":[]})
    );
    assert_eq!(
        call(
            &app,
            None,
            Method::GET,
            &format!("{bucket}/receipts/create"),
            Value::Null
        )
        .await,
        (StatusCode::OK, created.clone())
    );
    let mut conflict = create.clone();
    conflict["data"]["version"] = json!(2);
    assert_eq!(
        call(&app, None, Method::POST, bucket, conflict).await.0,
        StatusCode::CONFLICT
    );
    assert_eq!(
        call(
            &app,
            None,
            Method::DELETE,
            &format!("{bucket}?force=1"),
            json!({"request_id":"remove"})
        )
        .await
        .0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, None, Method::POST, bucket, create.clone()).await,
        (StatusCode::OK, created.clone())
    );
    assert_eq!(
        call(&app, None, Method::GET, bucket, Value::Null).await.0,
        StatusCode::NOT_FOUND
    );
    let legacy = json!({"client":"test","type":"test","hostname":"!local","data":{"version":2}});
    let (status, legacy_response) = call(&app, None, Method::POST, bucket, legacy).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(legacy_response["bucket"]["data"]["version"], 2);
    assert!(legacy_response.get("receipt").is_none());
    drop(app);
    state.close().await.unwrap();
    drop(state);

    let connection = rusqlite::Connection::open(path.join("engine.sqlite3")).unwrap();
    connection.execute_batch("CREATE TRIGGER test_fail_create_receipt BEFORE INSERT ON aw_v1_bucket_receipts WHEN NEW.request_id='create-fault' BEGIN SELECT RAISE(ABORT, 'fixture receipt failure'); END;").unwrap();
    drop(connection);
    let state = open_durable_profile(path).unwrap();
    let app = router(state.clone(), PORT);
    assert_eq!(
        call(&app, None, Method::POST, bucket, create).await,
        (StatusCode::OK, created)
    );
    let (_, persisted) = call(&app, None, Method::GET, bucket, Value::Null).await;
    assert_eq!(persisted["bucket"]["data"]["version"], 2);
    let fault = "/api/v1/buckets/fault";
    let (status, _) = call(
        &app,
        None,
        Method::POST,
        fault,
        json!({"request_id":"create-fault","client":"test","type":"test","hostname":"!local"}),
    )
    .await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(
        call(&app, None, Method::GET, fault, Value::Null).await.0,
        StatusCode::NOT_FOUND
    );
    assert_eq!(
        call(
            &app,
            None,
            Method::GET,
            &format!("{fault}/receipts/create-fault"),
            Value::Null
        )
        .await
        .0,
        StatusCode::NOT_FOUND
    );
    drop(app);
    state.close().await.unwrap();
}
