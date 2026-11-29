use crate::paths::{equivalent, inspect, Expected};
use crate::{io, Error};
use same_file::Handle;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

/// Физическая идентичность существующего файла, в том числе hardlink alias.
/// Handle удерживается на время сравнения; это не межпроцессный writer lock.
pub struct DatabaseIdentity {
    handle: Handle,
}

impl DatabaseIdentity {
    pub fn open(path: &Path) -> Result<Self, Error> {
        let checked = inspect(path, Expected::File, "database")?;
        if !checked.exists {
            return Err(io(
                "open database identity",
                std::io::ErrorKind::NotFound.into(),
            ));
        }
        let handle = Handle::from_path(path).map_err(|e| io("open database identity", e))?;
        Ok(Self { handle })
    }

    pub fn same_file(&self, other: &Self) -> bool {
        self.handle == other.handle
    }
}

/// Явный legacy-dbpath обязателен; кандидаты штатного discovery могут
/// отсутствовать. Недоступный том или неверный тип файла всегда ошибка.
#[derive(Debug, Clone)]
pub struct CandidatePath {
    pub path: PathBuf,
    pub required: bool,
}

/// Результат read-only discovery. Только ExistingTarget означает наличие
/// единственной известной истории на целевом пути. Для SourceReviewRequired и
/// Ambiguous вызывающий код должен остановить запуск и принять решение.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DatabaseDiscovery {
    ExistingTarget {
        target: PathBuf,
    },
    SourceReviewRequired {
        source: PathBuf,
        target: PathBuf,
    },
    EmptyTarget {
        target: PathBuf,
        ignored_history: Option<PathBuf>,
    },
    Ambiguous {
        candidates: Vec<PathBuf>,
    },
}

fn database_exists(path: &Path) -> Result<bool, Error> {
    let exists = inspect(path, Expected::File, "database")?.exists;
    for suffix in ["-wal", "-shm", "-journal"] {
        let mut sidecar = path.as_os_str().to_owned();
        sidecar.push(suffix);
        if inspect(Path::new(&sidecar), Expected::File, "database sidecar")?.exists && !exists {
            return Err(Error::PathConflict("orphaned database sidecar"));
        }
    }
    Ok(exists)
}

/// Принимает полный известный вызывающему адаптеру список кандидатов.
/// Не сканирует личные каталоги, не открывает SQLite и не выбирает историю
/// по размеру, времени изменения или порядку списка.
pub fn discover_database(
    target: &Path,
    alternatives: &[CandidatePath],
    allow_empty_data: bool,
) -> Result<DatabaseDiscovery, Error> {
    let target_exists = database_exists(target)?;
    let mut candidates = Vec::<(PathBuf, DatabaseIdentity)>::new();
    if target_exists {
        candidates.push((target.to_owned(), DatabaseIdentity::open(target)?));
    }
    for candidate in alternatives {
        if !database_exists(&candidate.path)? {
            if candidate.required {
                return Err(io(
                    "required database candidate",
                    std::io::ErrorKind::NotFound.into(),
                ));
            }
            continue;
        }
        let identity = DatabaseIdentity::open(&candidate.path)?;
        if let Some((previous, _)) = candidates
            .iter()
            .find(|(_, existing)| existing.same_file(&identity))
        {
            // Hardlink с другим именем может иметь собственные WAL/SHM.
            // Физическая идентичность main file не доказывает единство истории.
            let previous = inspect(previous, Expected::File, "database alias")?.projected;
            let current = inspect(&candidate.path, Expected::File, "database alias")?.projected;
            if !equivalent(&previous, &current) {
                return Err(Error::PathConflict("database path aliases"));
            }
        } else {
            candidates.push((candidate.path.clone(), identity));
        }
    }
    if candidates.len() > 1 {
        return Ok(DatabaseDiscovery::Ambiguous {
            candidates: candidates.into_iter().map(|(path, _)| path).collect(),
        });
    }
    if target_exists {
        return Ok(DatabaseDiscovery::ExistingTarget {
            target: target.to_owned(),
        });
    }
    let source = candidates.pop().map(|(path, _)| path);
    match source {
        Some(source) if !allow_empty_data => Ok(DatabaseDiscovery::SourceReviewRequired {
            source,
            target: target.to_owned(),
        }),
        source => Ok(DatabaseDiscovery::EmptyTarget {
            target: target.to_owned(),
            ignored_history: source,
        }),
    }
}

/// Локальный для одного registry primitive для проверки конфликтов разных
/// профилей, использующих физически один существующий файл. Не создаёт lock
/// file и не заявляет эксклюзивность между процессами или версиями продукта.
#[derive(Default)]
pub struct OwnershipRegistry {
    claims: Mutex<Vec<Arc<DatabaseIdentity>>>,
}

impl OwnershipRegistry {
    pub fn try_claim(&self, database: &Path) -> Result<OwnershipClaim<'_>, Error> {
        let identity = Arc::new(DatabaseIdentity::open(database)?);
        let mut claims = self.claims.lock().map_err(|_| Error::OwnershipConflict)?;
        if claims.iter().any(|existing| existing.same_file(&identity)) {
            return Err(Error::OwnershipConflict);
        }
        claims.push(Arc::clone(&identity));
        Ok(OwnershipClaim {
            registry: self,
            identity,
        })
    }
}

#[must_use = "claim releases on drop"]
pub struct OwnershipClaim<'a> {
    registry: &'a OwnershipRegistry,
    identity: Arc<DatabaseIdentity>,
}

impl Drop for OwnershipClaim<'_> {
    fn drop(&mut self) {
        let mut claims = self
            .registry
            .claims
            .lock()
            .unwrap_or_else(|poison| poison.into_inner());
        claims.retain(|identity| !Arc::ptr_eq(identity, &self.identity));
    }
}
