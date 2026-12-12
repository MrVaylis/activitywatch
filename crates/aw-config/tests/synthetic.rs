use aw_config::*;
use std::ffi::OsString;
use std::fs;
use std::path::PathBuf;
use tempfile::TempDir;

struct Fixture {
    dir: TempDir,
    defaults: DesktopDefaults,
}

impl Fixture {
    fn new() -> Self {
        let dir = tempfile::tempdir().unwrap();
        let base = dir.path();
        let defaults =
            DesktopDefaults::linux(base.join("data"), base.join("config"), base.join("cache"));
        Self { dir, defaults }
    }

    fn path(&self, name: &str) -> PathBuf {
        self.dir.path().join(name)
    }

    fn config(&self, paths: Paths) {
        let file = self.defaults.discovery_file();
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        Config::new(paths).unwrap().publish_new(&file).unwrap();
    }

    fn resolve(
        &self,
        env: &Environment,
        options: &ResolveOptions,
    ) -> Result<ResolvedConfig, Error> {
        resolve(&self.defaults, env, options)
    }
}

fn options(profile: &str) -> ResolveOptions {
    ResolveOptions {
        cli_profile: Some(profile.to_owned()),
        modules: vec!["aw-server-rust".into(), "aw-agent".into()],
        ..Default::default()
    }
}

fn candidate(path: PathBuf) -> CandidatePath {
    CandidatePath {
        path,
        required: false,
    }
}

#[test]
fn absent_default_file_preserves_upstream_without_creating_directories() {
    let f = Fixture::new();
    let result = f
        .resolve(&Environment::default(), &options("default"))
        .unwrap();
    assert_eq!(result.schema_version(), None);
    assert_eq!(
        result.roots().get(Category::Data).path(),
        f.path("data/activitywatch")
    );
    assert_eq!(
        result.roots().get(Category::Logs).path(),
        f.path("cache/activitywatch/log")
    );
    assert_eq!(
        result.rust_database_path().unwrap(),
        f.path("data/activitywatch/aw-server-rust/sqlite.db")
    );
    assert_eq!(fs::read_dir(f.dir.path()).unwrap().count(), 0);
}

#[test]
fn native_runtime_resolves_separate_modules_without_creating_data() {
    let f = Fixture::new();
    let result = resolve_native_runtime(&f.defaults, &Environment::default(), "testing").unwrap();
    assert_eq!(result.testing_layout(), Some(TestingLayout::Isolated));
    for module in ["aw-engine", "aw-agent", "aw-notify", "aw-sync"] {
        assert_eq!(
            result.module(module, Category::Data).unwrap().path(),
            f.path("data/activitywatch_native/profiles/testing/data")
                .join(module)
        );
    }
    assert!(result.module("aw-server-rust", Category::Data).is_none());
    assert_eq!(fs::read_dir(f.dir.path()).unwrap().count(), 0);
}

#[test]
fn native_default_does_not_inherit_legacy_paths_or_module_state() {
    let f = Fixture::new();
    f.config(Paths {
        root: Some(f.path("legacy-relocated")),
        ..Default::default()
    });
    let native = resolve_native_runtime(&f.defaults, &Environment::default(), "default").unwrap();
    assert_eq!(
        native.discovery_file(),
        f.path("config/activitywatch_native/paths.toml")
    );
    assert_eq!(
        native.module("aw-notify", Category::Data).unwrap().path(),
        f.path("data/activitywatch_native/profiles/default/data/aw-notify")
    );
    assert_eq!(
        native.module("aw-sync", Category::Config).unwrap().path(),
        f.path("config/activitywatch_native/profiles/default/config/aw-sync")
    );
    let env = Environment {
        paths: Paths {
            data: Some(f.path("data/activitywatch")),
            ..Default::default()
        },
        ..Default::default()
    };
    assert!(matches!(
        resolve_native_runtime(&f.defaults, &env, "default"),
        Err(Error::PathConflict(_))
    ));
}

