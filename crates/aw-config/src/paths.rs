use crate::{discover_database, io, CandidatePath, Config, DatabaseDiscovery, Environment, Error};
use std::collections::BTreeMap;
use std::fs;
use std::io::{ErrorKind, Write};
use std::path::{Component, Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Category {
    Data,
    Config,
    Logs,
    Cache,
}

impl Category {
    pub const ALL: [Self; 4] = [Self::Data, Self::Config, Self::Logs, Self::Cache];

    pub const fn key(self) -> &'static str {
        match self {
            Self::Data => "data",
            Self::Config => "config",
            Self::Logs => "logs",
            Self::Cache => "cache",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Profile(String);

impl Profile {
    pub fn parse(name: &str) -> Result<Self, Error> {
        let name = if name.is_empty() { "default" } else { name };
        validate_name(name)?;
        Ok(Self(name.to_owned()))
    }

    pub fn name(&self) -> &str {
        &self.0
    }

    pub fn is_default(&self) -> bool {
        self.0 == "default"
    }

    pub fn is_testing(&self) -> bool {
        self.0 == "testing"
    }
}

fn validate_name(name: &str) -> Result<(), Error> {
    if name.is_empty()
        || name.len() > 32
        || !name.as_bytes()[0].is_ascii_alphanumeric()
        || !name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
        || reserved_name(name)
    {
        return Err(Error::InvalidName);
    }
    Ok(())
}

fn reserved_name(name: &str) -> bool {
    let stem = name
        .split('.')
        .next()
        .unwrap_or_default()
        .to_ascii_lowercase();
    matches!(stem.as_str(), "con" | "prn" | "aux" | "nul")
        || (stem.len() == 4
            && (stem.starts_with("com") || stem.starts_with("lpt"))
            && matches!(stem.as_bytes()[3], b'1'..=b'9'))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TestingLayout {
    Isolated,
    LegacyShared,
}

impl TestingLayout {
    /// В случае двух историй выбор должен быть подтверждён отдельно.
    pub fn from_evidence(isolated_exists: bool, legacy_exists: bool) -> Result<Self, Error> {
        match (isolated_exists, legacy_exists) {
            (true, true) => Err(Error::PathConflict("testing layouts")),
            (false, true) => Ok(Self::LegacyShared),
            _ => Ok(Self::Isolated),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DesktopPlatform {
    Windows,
    Linux,
    MacOs,
}

/// Входные базовые каталоги ОС. Адаптер приложения передаёт их явно;
/// здесь нет обращения к реальному домашнему каталогу или fallback на cwd.
#[derive(Debug, Clone)]
pub struct DesktopDefaults {
    platform: DesktopPlatform,
    data: PathBuf,
    config: PathBuf,
    cache: PathBuf,
    logs: PathBuf,
    legacy_data_bases: Vec<PathBuf>,
}

impl DesktopDefaults {
    pub fn windows(local_app_data: PathBuf) -> Self {
        Self {
            platform: DesktopPlatform::Windows,
            data: local_app_data.clone(),
            config: local_app_data.clone(),
            cache: local_app_data.clone(),
            logs: local_app_data,
            legacy_data_bases: Vec::new(),
        }
    }

    pub fn linux(data_home: PathBuf, config_home: PathBuf, cache_home: PathBuf) -> Self {
        Self {
            platform: DesktopPlatform::Linux,
            data: data_home,
            config: config_home,
            logs: cache_home.clone(),
            cache: cache_home,
            legacy_data_bases: Vec::new(),
        }
    }

    pub fn macos(application_support: PathBuf, caches: PathBuf, logs: PathBuf) -> Self {
        Self {
            platform: DesktopPlatform::MacOs,
            data: application_support.clone(),
            config: application_support,
            cache: caches,
            logs,
            legacy_data_bases: Vec::new(),
        }
    }

    /// Дополнительный исторический base, например %APPDATA% на Windows.
    /// Адаптер передаёт его явно, без обращения к глобальным настройкам ОС.
    pub fn with_legacy_data_base(mut self, base: PathBuf) -> Self {
        self.legacy_data_bases.push(base);
        self
    }

    pub fn discovery_file(&self) -> PathBuf {
        self.config.join("activitywatch").join("paths.toml")
    }

    fn validate(&self, native: bool) -> Result<(), Error> {
        for path in [&self.data, &self.config, &self.cache, &self.logs] {
            validate_absolute(path, "platform default")?;
        }
        for base in &self.legacy_data_bases {
            if native && is_unc(base) {
                continue;
            }
            validate_absolute(base, "legacy data base")?;
        }
        Ok(())
    }

    /// Штатные пути Rust-сервера. Python-specific вложенные каталоги
    /// передаются discovery адаптером отдельно.
    fn root(&self, kind: Category, appname: &str) -> PathBuf {
        match kind {
            Category::Data => self.data.join(appname),
            Category::Config => self.config.join(appname),
            Category::Cache if self.platform == DesktopPlatform::Windows => {
                self.cache.join(appname).join("Cache")
            }
            Category::Cache => self.cache.join(appname),
            Category::Logs => match self.platform {
                DesktopPlatform::Windows => self.logs.join(appname).join("Logs"),
                DesktopPlatform::Linux => self.logs.join(appname).join("log"),
                DesktopPlatform::MacOs => self.logs.join(appname),
            },
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    EnvironmentCategory,
    EnvironmentHome,
    FileCategory,
    FileRoot,
    PlatformDefault,
    ExplicitModule,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedPath {
    path: PathBuf,
    source: Source,
}

impl ResolvedPath {
    pub fn path(&self) -> &Path {
        &self.path
    }
    pub fn source(&self) -> Source {
        self.source
    }
}

#[derive(Debug, Clone)]
pub struct Roots([ResolvedPath; 4]);

impl Roots {
    pub fn get(&self, kind: Category) -> &ResolvedPath {
        &self.0[kind as usize]
    }
}

/// Явный runtime override. base — корень категории для данного модуля;
/// изоляция профиля и имя модуля добавляются резолвером. Формат хранения
/// override и его precedence в будущей общей схеме остаются предметом ADR.
#[derive(Debug, Clone)]
pub struct ModuleOverride {
    pub module: String,
    pub category: Category,
    pub base: PathBuf,
}

/// Входы решения. Имена всех задействованных модулей передаются до проверки,
/// чтобы проверить конфликты путей за один проход.
#[derive(Debug, Clone, Default)]
pub struct ResolveOptions {
    pub cli_profile: Option<String>,
    pub testing_layout: Option<TestingLayout>,
    pub modules: Vec<String>,
    pub module_overrides: Vec<ModuleOverride>,
    pub required_volumes: Vec<PathBuf>,
    pub dbpath: Option<PathBuf>,
}

#[derive(Debug, Clone)]
pub struct ResolvedConfig {
    profile: Profile,
    testing_layout: Option<TestingLayout>,
    roots: Roots,
    modules: BTreeMap<(String, Category), ResolvedPath>,
    discovery_file: PathBuf,
    schema_version: Option<u32>,
    dbpath: Option<PathBuf>,
    allow_empty_data: bool,
    rust_candidates: Vec<CandidatePath>,
}

impl ResolvedConfig {
    pub fn profile(&self) -> &Profile {
        &self.profile
    }
    pub fn roots(&self) -> &Roots {
        &self.roots
    }
    pub fn testing_layout(&self) -> Option<TestingLayout> {
        self.testing_layout
    }
    pub fn discovery_file(&self) -> &Path {
        &self.discovery_file
    }
    pub fn schema_version(&self) -> Option<u32> {
        self.schema_version
    }
    pub fn allow_empty_data(&self) -> bool {
        self.allow_empty_data
    }
    pub fn dbpath_override(&self) -> Option<&Path> {
        self.dbpath.as_deref()
    }

    /// Только предварительно проверенные модули входят в snapshot.
    pub fn module(&self, module: &str, kind: Category) -> Option<&ResolvedPath> {
        self.modules.get(&(module.to_owned(), kind))
    }

    pub fn rust_database_path(&self) -> Result<PathBuf, Error> {
        if let Some(path) = &self.dbpath {
            inspect(path, Expected::File, "dbpath")?;
            return Ok(path.clone());
        }
        let module = self
            .module("aw-server-rust", Category::Data)
            .ok_or(Error::InvalidPath("unregistered aw-server-rust module"))?;
        let filename = if self.testing_layout == Some(TestingLayout::LegacyShared) {
            "sqlite-testing.db"
        } else {
            "sqlite.db"
        };
        let path = module.path.join(filename);
        inspect(&path, Expected::File, "database")?;
        Ok(path)
    }

    /// Проверка цели и штатных исторических Rust-путей текущего профиля.
    /// Дополнительные известные истории, включая manual/legacy-dbpath,
    /// должны быть переданы адаптером. Открытие БД на запись не выполняется.
    pub fn discover_rust_database(
        &self,
        additional: &[CandidatePath],
    ) -> Result<DatabaseDiscovery, Error> {
        let mut candidates = self.rust_candidates.clone();
        candidates.extend_from_slice(additional);
        discover_database(
            &self.rust_database_path()?,
            &candidates,
            self.allow_empty_data,
        )
    }
}

fn explicit_root(file: &Config, env: &Environment, kind: Category) -> Option<ResolvedPath> {
    let (path, source) = if let Some(path) = env.paths.category(kind) {
        (path.to_owned(), Source::EnvironmentCategory)
    } else if let Some(root) = &env.paths.root {
        (root.join(kind.key()), Source::EnvironmentHome)
    } else if let Some(path) = file.paths.category(kind) {
        (path.to_owned(), Source::FileCategory)
    } else if let Some(root) = &file.paths.root {
        (root.join(kind.key()), Source::FileRoot)
    } else {
        return None;
    };
    Some(ResolvedPath { path, source })
}

fn profile_root(path: PathBuf, profile: &Profile) -> PathBuf {
    if profile.is_default() {
        path
    } else {
        path.join("profiles").join(profile.name())
    }
}

// UNC не может быть выбранным native-путём. Сетевой каталог Roaming
// не открываем даже для проверки пересечения с локальным профилем.
fn is_unc(path: &Path) -> bool {
    matches!(
        path.components().next(),
        Some(Component::Prefix(prefix))
            if matches!(prefix.kind(), std::path::Prefix::UNC(..) | std::path::Prefix::VerbatimUNC(..))
    )
}

fn legacy_namespace(component: Component<'_>) -> bool {
    component.as_os_str().to_str().is_some_and(|part| {
        part.eq_ignore_ascii_case("activitywatch")
            || part.to_ascii_lowercase().starts_with("activitywatch-")
    })
}

fn check_native_root(defaults: &DesktopDefaults, physical: &Path) -> Result<(), Error> {
    // Проверяем проекцию после inspect: в ней уже раскрыты короткие имена
    // существующих каталогов. Без компонента legacy пересечение невозможно.
    if !physical.components().any(legacy_namespace) {
        return Ok(());
    }
    let physical = comparison_path(physical);
    let check = |base: &Path| {
        if physical
            .strip_prefix(comparison_path(base))
            .ok()
            .and_then(|suffix| suffix.components().next())
            .is_some_and(legacy_namespace)
        {
            return Err(Error::PathConflict("native and legacy directories"));
        }
        Ok(())
    };
    for base in [
        &defaults.data,
        &defaults.config,
        &defaults.cache,
        &defaults.logs,
    ] {
        check(&inspect(base, Expected::Directory, "platform base")?.projected)?;
    }
    for base in &defaults.legacy_data_bases {
        if is_unc(base) {
            continue;
        }
        match inspect(base, Expected::Directory, "legacy data base") {
            Ok(info) => check(&info.projected)?,
            // На отсутствующем томе или под обычным файлом не может быть
            // выбранного каталога: сам он уже прошёл строгую проверку.
            Err(Error::WrongFileType | Error::MissingVolume) => continue,
            // Разрешаем ссылку только для сравнения с историческим путём.
            // Неоднозначный алиас по-прежнему блокирует выбор профиля.
            Err(Error::RedirectedPath) => {
                let target = fs::canonicalize(base).map_err(|_| Error::RedirectedPath)?;
                check(&target)?;
            }
            Err(error) => return Err(error),
        }
    }
    Ok(())
}

/// Общий снимок путей для нового native runtime. Модули получают собственные
/// каталоги, а legacy SQLite в этом режиме не обнаруживается и не открывается.
/// Выбор профиля должен быть явным; создание каталогов остаётся за владельцем
/// соответствующего модуля после проверки снимка.
pub fn resolve_native_runtime(
    defaults: &DesktopDefaults,
    env: &Environment,
    profile: &str,
) -> Result<ResolvedConfig, Error> {
    if profile.is_empty() || env.profile.as_deref().is_some_and(|name| name != profile) {
        return Err(Error::PathConflict("native profile selection"));
    }
    let profile = Profile::parse(profile)?;
    resolve_impl(
        defaults,
        env,
        &ResolveOptions {
            cli_profile: Some(profile.name().to_owned()),
            testing_layout: profile.is_testing().then_some(TestingLayout::Isolated),
            modules: ["aw-engine", "aw-agent", "aw-notify", "aw-sync"]
                .into_iter()
                .map(str::to_owned)
                .collect(),
            ..ResolveOptions::default()
        },
        true,
    )
}

/// Единая точка чтения и проверки конфигурации. Не создаёт каталоги и БД.
/// Обязательные anchors томов задаёт вызывающий адаптер (в частности mount
/// points Unix); существование каталога само по себе не доказывает mount identity.
pub fn resolve(
    defaults: &DesktopDefaults,
    env: &Environment,
    options: &ResolveOptions,
) -> Result<ResolvedConfig, Error> {
    resolve_impl(defaults, env, options, false)
}

fn resolve_impl(
    defaults: &DesktopDefaults,
    env: &Environment,
    options: &ResolveOptions,
    native: bool,
) -> Result<ResolvedConfig, Error> {
    defaults.validate(native)?;
    env.validate()?;
    for volume in &options.required_volumes {
        if !inspect(volume, Expected::Directory, "required volume")?.exists {
            return Err(Error::MissingVolume);
        }
    }
    // Underscore cannot be produced by the legacy appname's hyphen prefix.
    const NATIVE_NAMESPACE: &str = "activitywatch_native";
    let default_discovery = if native {
        defaults.config.join(NATIVE_NAMESPACE).join("paths.toml")
    } else {
        defaults.discovery_file()
    };
    let file = Config::load(&default_discovery, env)?;
    let profile = Profile::parse(
        options
            .cli_profile
            .as_deref()
            .or(env.profile.as_deref())
            .unwrap_or("default"),
    )?;
    let has_override = |kind| explicit_root(&file, env, kind).is_some();
    let layout = if profile.is_testing() {
        let full = has_override(Category::Data) && has_override(Category::Config);
        let layout = match (full, options.testing_layout) {
            (true, Some(TestingLayout::LegacyShared)) => {
                return Err(Error::PathConflict(
                    "legacy testing with relocated data and config",
                ))
            }
            (true, _) => TestingLayout::Isolated,
            (false, Some(layout)) => layout,
            (false, None) => return Err(Error::TestingLayoutRequired),
        };
        if layout == TestingLayout::LegacyShared
            && (Category::ALL.into_iter().any(has_override) || !options.module_overrides.is_empty())
        {
            return Err(Error::PartialLegacyTesting);
        }
        Some(layout)
    } else {
        None
    };
    let appname = if profile.is_default() || layout == Some(TestingLayout::LegacyShared) {
        "activitywatch".to_owned()
    } else {
        format!("activitywatch-{}", profile.name())
    };
    let roots = Roots(Category::ALL.map(|kind| {
        if let Some(mut root) = explicit_root(&file, env, kind) {
            root.path = if native {
                root.path
                    .join(NATIVE_NAMESPACE)
                    .join("profiles")
                    .join(profile.name())
            } else {
                profile_root(root.path, &profile)
            };
            root
        } else {
            ResolvedPath {
                path: if native {
                    defaults
                        .root(kind, NATIVE_NAMESPACE)
                        .join("profiles")
                        .join(profile.name())
                        .join(kind.key())
                } else {
                    defaults.root(kind, &appname)
                },
                source: Source::PlatformDefault,
            }
        }
    }));
    let mut checked_roots: Vec<(PathBuf, Source)> = Vec::new();
    for kind in Category::ALL {
        let root = roots.get(kind);
        let physical = inspect(root.path(), Expected::Directory, kind.key())?.projected;
        if native {
            check_native_root(defaults, &physical)?;
        }
        for (previous, source) in &checked_roots {
            let explicit = root.source != Source::PlatformDefault;
            let previous_explicit = *source != Source::PlatformDefault;
            if (explicit || previous_explicit) && equivalent(&physical, previous)
                || explicit && previous_explicit && overlaps(&physical, previous)
            {
                return Err(Error::PathConflict("category roots"));
            }
        }
        checked_roots.push((physical, root.source));
    }
    let mut overrides = BTreeMap::new();
    for item in &options.module_overrides {
        validate_name(&item.module)?;
        validate_absolute(&item.base, "module override")?;
        if !options.modules.contains(&item.module) {
            return Err(Error::InvalidPath("unregistered module override"));
        }
        if overrides
            .insert((item.module.clone(), item.category), &item.base)
            .is_some()
        {
            return Err(Error::PathConflict("duplicate module override"));
        }
    }
    let mut modules = BTreeMap::new();
    let mut checked_modules: Vec<(String, Category, Source, PathBuf)> = Vec::new();
    for module in &options.modules {
        validate_name(module)?;
        for kind in Category::ALL {
            let key = (module.clone(), kind);
            let resolved = if let Some(base) = overrides.get(&key) {
                ResolvedPath {
                    path: profile_root((*base).clone(), &profile).join(module),
                    source: Source::ExplicitModule,
                }
            } else {
                let root = roots.get(kind);
                ResolvedPath {
                    path: root.path.join(module),
                    source: root.source,
                }
            };
            let physical =
                inspect(resolved.path(), Expected::Directory, "module directory")?.projected;
            for (prev_module, prev_kind, prev_source, previous) in &checked_modules {
                let both_default = *prev_source == Source::PlatformDefault
                    && resolved.source == Source::PlatformDefault;
                if (module != prev_module || kind != *prev_kind && !both_default)
                    && overlaps(&physical, previous)
                {
                    return Err(Error::PathConflict("module directories"));
                }
            }
            if modules.insert(key, resolved.clone()).is_some() {
                return Err(Error::PathConflict("duplicate module"));
            }
            checked_modules.push((module.clone(), kind, resolved.source, physical));
        }
    }
    let mut rust_candidates = Vec::new();
    for base in std::iter::once(&defaults.data)
        .chain(defaults.legacy_data_bases.iter())
        .filter(|_| !native)
    {
        let layouts = if profile.is_testing() {
            vec![
                ("activitywatch", "sqlite-testing.db"),
                ("activitywatch-testing", "sqlite.db"),
            ]
        } else {
            vec![(appname.as_str(), "sqlite.db")]
        };
        for (app, filename) in layouts {
            rust_candidates.push(CandidatePath {
                path: base.join(app).join("aw-server-rust").join(filename),
                required: false,
            });
        }
    }
    let snapshot = ResolvedConfig {
        profile,
        testing_layout: layout,
        roots,
        modules,
        discovery_file: env.paths_file.clone().unwrap_or(default_discovery),
        schema_version: file.schema_version(),
        dbpath: options.dbpath.clone(),
        allow_empty_data: env.allow_empty_data,
        rust_candidates,
    };
    if snapshot.dbpath.is_some() || snapshot.module("aw-server-rust", Category::Data).is_some() {
        snapshot.rust_database_path()?;
    }
    Ok(snapshot)
}

pub(crate) fn validate_absolute(path: &Path, field: &'static str) -> Result<(), Error> {
    if !path.is_absolute() {
        return Err(Error::InvalidPath(field));
    }
    for component in path.components() {
        if component == Component::ParentDir {
            return Err(Error::InvalidPath(field));
        }
        #[cfg(windows)]
        match component {
            Component::Prefix(prefix) => {
                use std::path::Prefix;
                if !matches!(prefix.kind(), Prefix::Disk(_) | Prefix::VerbatimDisk(_)) {
                    return Err(Error::InvalidPath(field));
                }
            }
            Component::Normal(part) => {
                let part = part.to_str().ok_or(Error::InvalidPath(field))?;
                if part.ends_with([' ', '.'])
                    || part.contains([':', '<', '>', '"', '|', '?', '*'])
                    || reserved_name(part)
                {
                    return Err(Error::InvalidPath(field));
                }
            }
            _ => {}
        }
    }
    Ok(())
}

#[derive(Clone, Copy)]
pub(crate) enum Expected {
    File,
    Directory,
}

pub(crate) struct Inspection {
    pub exists: bool,
    pub projected: PathBuf,
}

fn redirected(metadata: &fs::Metadata) -> bool {
    if metadata.file_type().is_symlink() {
        return true;
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        // FILE_ATTRIBUTE_REPARSE_POINT, включая junctions и mount points.
        if metadata.file_attributes() & 0x400 != 0 {
            return true;
        }
    }
    false
}

/// Проверяет все существующие компоненты от корня до цели. Допускает
/// отсутствующий потомок доступного тома, но не отсутствующий корень тома.
/// Проекция нужна для сравнения физических путей до создания каталогов.
pub(crate) fn inspect(
    path: &Path,
    expected: Expected,
    field: &'static str,
) -> Result<Inspection, Error> {
    validate_absolute(path, field)?;
    let ancestors: Vec<_> = path.ancestors().take_while(|p| p.is_absolute()).collect();
    let mut last_existing = None;
    for ancestor in ancestors.iter().rev() {
        let metadata = match fs::symlink_metadata(ancestor) {
            Ok(metadata) => metadata,
            Err(error) if error.kind() == ErrorKind::NotFound => {
                let parent = last_existing.ok_or(Error::MissingVolume)?;
                let canonical =
                    fs::canonicalize(parent).map_err(|e| io("canonicalize ancestor", e))?;
                let suffix = path
                    .strip_prefix(parent)
                    .map_err(|_| Error::InvalidPath(field))?;
                return Ok(Inspection {
                    exists: false,
                    projected: canonical.join(suffix),
                });
            }
            Err(error) => return Err(io("inspect path", error)),
        };
        if redirected(&metadata) {
            return Err(Error::RedirectedPath);
        }
        let final_component = *ancestor == path;
        let want_file = final_component && matches!(expected, Expected::File);
        if (want_file && !metadata.is_file()) || (!want_file && !metadata.is_dir()) {
            return Err(Error::WrongFileType);
        }
        last_existing = Some(*ancestor);
    }
    let projected = fs::canonicalize(path).map_err(|e| io("canonicalize path", e))?;
    Ok(Inspection {
        exists: true,
        projected,
    })
}

fn comparison_path(path: &Path) -> PathBuf {
    #[cfg(windows)]
    {
        PathBuf::from(path.to_string_lossy().to_lowercase())
    }
    #[cfg(not(windows))]
    {
        path.to_owned()
    }
}

pub(crate) fn equivalent(left: &Path, right: &Path) -> bool {
    comparison_path(left) == comparison_path(right)
}

fn overlaps(left: &Path, right: &Path) -> bool {
    let left = comparison_path(left);
    let right = comparison_path(right);
    left.starts_with(&right) || right.starts_with(&left)
}

/// Явная проверка записи в существующий каталог с временным файлом.
/// Не создаёт рабочие каталоги и не заменяет проверку ACL/квоты при старте.
pub fn probe_existing_directory(directory: &Path) -> Result<(), Error> {
    if !inspect(directory, Expected::Directory, "write probe")?.exists {
        return Err(Error::MissingVolume);
    }
    let mut temp =
        tempfile::NamedTempFile::new_in(directory).map_err(|e| io("create write probe", e))?;
    temp.write_all(b"aw-config probe\n")
        .map_err(|e| io("write probe", e))?;
    temp.as_file()
        .sync_all()
        .map_err(|e| io("sync write probe", e))?;
    temp.close().map_err(|e| io("remove write probe", e))
}
