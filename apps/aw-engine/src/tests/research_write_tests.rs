//! Порядок запросов задают каналы и подтверждения writer, без таймеров.
use super::*;
use aw_datastore::{DurableImportBucket, DurableMutation as Mutation};
use std::sync::mpsc::sync_channel;

const ID: &str = "source";
const WINDOW: (&str, &str) = ("currentwindow", "aw-watcher-window");
const AFK: (&str, &str) = ("afkstatus", "aw-watcher-afk");

fn open(path: &Path) -> Datastore {
    // Настоящая политика также в тестах без суффикса -research.
    let ds = Datastore::new_with_durable_policy(
        path.to_str().unwrap().to_owned(),
        research_export::POLICY,
    );
    ds.initialize_durable().unwrap();
    ds
}

fn create(ds: &Datastore, request: &str, (kind, client): (&str, &str)) {
    ds.durable_write(
        ID,
        request,
        request,
        Mutation::CreateBucket {
            client: client.into(),
            bucket_type: kind.into(),
            data: Default::default(),
        },
    )
    .unwrap();
}

fn metadata((kind, client): (&str, &str)) -> Mutation {
    Mutation::UpdateBucket {
        client: client.into(),
        bucket_type: kind.into(),
        data: Default::default(),
    }
}

fn event(data: Value) -> Event {
    Event::new(
        "2026-01-02T03:04:05.123456789Z".parse().unwrap(),
        ChronoDuration::nanoseconds(1_000_000_001),
        data.as_object().unwrap().clone(),
    )
}

fn window() -> Event {
    event(json!({"app":"winword.exe","title":""}))
}

fn insert() -> Mutation {
    Mutation::Events(vec![window()])
}

fn no_receipt(ds: &Datastore, request: &str) {
    assert!(matches!(ds.get_durable_receipt(ID, request),
        Err(DatastoreError::NoSuchKey(key)) if key == request));
}

fn rejected(ds: &Datastore, request: &str, mutation: Mutation) {
    assert!(matches!(ds.durable_write(ID, request, request, mutation),
        Err(DatastoreError::InvalidEvent(reason)) if reason == "invalid research data"));
    no_receipt(ds, request);
}

#[test]
fn recreate_between_preflight_and_submit_with_a_second_copy_of_the_request() {
    for committed_first in [false, true] {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("synthetic.db");
        let ds = open(&path);
        create(&ds, "initial", WINDOW);
        let write = |writer: &Datastore| writer.durable_write(ID, "same", "payload", insert());
        let prior = std::thread::scope(|scope| {
            let (checked, ready) = sync_channel(0);
            let (resume, resumed) = sync_channel(0);
            let writer = ds.clone();
            let pending = scope.spawn(move || {
                // Воспроизводим старый разрыв. Эта проверка успешна, но к
                // моменту подачи команды её результат уже нельзя использовать.
                let old = writer.get_bucket(ID).unwrap();
                (research_export::POLICY.check_mutation)(Some(&old), &insert()).unwrap();
                checked.send(old.bid).unwrap();
                resumed.recv().unwrap();
                write(&writer)
            });
            let old = ready.recv().unwrap();
            let prior = committed_first.then(|| write(&ds).unwrap());
            ds.durable_write(ID, "delete", "delete", Mutation::DeleteBucket)
                .unwrap();
            create(&ds, "replacement", AFK);
            assert_ne!(old, ds.get_bucket(ID).unwrap().bid);
            resume.send(()).unwrap();
            let delayed = pending.join().unwrap();
            if let Some(receipt) = &prior {
                assert_eq!(&delayed.unwrap(), receipt);
            } else {
                assert!(matches!(delayed, Err(DatastoreError::InvalidEvent(reason))
                    if reason == "invalid research data"));
                assert!(
                    matches!(write(&ds), Err(DatastoreError::InvalidEvent(reason))
                    if reason == "invalid research data")
                );
                no_receipt(&ds, "same");
            }
            prior
        });
        assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 0);
        ds.close();
        let ds = open(&path);
        if let Some(receipt) = prior {
            assert_eq!(write(&ds).unwrap(), receipt);
            assert!(
                matches!(ds.durable_write(ID, "same", "different", insert()),
                Err(DatastoreError::InvalidEvent(reason)) if reason == "idempotency conflict")
            );
            assert_eq!(ds.get_durable_receipt(ID, "same").unwrap(), receipt);
            assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 0);
        } else {
            no_receipt(&ds, "same");
            let corrected = || {
                ds.durable_write(
                    ID,
                    "same",
                    "corrected",
                    Mutation::Events(vec![event(json!({"status":"afk"}))]),
                )
                .unwrap()
            };
            assert_eq!(corrected(), corrected());
            assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 1);
        }
        ds.close();
    }
}