#[test]
fn native_runtime_ignores_unusable_roaming_but_checks_selected_directories() {
    let f = Fixture::new();
    let roaming = f.path("roaming");
    fs::write(&roaming, b"not a directory").unwrap();
    let defaults = DesktopDefaults::windows(f.path("local")).with_legacy_data_base(roaming);
    let env = Environment::default();
    resolve_native_runtime(&defaults, &env, "activitywatch-study").unwrap();
    let native = resolve_native_runtime(&defaults, &env, "research").unwrap();
    let agent = native.module("aw-agent", Category::Data).unwrap().path();
    assert_eq!(
        agent,
        f.path("local/activitywatch_native/profiles/research/data/aw-agent")
    );
    assert!(!f.path("local").exists());
    fs::create_dir_all(agent.parent().unwrap()).unwrap();
    fs::write(agent, b"not a directory").unwrap();
    assert!(matches!(
        resolve_native_runtime(&defaults, &env, "research"),
        Err(Error::WrongFileType)
    ));
}

#[test]
fn native_overrides_cannot_enter_roaming_legacy_namespaces() {
    let f = Fixture::new();
    let defaults =
        DesktopDefaults::windows(f.path("local")).with_legacy_data_base(f.path("roaming"));
    for name in ["activitywatch", "ActivityWatch-study"] {
        let mut env = Environment::default();
        env.paths.logs = Some(f.path("roaming").join(name).join("nested"));
        assert!(matches!(
            resolve_native_runtime(&defaults, &env, "research"),
            Err(Error::PathConflict("native and legacy directories"))
        ));
    }
}

#[cfg(unix)]
#[test]
fn native_runtime_rejects_both_directions_of_a_roaming_alias() {
    let f = Fixture::new();
    fs::create_dir(f.path("real")).unwrap();
    std::os::unix::fs::symlink(f.path("real"), f.path("roaming")).unwrap();
    let defaults =
        DesktopDefaults::windows(f.path("local")).with_legacy_data_base(f.path("roaming"));
    let mut env = Environment::default();
    resolve_native_runtime(&defaults, &env, "default").unwrap();
    env.paths.data = Some(f.path("roaming/activitywatch-study"));
    assert!(matches!(
        resolve_native_runtime(&defaults, &env, "default"),
        Err(Error::RedirectedPath)
    ));
    env.paths.data = Some(f.path("real/activitywatch-study"));
    assert!(matches!(
        resolve_native_runtime(&defaults, &env, "default"),
        Err(Error::PathConflict("native and legacy directories"))
    ));
}

#[cfg(windows)]
#[test]
fn unc_roaming_is_optional_only_for_native_local_paths() {
    let f = Fixture::new();
    let roaming = PathBuf::from(r"\\server\share\roaming");
    let defaults = DesktopDefaults::windows(f.path("local")).with_legacy_data_base(roaming.clone());
    let mut env = Environment::default();
    resolve_native_runtime(&defaults, &env, "default").unwrap();
    assert!(matches!(
        resolve(&defaults, &env, &options("default")),
        Err(Error::InvalidPath("legacy data base"))
    ));
    env.paths.config = Some(roaming);
    assert!(matches!(
        resolve_native_runtime(&defaults, &env, "default"),
        Err(Error::InvalidPath(_))
    ));
}

#[test]
fn native_runtime_rejects_conflicting_profile_selection() {
    let f = Fixture::new();
    let env = Environment {
        profile: Some("research".to_owned()),
        ..Default::default()
    };
    assert!(matches!(
        resolve_native_runtime(&f.defaults, &env, "default"),
        Err(Error::PathConflict(_))
    ));
}

#[test]
fn precedence_is_category_then_home_then_file_category_then_file_root_then_default() {
    let f = Fixture::new();
    f.config(Paths {
        root: Some(f.path("file")),
        data: Some(f.path("file-data")),
        logs: Some(f.path("file-logs")),
        ..Default::default()
    });
    let env = Environment {
        paths: Paths {
            root: Some(f.path("env")),
            data: Some(f.path("env-data")),
            ..Default::default()
        },
        ..Default::default()
    };
    let result = f.resolve(&env, &options("research")).unwrap();
    let roots = result.roots();
    assert_eq!(
        roots.get(Category::Data).path(),
        f.path("env-data/profiles/research")
    );
    assert_eq!(
        roots.get(Category::Data).source(),
        Source::EnvironmentCategory
    );
    assert_eq!(
        roots.get(Category::Logs).path(),
        f.path("env/logs/profiles/research")
    );
    assert_eq!(roots.get(Category::Logs).source(), Source::EnvironmentHome);
    let result = f
        .resolve(&Environment::default(), &options("research"))
        .unwrap();
    assert_eq!(
        result.roots().get(Category::Data).source(),
        Source::FileCategory
    );
    assert_eq!(
        result.roots().get(Category::Config).source(),
        Source::FileRoot
    );
    assert_eq!(
        result.roots().get(Category::Config).path(),
        f.path("file/config/profiles/research")
    );
}

