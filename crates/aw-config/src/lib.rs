//! Независимые primitives разрешения путей и проверки источников хранения.
//! До принятия ADR-002 API и версия схемы являются предварительными.
//! Разрешение путей не создаёт каталоги, базы или файлы конфигурации.

mod config;
mod database;
mod paths;

pub use config::{Config, Environment, Paths, SCHEMA_VERSION};
pub use database::{
    discover_database, CandidatePath, DatabaseDiscovery, DatabaseIdentity, OwnershipClaim,
    OwnershipRegistry,
};
pub use paths::{
    probe_existing_directory, resolve, resolve_native_runtime, Category, DesktopDefaults,
    DesktopPlatform, ModuleOverride, Profile, ResolveOptions, ResolvedConfig, ResolvedPath, Roots,
    Source, TestingLayout,
};

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("Некорректная конфигурация TOML или неизвестное поле")]
    InvalidConfig,
    #[error("Неподдерживаемая версия конфигурации: {0}")]
    UnsupportedVersion(u32),
    #[error("Некорректный путь: {0}")]
    InvalidPath(&'static str),
    #[error("Некорректное значение переменной: {0}")]
    InvalidEnvironment(&'static str),
    #[error("Некорректное имя профиля или модуля")]
    InvalidName,
    #[error("Необходимо явно определить layout testing-профиля")]
    TestingLayoutRequired,
    #[error("Частичный перенос legacy testing-профиля требует явного решения")]
    PartialLegacyTesting,
    #[error("Недоступен корень тома или обязательный каталог")]
    MissingVolume,
    #[error("Обнаружен symlink или reparse point")]
    RedirectedPath,
    #[error("Ожидался каталог или обычный файл соответствующего типа")]
    WrongFileType,
    #[error("Конфликт путей: {0}")]
    PathConflict(&'static str),
    #[error("Конфликт физической идентичности БД")]
    OwnershipConflict,
    #[error("Конфигурация уже существует")]
    ConfigExists,
    #[error("Ошибка файловой системы ({operation}): {source}")]
    Io {
        operation: &'static str,
        #[source]
        source: std::io::Error,
    },
}

fn io(operation: &'static str, source: std::io::Error) -> Error {
    Error::Io { operation, source }
}