#[test]
fn stale_heartbeat_cas_and_metadata_cannot_change_the_new_bucket() {
    let dir = tempfile::tempdir().unwrap();
    let ds = open(&dir.path().join("synthetic.db"));
    create(&ds, "original", WINDOW);
    let old = ds.get_bucket(ID).unwrap();
    let receipt = ds.durable_write(ID, "seed", "seed", insert()).unwrap();
    let expected = ds
        .get_event(ID, receipt.event_ids[0].parse().unwrap())
        .unwrap();
    let mut next = expected.clone();
    next.duration = ChronoDuration::seconds(2);
    let requests = [
        ("heartbeat", Mutation::Heartbeat(window(), 1.0)),
        ("update", Mutation::UpdateEvent(next.clone())),
        (
            "cas",
            Mutation::CompareAndUpdateEvent {
                event: next,
                expected_event: expected,
            },
        ),
        ("metadata", metadata(WINDOW)),
    ];
    for (_, mutation) in &requests {
        (research_export::POLICY.check_mutation)(Some(&old), mutation).unwrap();
    }
    ds.durable_write(ID, "delete", "delete", Mutation::DeleteBucket)
        .unwrap();
    create(&ds, "replacement", AFK);
    for (request, mutation) in requests {
        rejected(&ds, request, mutation);
    }
    rejected(&ds, "wrong-client", metadata(("afkstatus", WINDOW.1)));
    assert_eq!(ds.get_bucket(ID).unwrap()._type, AFK.0);
    assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 0);
    ds.close();
}

#[test]
fn committed_heartbeat_and_metadata_replay_even_when_the_bucket_no_longer_exists() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("synthetic.db");
    let ds = open(&path);
    create(&ds, "initial", WINDOW);
    let update = |ds: &Datastore| {
        ds.durable_write(ID, "meta", "meta", metadata(WINDOW))
            .unwrap()
    };
    let beat = |ds: &Datastore| {
        ds.durable_write(
            ID,
            "heartbeat",
            "heartbeat",
            Mutation::Heartbeat(window(), 1.0),
        )
        .unwrap()
    };
    let meta = update(&ds);
    let pulse = beat(&ds);
    assert_eq!(pulse.event_ids.len(), 1);
    assert_eq!(beat(&ds), pulse);
    assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 1);
    ds.durable_write(ID, "remove", "remove", Mutation::DeleteBucket)
        .unwrap();
    ds.close();
    let ds = open(&path);
    assert_eq!(update(&ds), meta);
    assert_eq!(beat(&ds), pulse);
    assert!(matches!(
        ds.get_bucket(ID),
        Err(DatastoreError::NoSuchBucket(_))
    ));
    ds.close();
}