#[test]
fn profile_selection_and_explicit_dbpath_are_independent() {
    let f = Fixture::new();
    let env = Environment {
        profile: Some("research".into()),
        ..Default::default()
    };
    let mut opts = options("second");
    opts.dbpath = Some(f.path("other/history.db"));
    let snapshot = f.resolve(&env, &opts).unwrap();
    assert_eq!(snapshot.profile().name(), "second");
    assert_eq!(
        snapshot.rust_database_path().unwrap(),
        f.path("other/history.db")
    );
    assert_eq!(
        snapshot.roots().get(Category::Data).path(),
        f.path("data/activitywatch-second")
    );
    opts.cli_profile = None;
    assert_eq!(f.resolve(&env, &opts).unwrap().profile().name(), "research");
    for name in [
        "../escape",
        "a/b",
        "a\\b",
        "UPPER",
        "-leading",
        "con",
        "lpt1",
    ] {
        assert!(matches!(Profile::parse(name), Err(Error::InvalidName)));
    }
}

#[test]
fn legacy_and_isolated_testing_are_explicit_and_partial_legacy_is_blocked() {
    let f = Fixture::new();
    let mut opts = options("testing");
    assert!(matches!(
        f.resolve(&Environment::default(), &opts),
        Err(Error::TestingLayoutRequired)
    ));
    opts.testing_layout = Some(TestingLayout::LegacyShared);
    let snapshot = f.resolve(&Environment::default(), &opts).unwrap();
    assert_eq!(
        snapshot.rust_database_path().unwrap(),
        f.path("data/activitywatch/aw-server-rust/sqlite-testing.db")
    );
    assert!(TestingLayout::from_evidence(true, true).is_err());
    assert_eq!(
        TestingLayout::from_evidence(false, true).unwrap(),
        TestingLayout::LegacyShared
    );
    let env = Environment {
        paths: Paths {
            data: Some(f.path("relocated")),
            ..Default::default()
        },
        ..Default::default()
    };
    assert!(matches!(
        f.resolve(&env, &opts),
        Err(Error::PartialLegacyTesting)
    ));
    let env = Environment {
        paths: Paths {
            root: Some(f.path("relocated")),
            ..Default::default()
        },
        ..Default::default()
    };
    assert!(matches!(
        f.resolve(&env, &opts),
        Err(Error::PathConflict(_))
    ));
    opts.testing_layout = None;
    let snapshot = f.resolve(&env, &opts).unwrap();
    assert_eq!(snapshot.testing_layout(), Some(TestingLayout::Isolated));
    assert_eq!(
        snapshot.rust_database_path().unwrap(),
        f.path("relocated/data/profiles/testing/aw-server-rust/sqlite.db")
    );
}

#[test]
fn config_legacy_version_and_atomic_create_only() {
    let f = Fixture::new();
    let legacy = Config::parse("[paths]\n").unwrap();
    assert_eq!(legacy.schema_version(), None);
    assert!(matches!(
        Config::parse("schema_version=99"),
        Err(Error::UnsupportedVersion(99))
    ));
    assert!(Config::parse("schema_version=0").is_err());
    assert!(Config::parse("[paths]\nunknown='secret'").is_err());
    assert!(Config::parse("[paths]\ndata=12").is_err());
    assert!(Config::parse("[paths]\nroot='relative'").is_err());
    assert!(Config::parse("[paths]\nroot='x'\nroot='y'").is_err());
    let file = f.path("new.toml");
    legacy.publish_new(&file).unwrap();
    let raw = fs::read_to_string(&file).unwrap();
    assert_eq!(
        Config::parse(&raw).unwrap().schema_version(),
        Some(SCHEMA_VERSION)
    );
    assert!(matches!(
        legacy.publish_new(&file),
        Err(Error::ConfigExists)
    ));
    assert_eq!(fs::read_to_string(&file).unwrap(), raw);
    assert_eq!(fs::read_dir(f.dir.path()).unwrap().count(), 1);
}

