use aw_config::{
    resolve, resolve_native_runtime, Category, DatabaseDiscovery, DesktopDefaults, Environment,
    ResolveOptions, TestingLayout,
};
use std::env;
use std::io;
use std::path::PathBuf;

#[cfg(any(windows, test))]
fn windows_defaults(
    local: Option<PathBuf>,
    roaming: Option<PathBuf>,
    require_legacy: bool,
) -> io::Result<DesktopDefaults> {
    let local = local
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "LocalAppData is unavailable"))?;
    let defaults = DesktopDefaults::windows(local);
    match roaming {
        Some(base) => Ok(defaults.with_legacy_data_base(base)),
        None if require_legacy => Err(io::Error::new(
            io::ErrorKind::NotFound,
            "Roaming AppData is unavailable",
        )),
        None => Ok(defaults),
    }
}

pub fn desktop_defaults() -> Result<DesktopDefaults, io::Error> {
    #[cfg(windows)]
    {
        windows_defaults(dirs::data_local_dir(), dirs::data_dir(), true)
    }
    #[cfg(target_os = "macos")]
    {
        let data = dirs::data_dir().ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::NotFound,
                "Application Support is unavailable",
            )
        })?;
        let cache = dirs::cache_dir()
            .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "Caches is unavailable"))?;
        let logs = data
            .parent()
            .map(|library| library.join("Logs"))
            .ok_or_else(|| {
                io::Error::new(io::ErrorKind::NotFound, "Library path is unavailable")
            })?;
        Ok(DesktopDefaults::macos(data, cache, logs))
    }
    #[cfg(target_os = "linux")]
    {
        let data = dirs::data_dir().ok_or_else(|| {
            io::Error::new(io::ErrorKind::NotFound, "XDG data directory is unavailable")
        })?;
        let config = dirs::config_dir().ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::NotFound,
                "XDG config directory is unavailable",
            )
        })?;
        let cache = dirs::cache_dir().ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::NotFound,
                "XDG cache directory is unavailable",
            )
        })?;
        Ok(DesktopDefaults::linux(data, config, cache))
    }
    #[cfg(not(any(windows, target_os = "macos", target_os = "linux")))]
    {
        Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "ActivityWatch path resolution is unsupported on this platform",
        ))
    }
}

pub fn testing_layout_from_environment() -> Result<Option<TestingLayout>, io::Error> {
    let Some(value) = env::var_os("AW_ENGINE_TESTING_LAYOUT") else {
        return Ok(None);
    };
    let value = value.into_string().map_err(|_| {
        io::Error::new(
            io::ErrorKind::InvalidInput,
            "AW_ENGINE_TESTING_LAYOUT must be valid UTF-8",
        )
    })?;
    match value.as_str() {
        "isolated" => Ok(Some(TestingLayout::Isolated)),
        "legacy-shared" => Ok(Some(TestingLayout::LegacyShared)),
        _ => Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "AW_ENGINE_TESTING_LAYOUT must be isolated or legacy-shared",
        )),
    }
}

pub fn has_path_configuration() -> bool {
    [
        "AW_PATHS_FILE",
        "AW_HOME",
        "AW_DATA_DIR",
        "AW_CONFIG_DIR",
        "AW_LOG_DIR",
        "AW_CACHE_DIR",
        "AW_PROFILE",
        "AW_ALLOW_EMPTY_DATA",
        "AW_ENGINE_TESTING_LAYOUT",
    ]
    .iter()
    .any(|name| env::var_os(name).is_some())
}

/// Разрешает только пути выбранного нового профиля, без открытия базы и
/// создания каталогов. Используется launcher для одинакового выбора модулей.
pub fn native_paths(profile: &str) -> Result<serde_json::Value, Box<dyn std::error::Error>> {
    if profile.eq_ignore_ascii_case("research") != aw_engine::research_edition() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "The research profile requires Research Edition",
        )
        .into());
    }
    #[cfg(windows)]
    let defaults = windows_defaults(
        dirs::data_local_dir(),
        dirs::data_dir().or_else(|| {
            env::var_os("APPDATA")
                .filter(|value| !value.is_empty())
                .map(PathBuf::from)
        }),
        false,
    )?;
    #[cfg(not(windows))]
    let defaults = desktop_defaults()?;
    let resolved = resolve_native_runtime(&defaults, &Environment::capture()?, profile)?;
    let mut modules = serde_json::Map::new();
    for module in ["aw-engine", "aw-agent", "aw-notify", "aw-sync"] {
        let mut paths = serde_json::Map::new();
        for category in Category::ALL {
            let path = resolved.module(module, category).ok_or_else(|| {
                io::Error::new(io::ErrorKind::InvalidData, "Native module path missing")
            })?;
            paths.insert(
                category.key().to_owned(),
                serde_json::to_value(path.path())?,
            );
        }
        modules.insert(module.to_owned(), serde_json::Value::Object(paths));
    }
    Ok(serde_json::json!({"schema": 1, "profile": profile, "modules": modules}))
}

