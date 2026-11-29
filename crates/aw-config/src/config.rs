use crate::paths::{inspect, validate_absolute, Expected};
use crate::{io, Category, Error};
use serde::{Deserialize, Serialize};
use std::ffi::OsString;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

pub const SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Paths {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub root: Option<PathBuf>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<PathBuf>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub config: Option<PathBuf>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub logs: Option<PathBuf>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cache: Option<PathBuf>,
}

impl Paths {
    pub fn category(&self, kind: Category) -> Option<&Path> {
        match kind {
            Category::Data => self.data.as_deref(),
            Category::Config => self.config.as_deref(),
            Category::Logs => self.logs.as_deref(),
            Category::Cache => self.cache.as_deref(),
        }
    }

    pub(crate) fn validate(&self) -> Result<(), Error> {
        if let Some(root) = &self.root {
            validate_absolute(root, "root")?;
        }
        for kind in Category::ALL {
            if let Some(path) = self.category(kind) {
                validate_absolute(path, kind.key())?;
            }
        }
        Ok(())
    }
}

/// Файл без schema_version совместим с существующим paths.toml.
/// Явная неизвестная версия отклоняется, включая 0.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Config {
    #[serde(skip_serializing_if = "Option::is_none")]
    schema_version: Option<u32>,
    pub paths: Paths,
}

impl Config {
    pub fn new(paths: Paths) -> Result<Self, Error> {
        let config = Self {
            schema_version: Some(SCHEMA_VERSION),
            paths,
        };
        config.validate()?;
        Ok(config)
    }

    pub fn parse(text: &str) -> Result<Self, Error> {
        // Ошибка TOML может содержать значения из файла. Не возвращаем её текст.
        let config: Self = toml::from_str(text).map_err(|_| Error::InvalidConfig)?;
        config.validate()?;
        Ok(config)
    }

    pub fn schema_version(&self) -> Option<u32> {
        self.schema_version
    }

    pub(crate) fn validate(&self) -> Result<(), Error> {
        if let Some(version) = self.schema_version {
            if version != SCHEMA_VERSION {
                return Err(Error::UnsupportedVersion(version));
            }
        }
        self.paths.validate()
    }

    /// Отсутствие штатного discovery-файла допустимо; явного — ошибка.
    /// Все остальные ошибки чтения и разбора распространяются вызывающему коду.
    pub fn load(default_file: &Path, env: &Environment) -> Result<Self, Error> {
        let explicit = env.paths_file.as_deref();
        let file = explicit.unwrap_or(default_file);
        let checked = inspect(file, Expected::File, "paths.toml")?;
        if !checked.exists && explicit.is_none() {
            return Ok(Self::default());
        }
        let raw = fs::read_to_string(file).map_err(|e| io("read paths.toml", e))?;
        Self::parse(&raw)
    }

    pub fn to_versioned_toml(&self) -> Result<String, Error> {
        self.validate()?;
        let versioned = Self::new(self.paths.clone())?;
        toml::to_string_pretty(&versioned).map_err(|_| Error::InvalidConfig)
    }

    /// Атомарная публикация нового файла в существующем каталоге.
    /// Существующий файл никогда не заменяется; переключение действующей
    /// конфигурации и durability каталога требуют отдельного ADR.
    pub fn publish_new(&self, destination: &Path) -> Result<(), Error> {
        let text = self.to_versioned_toml()?;
        if inspect(destination, Expected::File, "paths.toml")?.exists {
            return Err(Error::ConfigExists);
        }
        let parent = destination
            .parent()
            .ok_or(Error::InvalidPath("paths.toml"))?;
        if !inspect(parent, Expected::Directory, "config parent")?.exists {
            return Err(Error::MissingVolume);
        }
        let mut temp =
            tempfile::NamedTempFile::new_in(parent).map_err(|e| io("create config temp", e))?;
        temp.write_all(text.as_bytes())
            .map_err(|e| io("write config temp", e))?;
        temp.as_file()
            .sync_all()
            .map_err(|e| io("sync config temp", e))?;
        temp.persist_noclobber(destination).map_err(|e| {
            if e.error.kind() == std::io::ErrorKind::AlreadyExists {
                Error::ConfigExists
            } else {
                io("publish config", e.error)
            }
        })?;
        Ok(())
    }
}

/// Снимок входных переменных. Тесты и приложения могут передать значения
/// напрямую, не изменяя глобальное окружение процесса.
#[derive(Debug, Clone, Default)]
pub struct Environment {
    pub paths_file: Option<PathBuf>,
    pub paths: Paths,
    pub profile: Option<String>,
    pub allow_empty_data: bool,
}

impl Environment {
    pub fn capture() -> Result<Self, Error> {
        Self::from_lookup(std::env::var_os)
    }

    pub fn from_lookup(
        mut get: impl FnMut(&'static str) -> Option<OsString>,
    ) -> Result<Self, Error> {
        let paths_file = get("AW_PATHS_FILE").map(PathBuf::from);
        let paths = Paths {
            root: get("AW_HOME").map(PathBuf::from),
            data: get("AW_DATA_DIR").map(PathBuf::from),
            config: get("AW_CONFIG_DIR").map(PathBuf::from),
            logs: get("AW_LOG_DIR").map(PathBuf::from),
            cache: get("AW_CACHE_DIR").map(PathBuf::from),
        };
        let profile = get("AW_PROFILE")
            .map(|v| {
                v.into_string()
                    .map_err(|_| Error::InvalidEnvironment("AW_PROFILE"))
            })
            .transpose()?;
        let allow_empty_data = get("AW_ALLOW_EMPTY_DATA").is_some_and(|v| v == "1");
        let env = Self {
            paths_file,
            paths,
            profile,
            allow_empty_data,
        };
        env.validate()?;
        Ok(env)
    }

    pub(crate) fn validate(&self) -> Result<(), Error> {
        if let Some(file) = &self.paths_file {
            validate_absolute(file, "AW_PATHS_FILE")?;
        }
        self.paths.validate()
    }
}