#[test]
fn explicit_discovery_file_never_falls_back() {
    let f = Fixture::new();
    f.config(Paths {
        root: Some(f.path("default-selected")),
        ..Default::default()
    });
    let path = f.path("explicit.toml");
    let env = Environment {
        paths_file: Some(path.clone()),
        ..Default::default()
    };
    assert!(f.resolve(&env, &options("default")).is_err());
    fs::write(&path, "invalid [[[\n").unwrap();
    assert!(matches!(
        f.resolve(&env, &options("default")),
        Err(Error::InvalidConfig)
    ));
    fs::write(&path, "").unwrap();
    let snapshot = f.resolve(&env, &options("default")).unwrap();
    assert_eq!(snapshot.discovery_file(), path);
    assert_eq!(
        snapshot.roots().get(Category::Data).source(),
        Source::PlatformDefault
    );
}

#[test]
fn malformed_env_and_missing_volume_are_errors() {
    let f = Fixture::new();
    assert!(Environment::from_lookup(
        |name| (name == "AW_DATA_DIR").then(|| OsString::from("relative"))
    )
    .is_err());
    let env = Environment::from_lookup(|name| {
        (name == "AW_ALLOW_EMPTY_DATA").then(|| OsString::from("1"))
    })
    .unwrap();
    assert!(env.allow_empty_data);
    let env = Environment::from_lookup(|name| {
        (name == "AW_ALLOW_EMPTY_DATA").then(|| OsString::from("true"))
    })
    .unwrap();
    assert!(!env.allow_empty_data);
    let mut opts = options("default");
    opts.required_volumes.push(f.path("unmounted"));
    assert!(matches!(f.resolve(&env, &opts), Err(Error::MissingVolume)));
    assert!(!f.path("unmounted").exists());
    fs::write(f.path("file"), "not a directory").unwrap();
    let env = Environment {
        paths: Paths {
            root: Some(f.path("file")),
            ..Default::default()
        },
        ..Default::default()
    };
    assert!(matches!(
        f.resolve(&env, &options("default")),
        Err(Error::WrongFileType)
    ));
}

#[test]
fn category_and_module_conflicts_are_blocked() {
    let f = Fixture::new();
    let env = Environment {
        paths: Paths {
            data: Some(f.path("shared")),
            config: Some(f.path("shared/nested")),
            ..Default::default()
        },
        ..Default::default()
    };
    assert!(matches!(
        f.resolve(&env, &options("default")),
        Err(Error::PathConflict(_))
    ));
    let mut opts = options("research");
    opts.module_overrides.push(ModuleOverride {
        module: "aw-agent".into(),
        category: Category::Data,
        base: f.path("custom"),
    });
    let snapshot = f.resolve(&Environment::default(), &opts).unwrap();
    let module = snapshot.module("aw-agent", Category::Data).unwrap();
    assert_eq!(module.path(), f.path("custom/profiles/research/aw-agent"));
    assert_eq!(module.source(), Source::ExplicitModule);
    opts.module_overrides.push(opts.module_overrides[0].clone());
    assert!(matches!(
        f.resolve(&Environment::default(), &opts),
        Err(Error::PathConflict(_))
    ));
}

#[test]
fn defaults_match_platform_specific_rust_layouts() {
    let f = Fixture::new();
    let env = Environment::default();
    let win = DesktopDefaults::windows(f.path("local"));
    let result = resolve(&win, &env, &options("research")).unwrap();
    assert_eq!(
        result.roots().get(Category::Data).path(),
        f.path("local/activitywatch-research")
    );
    assert_eq!(
        result.roots().get(Category::Config).path(),
        f.path("local/activitywatch-research")
    );
    assert_eq!(
        result.roots().get(Category::Cache).path(),
        f.path("local/activitywatch-research/Cache")
    );
    assert_eq!(
        result.roots().get(Category::Logs).path(),
        f.path("local/activitywatch-research/Logs")
    );
    let mac = DesktopDefaults::macos(f.path("support"), f.path("caches"), f.path("logs"));
    let result = resolve(&mac, &env, &options("default")).unwrap();
    assert_eq!(
        result.roots().get(Category::Config).path(),
        f.path("support/activitywatch")
    );
    assert_eq!(
        result.roots().get(Category::Logs).path(),
        f.path("logs/activitywatch")
    );
}