#[test]
fn cas_validates_both_images_and_replays_before_comparing_again() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("synthetic.db");
    let ds = open(&path);
    create(&ds, "original", WINDOW);
    let seed = ds.durable_write(ID, "seed", "seed", insert()).unwrap();
    let id = seed.event_ids[0].parse().unwrap();
    let expected = ds.get_event(ID, id).unwrap();
    let mut invalid = expected.clone();
    invalid.data.insert("title".into(), json!("raw"));
    let mut next = expected.clone();
    next.data.insert("app".into(), json!("excel.exe"));
    let cas = |before: &Event, after: &Event| Mutation::CompareAndUpdateEvent {
        event: after.clone(),
        expected_event: before.clone(),
    };
    rejected(&ds, "before", cas(&invalid, &next));
    rejected(&ds, "after", cas(&expected, &invalid));
    assert_eq!(ds.get_event(ID, id).unwrap(), expected);
    let apply = |ds: &Datastore| {
        ds.durable_write(ID, "cas", "cas", cas(&expected, &next))
            .unwrap()
    };
    let receipt = apply(&ds);
    assert!(
        matches!(ds.durable_write(ID, "stale", "stale", cas(&expected, &next)),
        Err(DatastoreError::InvalidEvent(reason)) if reason == "event conflict")
    );
    no_receipt(&ds, "stale");
    assert_eq!(ds.get_event(ID, id).unwrap(), next);
    let delete = || Mutation::CompareAndDeleteEvent {
        event_id: id,
        expected_event: next.clone(),
    };
    let deleted = ds.durable_write(ID, "remove", "remove", delete()).unwrap();
    ds.close();
    let ds = open(&path);
    assert_eq!(apply(&ds), receipt);
    assert_eq!(
        ds.durable_write(ID, "remove", "remove", delete()).unwrap(),
        deleted
    );
    assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 0);
    ds.close();
}

fn imported(id: &str, events: Vec<Event>) -> DurableImportBucket {
    DurableImportBucket {
        bucket: serde_json::from_value(json!({
            "id":id, "type":WINDOW.0, "client":WINDOW.1, "hostname":"!local"
        }))
        .unwrap(),
        events,
    }
}

#[test]
fn import_never_appends_to_a_bucket_created_after_validation() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("synthetic.db");
    let ds = open(&path);
    let input = || {
        vec![
            imported("first", vec![window()]),
            imported(ID, vec![window()]),
        ]
    };
    let prepared = input();
    for item in &prepared {
        (research_export::POLICY.check_batch)(&item.bucket, &item.events).unwrap();
    }
    create(&ds, "concurrent", AFK);
    assert!(matches!(ds.durable_import("load", "hash", prepared),
        Err(DatastoreError::BucketAlreadyExists(name)) if name == ID));
    assert!(matches!(
        ds.get_durable_import_receipt("load"),
        Err(DatastoreError::NoSuchKey(_))
    ));
    assert!(matches!(
        ds.get_bucket("first"),
        Err(DatastoreError::NoSuchBucket(_))
    ));
    assert_eq!(ds.get_bucket(ID).unwrap()._type, AFK.0);
    assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 0);
    ds.durable_write(ID, "remove", "remove", Mutation::DeleteBucket)
        .unwrap();
    let receipt = ds.durable_import("load", "hash", input()).unwrap();
    ds.durable_write(ID, "remove-again", "remove-again", Mutation::DeleteBucket)
        .unwrap();
    create(&ds, "replacement", AFK);
    ds.close();
    let ds = open(&path);
    assert_eq!(ds.durable_import("load", "hash", input()).unwrap(), receipt);
    assert_eq!(ds.get_event_count("first", None, None).unwrap(), 1);
    assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 0);
    ds.close();
}