pub fn resolve_database_path(
    defaults: &DesktopDefaults,
    environment: &Environment,
    dbpath: PathBuf,
    testing_layout: Option<TestingLayout>,
) -> Result<PathBuf, Box<dyn std::error::Error>> {
    if testing_layout.is_some() && environment.profile.as_deref() != Some("testing") {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "AW_ENGINE_TESTING_LAYOUT requires AW_PROFILE=testing",
        )
        .into());
    }

    let options = ResolveOptions {
        testing_layout,
        modules: vec!["aw-server-rust".to_owned()],
        dbpath: Some(dbpath),
        ..ResolveOptions::default()
    };
    let resolved = resolve(defaults, environment, &options)?;
    match resolved.discover_rust_database(&[])? {
        DatabaseDiscovery::ExistingTarget { target } => Ok(target),
        DatabaseDiscovery::SourceReviewRequired { .. } => Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "a legacy ActivityWatch database requires migration review",
        )
        .into()),
        DatabaseDiscovery::EmptyTarget { .. } => Err(io::Error::new(
            io::ErrorKind::NotFound,
            "the configured read-only ActivityWatch database does not exist",
        )
        .into()),
        DatabaseDiscovery::Ambiguous { .. } => Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "multiple ActivityWatch database candidates require migration review",
        )
        .into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::Path;
    use tempfile::TempDir;

    #[test]
    fn only_legacy_discovery_requires_roaming_app_data() {
        let temporary = TempDir::new().unwrap();
        let local = temporary.path().join("local");
        let defaults = windows_defaults(Some(local.clone()), None, false).unwrap();
        let native = resolve_native_runtime(&defaults, &Environment::default(), "default").unwrap();
        assert_eq!(
            native.roots().get(Category::Data).path(),
            local.join("activitywatch_native/profiles/default/data")
        );
        assert!(windows_defaults(Some(local), None, true).is_err());
        assert!(windows_defaults(None, None, false).is_err());
    }

    fn defaults(root: &Path) -> DesktopDefaults {
        let data = root.join("data");
        let config = root.join("config");
        let cache = root.join("cache");
        let roaming = root.join("roaming");
        for directory in [&data, &config, &cache, &roaming] {
            fs::create_dir_all(directory).expect("create test root");
        }
        DesktopDefaults::linux(data, config, cache).with_legacy_data_base(roaming)
    }

    fn create_database(path: &Path) {
        fs::create_dir_all(path.parent().expect("database parent"))
            .expect("create database parent");
        fs::write(path, b"synthetic database fixture").expect("create database fixture");
    }

    fn legacy_database(root: &Path) -> PathBuf {
        root.join("roaming")
            .join("activitywatch")
            .join("aw-server-rust")
            .join("sqlite.db")
    }

    #[test]
    fn accepts_the_explicit_database_when_it_is_the_only_candidate() {
        let temporary = TempDir::new().expect("temporary directory");
        let defaults = defaults(temporary.path());
        let dbpath = temporary.path().join("selected.sqlite");
        create_database(&dbpath);

        let resolved =
            resolve_database_path(&defaults, &Environment::default(), dbpath.clone(), None)
                .expect("resolve unique database");

        assert_eq!(resolved, dbpath);
    }

    #[test]
    fn requires_review_when_only_a_legacy_database_exists() {
        let temporary = TempDir::new().expect("temporary directory");
        let defaults = defaults(temporary.path());
        create_database(&legacy_database(temporary.path()));

        let error = resolve_database_path(
            &defaults,
            &Environment::default(),
            temporary.path().join("selected.sqlite"),
            None,
        )
        .expect_err("legacy history must block an implicit selection");

        assert!(error.to_string().contains("legacy ActivityWatch database"));
    }

    #[test]
    fn rejects_an_explicit_database_when_another_history_exists() {
        let temporary = TempDir::new().expect("temporary directory");
        let defaults = defaults(temporary.path());
        let dbpath = temporary.path().join("selected.sqlite");
        create_database(&dbpath);
        create_database(&legacy_database(temporary.path()));

        let error = resolve_database_path(&defaults, &Environment::default(), dbpath, None)
            .expect_err("multiple histories must remain ambiguous");

        assert!(error
            .to_string()
            .contains("multiple ActivityWatch database candidates"));
    }

    #[test]
    fn testing_profile_requires_an_explicit_layout() {
        let temporary = TempDir::new().expect("temporary directory");
        let defaults = defaults(temporary.path());
        let environment = Environment {
            profile: Some("testing".to_owned()),
            ..Environment::default()
        };

        let error = resolve_database_path(
            &defaults,
            &environment,
            temporary.path().join("selected.sqlite"),
            None,
        )
        .expect_err("testing profile layout must be explicit");

        assert!(error.to_string().contains("layout testing"));
    }
}