#[test]
fn discovery_never_selects_distinct_histories_automatically() {
    let f = Fixture::new();
    let target = f.path("target.db");
    let old = f.path("legacy.db");
    let other = f.path("other.db");
    assert_eq!(
        discover_database(&target, &[], false).unwrap(),
        DatabaseDiscovery::EmptyTarget {
            target: target.clone(),
            ignored_history: None
        }
    );
    fs::write(&old, b"synthetic").unwrap();
    assert_eq!(
        discover_database(&target, &[candidate(old.clone())], false).unwrap(),
        DatabaseDiscovery::SourceReviewRequired {
            source: old.clone(),
            target: target.clone()
        }
    );
    assert_eq!(
        discover_database(&target, &[candidate(old.clone())], true).unwrap(),
        DatabaseDiscovery::EmptyTarget {
            target: target.clone(),
            ignored_history: Some(old.clone())
        }
    );
    fs::write(&other, b"synthetic").unwrap();
    assert!(matches!(
        discover_database(&target, &[candidate(old.clone()), candidate(other)], true).unwrap(),
        DatabaseDiscovery::Ambiguous { .. }
    ));
    assert!(!target.exists());
    fs::write(&target, b"synthetic").unwrap();
    assert!(matches!(
        discover_database(&target, &[candidate(old)], false).unwrap(),
        DatabaseDiscovery::Ambiguous { .. }
    ));
    assert!(matches!(
        discover_database(&target, &[], false).unwrap(),
        DatabaseDiscovery::ExistingTarget { .. }
    ));
}

#[test]
fn required_candidate_and_orphan_sidecars_cannot_be_ignored() {
    let f = Fixture::new();
    let target = f.path("target.db");
    assert!(discover_database(
        &target,
        &[CandidatePath {
            path: f.path("missing.db"),
            required: true
        }],
        true
    )
    .is_err());
    fs::write(f.path("target.db-wal"), b"synthetic").unwrap();
    assert!(matches!(
        discover_database(&target, &[], true),
        Err(Error::PathConflict(_))
    ));
    assert!(!target.exists());
}

#[test]
fn hardlink_aliases_share_physical_identity_and_claim() {
    let f = Fixture::new();
    let first = f.path("first.db");
    let second = f.path("second.db");
    fs::write(&first, b"synthetic").unwrap();
    fs::hard_link(&first, &second).unwrap();
    assert!(DatabaseIdentity::open(&first)
        .unwrap()
        .same_file(&DatabaseIdentity::open(&second).unwrap()));
    assert!(matches!(
        discover_database(&first, &[candidate(second.clone())], false),
        Err(Error::PathConflict(_))
    ));
    let registry = OwnershipRegistry::default();
    let claim = registry.try_claim(&first).unwrap();
    assert!(matches!(
        registry.try_claim(&second),
        Err(Error::OwnershipConflict)
    ));
    drop(claim);
    let _claim = registry.try_claim(&second).unwrap();
}

#[test]
fn write_probe_is_explicit_and_leaves_no_file() {
    let f = Fixture::new();
    probe_existing_directory(f.dir.path()).unwrap();
    assert_eq!(fs::read_dir(f.dir.path()).unwrap().count(), 0);
    assert!(matches!(
        probe_existing_directory(&f.path("missing")),
        Err(Error::MissingVolume)
    ));
}

#[test]
fn snapshot_discovers_known_rust_history_including_legacy_bases() {
    let f = Fixture::new();
    let defaults =
        DesktopDefaults::windows(f.path("local")).with_legacy_data_base(f.path("roaming"));
    let old = f.path("roaming/activitywatch-research/aw-server-rust/sqlite.db");
    fs::create_dir_all(old.parent().unwrap()).unwrap();
    fs::write(&old, b"synthetic").unwrap();
    let env = Environment {
        paths: Paths {
            root: Some(f.path("relocated")),
            ..Default::default()
        },
        ..Default::default()
    };
    let snapshot = resolve(&defaults, &env, &options("research")).unwrap();
    assert_eq!(
        snapshot.discover_rust_database(&[]).unwrap(),
        DatabaseDiscovery::SourceReviewRequired {
            source: old,
            target: f.path("relocated/data/profiles/research/aw-server-rust/sqlite.db"),
        }
    );
    let other_profile = resolve(&defaults, &env, &options("default")).unwrap();
    assert!(matches!(
        other_profile.discover_rust_database(&[]).unwrap(),
        DatabaseDiscovery::EmptyTarget {
            ignored_history: None,
            ..
        }
    ));
    assert!(!f.path("relocated").exists());
}