#[test]
fn privacy_rewrite_cannot_invalidate_accepted_input_or_leave_partial_import() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("synthetic.db");
    let ds = open(&path);
    create(&ds, "original", WINDOW);
    let seed = ds.durable_write(ID, "seed", "seed", insert()).unwrap();
    let id = seed.event_ids[0].parse().unwrap();
    let expected = ds.get_event(ID, id).unwrap();
    ds.set_key_value_and_commit(
        "settings.privacy_filters",
        r#"[{
        "enabled":true, "field":"app", "pattern":"^winword", "action":"redact",
        "replacement":"chrome.exe"
    }]"#,
    )
    .unwrap();
    let other = || event(json!({"app":"excel.exe"}));
    rejected(&ds, "batch", Mutation::Events(vec![other(), window()]));
    rejected(&ds, "heartbeat", Mutation::Heartbeat(window(), 1.0));
    rejected(&ds, "update", Mutation::UpdateEvent(expected.clone()));
    rejected(
        &ds,
        "cas",
        Mutation::CompareAndUpdateEvent {
            event: expected.clone(),
            expected_event: expected.clone(),
        },
    );
    let bad = event(json!({"app":"winword.exe","title":"excluded"}));
    let attempt = |last| {
        ds.durable_import(
            "import",
            "attempt",
            vec![
                imported("first", vec![other()]),
                imported("last", vec![other(), last]),
            ],
        )
    };
    // Первое событие могло стать допустимым после редактирования, второе
    // перестаёт быть допустимым. Обе стороны фильтра обязательны.
    for last in [bad, window()] {
        assert!(
            matches!(attempt(last), Err(DatastoreError::InvalidEvent(reason))
            if reason == "invalid research data")
        );
        assert!(matches!(
            ds.get_durable_import_receipt("import"),
            Err(DatastoreError::NoSuchKey(_))
        ));
        for name in ["first", "last"] {
            assert!(matches!(
                ds.get_bucket(name),
                Err(DatastoreError::NoSuchBucket(_))
            ));
        }
    }
    assert_eq!(ds.get_event(ID, id).unwrap(), expected);
    assert_eq!(ds.get_event_count(ID, None, None).unwrap(), 1);
    ds.close();
    // Проверяем обе таблицы до initialize_durable, который при старте
    // восстанавливает часть квитанций по имени из таблицы по ID.
    {
        let db = rusqlite::Connection::open_with_flags(
            &path,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .unwrap();
        let counts: (i64, i64, i64, i64, i64) = db
            .query_row(
                "SELECT (SELECT count(*) FROM buckets), (SELECT count(*) FROM events),
                        (SELECT count(*) FROM aw_v1_receipts),
                        (SELECT count(*) FROM aw_v1_bucket_receipts),
                        (SELECT count(*) FROM aw_v1_import_receipts)",
                [],
                |row| {
                    Ok((
                        row.get(0)?,
                        row.get(1)?,
                        row.get(2)?,
                        row.get(3)?,
                        row.get(4)?,
                    ))
                },
            )
            .unwrap();
        assert_eq!(counts, (1, 1, 2, 2, 0));
    }
    let ds = open(&path);
    assert_eq!(ds.get_durable_receipt(ID, "seed").unwrap(), seed);
    assert_eq!(ds.get_buckets().unwrap().len(), 1);
    assert!(matches!(
        ds.get_durable_import_receipt("import"),
        Err(DatastoreError::NoSuchKey(_))
    ));
    assert_eq!(ds.get_event(ID, id).unwrap(), expected);
    ds.close();
}

#[tokio::test]
async fn engine_replays_concurrent_posts_after_delete_and_restart() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("profile");
    let state = open_durable_profile(path.clone()).unwrap();
    create(&state.datastore, "create", WINDOW);
    let app = router(state.clone(), TEST_PORT);
    let uri = "/api/v1/buckets/source/events";
    let body = json!({"request_id":"same","events":[window()]}).to_string();
    let post_event = || send(&app, Method::POST, uri, &body, TEST_HOST, None);
    let (left, right) = tokio::join!(post_event(), post_event());
    assert_eq!(left.status(), StatusCode::OK);
    assert_eq!(right.status(), StatusCode::OK);
    let original = response_json(left).await;
    assert_eq!(original, response_json(right).await);
    assert_eq!(state.datastore.get_event_count(ID, None, None).unwrap(), 1);
    state
        .datastore
        .durable_write(ID, "delete", "delete", Mutation::DeleteBucket)
        .unwrap();
    let replay = post_event().await;
    assert_eq!(replay.status(), StatusCode::OK);
    assert_eq!(response_json(replay).await, original);
    drop(app);
    state.close().await.unwrap();
    drop(state);

    let state = open_durable_profile(path).unwrap();
    create(&state.datastore, "replace", AFK);
    let app = router(state.clone(), TEST_PORT);
    let replay = send(&app, Method::POST, uri, &body, TEST_HOST, None).await;
    assert_eq!(replay.status(), StatusCode::OK);
    assert_eq!(response_json(replay).await, original);
    let changed = body.replace("winword.exe", "excel.exe");
    assert_eq!(
        send(&app, Method::POST, uri, &changed, TEST_HOST, None)
            .await
            .status(),
        StatusCode::CONFLICT
    );
    assert_eq!(state.datastore.get_event_count(ID, None, None).unwrap(), 0);
    // В обычной редакции запись произвольных данных остаётся допустимой.
    let fresh = body.replace("same", "fresh");
    let result = send(&app, Method::POST, uri, &fresh, TEST_HOST, None).await;
    if research_edition() {
        assert_eq!(result.status(), StatusCode::BAD_REQUEST);
        no_receipt(&state.datastore, "fresh");
        assert_eq!(state.datastore.get_event_count(ID, None, None).unwrap(), 0);
    } else {
        assert_eq!(result.status(), StatusCode::OK);
        assert_eq!(state.datastore.get_event_count(ID, None, None).unwrap(), 1);
    }
    drop(app);
    state.close().await.unwrap();
}

#[tokio::test]
async fn approved_browser_and_aliased_apps_roundtrip_through_native_import() {
    let dir = tempfile::tempdir().unwrap();
    let source = open(&dir.path().join("source.db"));
    create(&source, "create", WINDOW);
    let private = || event(json!({"app":"fixture-unknown.exe","title":""}));
    let browser = event(json!({"app":"chrome.exe","title":"excluded"}));
    source
        .durable_write(
            ID,
            "insert",
            "insert",
            Mutation::Events(vec![window(), private(), browser, private()]),
        )
        .unwrap();
    let approved = std::collections::BTreeSet::from(["winword.exe".to_owned()]);
    let raw = source.native_export(None).unwrap();
    let bytes = research_export::sanitize_with_apps(raw.clone(), &approved).unwrap();
    if research_edition() {
        // Реальная сборка получает winword.exe из APP_CATEGORY_MAP.
        assert_eq!(research_export::sanitize(raw).unwrap(), bytes);
    }
    source.close();
    let mut document: Value = serde_json::from_slice(&bytes).unwrap();
    let key = "aw-watcher-window_research-participant";
    let events = document["buckets"][key]["events"].as_array().unwrap();
    assert_eq!(events.len(), 4);
    assert_eq!(events[0]["data"], json!({"app":"winword.exe"}));
    assert_eq!(events[1]["data"], json!({"app":"app-1.exe"}));
    assert_eq!(
        events[2]["data"],
        json!({"app":"chrome.exe","title":"excluded"})
    );
    assert_eq!(events[3]["data"], events[1]["data"]);
    assert!(!document.to_string().contains("fixture-unknown"));
    assert!(events
        .iter()
        .all(|e| e.get("id").is_none() && e["duration_ns"] == "1000000001"));
    document["request_id"] = json!("roundtrip");
    let body = document.to_string();
    let path = dir.path().join("target.db");
    let state = AppState::with_mode(open(&path), DataMode::Durable);
    let app = router(state.clone(), TEST_PORT);
    let import = send(&app, Method::POST, "/api/v1/import", &body, TEST_HOST, None).await;
    assert_eq!(import.status(), StatusCode::OK);
    let receipt = response_json(import).await;
    assert_eq!(state.datastore.get_event_count(key, None, None).unwrap(), 4);
    let exported = state.datastore.native_export(None).unwrap();
    assert_eq!(
        research_export::sanitize_with_apps(exported, &approved).unwrap(),
        bytes
    );
    drop(app);
    state.close().await.unwrap();
    drop(state);

    let state = AppState::with_mode(open(&path), DataMode::Durable);
    let app = router(state.clone(), TEST_PORT);
    let retry = send(&app, Method::POST, "/api/v1/import", &body, TEST_HOST, None).await;
    assert_eq!(retry.status(), StatusCode::OK);
    assert_eq!(response_json(retry).await, receipt);
    let changed = body.replace("app-1.exe", "app-2.exe");
    assert_eq!(
        send(
            &app,
            Method::POST,
            "/api/v1/import",
            &changed,
            TEST_HOST,
            None
        )
        .await
        .status(),
        StatusCode::CONFLICT
    );
    assert_eq!(state.datastore.get_event_count(key, None, None).unwrap(), 4);
    drop(app);
    state.close().await.unwrap();
}