#[test]
fn concurrent_publish_has_one_winner_and_preserves_complete_file() {
    let f = Fixture::new();
    let destination = f.path("paths.toml");
    let configs = [
        Config::new(Paths {
            root: Some(f.path("first")),
            ..Default::default()
        })
        .unwrap(),
        Config::new(Paths {
            root: Some(f.path("second")),
            ..Default::default()
        })
        .unwrap(),
    ];
    let barrier = std::sync::Barrier::new(2);
    let results = std::thread::scope(|scope| {
        let first = scope.spawn(|| {
            barrier.wait();
            configs[0].publish_new(&destination)
        });
        let second = scope.spawn(|| {
            barrier.wait();
            configs[1].publish_new(&destination)
        });
        [first.join().unwrap(), second.join().unwrap()]
    });
    assert_eq!(results.iter().filter(|result| result.is_ok()).count(), 1);
    assert_eq!(
        results
            .iter()
            .filter(|result| matches!(result, Err(Error::ConfigExists)))
            .count(),
        1
    );
    let actual = Config::parse(&fs::read_to_string(&destination).unwrap()).unwrap();
    assert_eq!(actual, configs[if results[0].is_ok() { 0 } else { 1 }]);
    assert_eq!(fs::read_dir(f.dir.path()).unwrap().count(), 1);
}

#[test]
fn testing_discovery_checks_both_layouts_before_allowing_empty() {
    let f = Fixture::new();
    let legacy = f.path("data/activitywatch/aw-server-rust/sqlite-testing.db");
    let isolated = f.path("data/activitywatch-testing/aw-server-rust/sqlite.db");
    for file in [&legacy, &isolated] {
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, b"synthetic").unwrap();
    }
    let env = Environment {
        paths: Paths {
            root: Some(f.path("relocated")),
            ..Default::default()
        },
        allow_empty_data: true,
        ..Default::default()
    };
    let snapshot = f.resolve(&env, &options("testing")).unwrap();
    assert!(
        matches!(snapshot.discover_rust_database(&[]).unwrap(), DatabaseDiscovery::Ambiguous { candidates } if candidates.len() == 2)
    );
    assert!(!f.path("relocated").exists());
}

#[cfg(unix)]
#[test]
fn symlink_ancestor_is_rejected() {
    let f = Fixture::new();
    fs::create_dir(f.path("real")).unwrap();
    std::os::unix::fs::symlink(f.path("real"), f.path("alias")).unwrap();
    let env = Environment {
        paths: Paths {
            root: Some(f.path("alias")),
            ..Default::default()
        },
        ..Default::default()
    };
    assert!(matches!(
        f.resolve(&env, &options("default")),
        Err(Error::RedirectedPath)
    ));
}

#[cfg(windows)]
#[test]
fn unavailable_drive_and_unsafe_windows_paths_are_rejected() {
    let f = Fixture::new();
    // Проверяем доступные буквы без изменения монтирования томов.
    let missing = (b'D'..=b'Z').map(|letter| PathBuf::from(format!("{}:\\", letter as char)))
        .find(|drive| matches!(fs::symlink_metadata(drive), Err(e) if e.kind() == std::io::ErrorKind::NotFound));
    if let Some(drive) = missing {
        let env = Environment {
            paths: Paths {
                root: Some(drive.join("aw-synthetic")),
                ..Default::default()
            },
            ..Default::default()
        };
        assert!(matches!(
            f.resolve(&env, &options("default")),
            Err(Error::MissingVolume)
        ));
    }
    for path in [
        r"C:relative",
        r"C:\safe\..\escape",
        r"C:\safe\NUL",
        r"C:\safe\file:stream",
        r"\\server\share\aw",
    ] {
        let env = Environment {
            paths: Paths {
                data: Some(PathBuf::from(path)),
                ..Default::default()
            },
            ..Default::default()
        };
        assert!(matches!(
            f.resolve(&env, &options("default")),
            Err(Error::InvalidPath(_))
        ));
    }
}
