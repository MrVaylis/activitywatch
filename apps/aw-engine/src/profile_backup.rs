//! Offline backup/restore for the explicitly managed native v1 profile only.
use super::{
    valid_profile_id, PROFILE_DATABASE, PROFILE_ID_KEY, PROFILE_MARKER, PROFILE_MARKER_CONTENT,
};
use aw_datastore::NEWEST_DB_VERSION;
use rusqlite::{Connection, OpenFlags};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::{Component, Path, PathBuf};

const MANIFEST: &str = "manifest.json";
const INCOMPLETE: &str = "INCOMPLETE";
const COMPLETE: &str = "COMPLETE";
// V2 обозначает snapshot с полным набором native ledger и fork-семантикой
// восстановления. V1 читается только при наличии всех актуальных ledger.
const MANIFEST_VERSION: u32 = 2;
const NATIVE_PROFILE_FILES: &[&str] = &[
    PROFILE_MARKER,
    PROFILE_DATABASE,
    "engine.sqlite3-wal",
    "engine.sqlite3-shm",
    "engine.sqlite3-journal",
];

#[derive(Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
struct FileManifest {
    name: String,
    bytes: u64,
    sha256: String,
}

#[derive(Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
struct ProfileManifest {
    version: u32,
    schema_version: i32,
    profile_id: String,
    files: Vec<FileManifest>,
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

fn no_alias(metadata: &fs::Metadata) -> bool {
    if metadata.file_type().is_symlink() {
        return false;
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if metadata.file_attributes() & 0x400 != 0 {
            return false;
        }
    }
    true
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct FileIdentity {
    volume: u64,
    index: u64,
}

#[cfg(unix)]
fn metadata_identity(metadata: &fs::Metadata, directory: bool) -> io::Result<FileIdentity> {
    use std::os::unix::fs::MetadataExt;
    let correct_type = if directory {
        metadata.is_dir()
    } else {
        metadata.is_file() && metadata.nlink() == 1
    };
    if !no_alias(metadata) || !correct_type {
        return Err(invalid("Unexpected profile file type or hard link"));
    }
    Ok(FileIdentity {
        volume: metadata.dev(),
        index: metadata.ino(),
    })
}

#[cfg(unix)]
fn handle_identity(file: &File, directory: bool) -> io::Result<FileIdentity> {
    metadata_identity(&file.metadata()?, directory)
}

#[cfg(windows)]
fn handle_identity(file: &File, directory: bool) -> io::Result<FileIdentity> {
    windows_fs::identity(file, directory)
}

#[cfg(unix)]
fn path_identity(path: &Path, directory: bool) -> io::Result<FileIdentity> {
    metadata_identity(&fs::symlink_metadata(path)?, directory)
}

#[cfg(windows)]
fn path_identity(path: &Path, directory: bool) -> io::Result<FileIdentity> {
    use std::os::windows::fs::OpenOptionsExt;
    let mut options = OpenOptions::new();
    options.access_mode(0x80); // FILE_READ_ATTRIBUTES, в том числе для locked marker.
    windows_fs::configure_open(&mut options, directory, false);
    handle_identity(&options.open(path)?, directory)
}

fn verify_handle(path: &Path, file: &File, directory: bool) -> io::Result<()> {
    if handle_identity(file, directory)? != path_identity(path, directory)? {
        return Err(invalid("Profile path changed while its handle was open"));
    }
    Ok(())
}

fn open_checked(path: &Path, directory: bool, writable: bool, freeze: bool) -> io::Result<File> {
    let before = path_identity(path, directory)?;
    let mut options = OpenOptions::new();
    options.read(true).write(writable);
    #[cfg(windows)]
    windows_fs::configure_open(&mut options, directory, freeze);
    #[cfg(unix)]
    let _ = freeze;
    let file = options.open(path)?;
    if handle_identity(&file, directory)? != before {
        return Err(invalid("Profile file changed during open"));
    }
    verify_handle(path, &file, directory)?;
    Ok(file)
}

// Windows удерживает каждый каталог без FILE_SHARE_DELETE. Unix проверяет
// dev/inode до и после операций; переименования Unix этим не блокируются.
struct DirectoryGuard(Vec<(PathBuf, File)>);

impl DirectoryGuard {
    fn verify(&self) -> io::Result<()> {
        for (path, file) in &self.0 {
            verify_handle(path, file, true)?;
        }
        Ok(())
    }

    fn sync(&self) -> io::Result<()> {
        #[cfg(unix)]
        {
            self.0
                .last()
                .ok_or_else(|| invalid("Missing directory handle"))?
                .1
                .sync_all()?;
        }
        // Windows не предоставляет здесь эквивалент POSIX fsync каталога.
        Ok(())
    }
}

fn real_directory(path: &Path) -> io::Result<DirectoryGuard> {
    if !path.is_absolute() || path.components().any(|part| part == Component::ParentDir) {
        return Err(invalid("Profile paths must be absolute"));
    }
    let mut ancestors: Vec<_> = path
        .ancestors()
        .filter(|p| !p.as_os_str().is_empty())
        .collect();
    ancestors.reverse();
    let mut handles = Vec::with_capacity(ancestors.len());
    for ancestor in ancestors {
        handles.push((
            ancestor.to_owned(),
            open_checked(ancestor, true, false, false)?,
        ));
    }
    let guard = DirectoryGuard(handles);
    guard.verify()?;
    Ok(guard)
}

fn regular_file(path: &Path) -> io::Result<()> {
    path_identity(path, false).map(|_| ())
}

fn create_private_directory(path: &Path) -> io::Result<DirectoryGuard> {
    let parent = path
        .parent()
        .ok_or_else(|| invalid("Destination has no parent"))?;
    let parent_guard = real_directory(parent)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        fs::DirBuilder::new().mode(0o700).create(path)?;
    }
    #[cfg(windows)]
    windows_fs::create_private_directory(path)?;
    parent_guard.verify()?;
    let guard = real_directory(path)?;
    let (_, directory) = guard
        .0
        .last()
        .ok_or_else(|| invalid("Missing destination directory"))?;
    verify_private(directory, true)?;
    Ok(guard)
}

fn require_separate_destination(source: &Path, destination: &Path) -> io::Result<DirectoryGuard> {
    if !destination.is_absolute()
        || destination
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err(invalid(
            "Destination must be an absolute path without parent traversal",
        ));
    }
    let parent = destination
        .parent()
        .ok_or_else(|| invalid("Destination has no parent"))?;
    let parent_guard = real_directory(parent)?;
    let source_identity = path_identity(source, true)?;
    for (_, ancestor) in &parent_guard.0 {
        if handle_identity(ancestor, true)? == source_identity {
            return Err(invalid("Destination must be outside the source directory"));
        }
    }
    // Refuse existing entries before opening or copying anything into them.
    match fs::symlink_metadata(destination) {
        Ok(_) => Err(io::Error::new(
            io::ErrorKind::AlreadyExists,
            "Destination already exists",
        )),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(parent_guard),
        Err(error) => Err(error),
    }
}

#[cfg(unix)]
fn verify_private(file: &File, _directory: bool) -> io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    if file.metadata()?.permissions().mode() & 0o077 != 0 {
        return Err(invalid("Profile destination is not private"));
    }
    Ok(())
}

#[cfg(windows)]
fn verify_private(file: &File, directory: bool) -> io::Result<()> {
    windows_fs::verify_private(file, directory)
}

#[cfg(windows)]
mod windows_fs {
    use super::{invalid, no_alias, FileIdentity};
    use std::ffi::{c_void, OsStr};
    use std::fs::{File, OpenOptions};
    use std::io;
    use std::mem::{size_of, MaybeUninit};
    use std::os::windows::{ffi::OsStrExt, fs::OpenOptionsExt, io::AsRawHandle};
    use std::path::Path;
    use std::ptr;

    const FILE_FLAG_OPEN_REPARSE_POINT: u32 = 0x0020_0000;
    const FILE_FLAG_BACKUP_SEMANTICS: u32 = 0x0200_0000;
    const FILE_SHARE_READ: u32 = 1;
    const FILE_SHARE_WRITE: u32 = 2;
    const DACL_SECURITY_INFORMATION: u32 = 4;
    const SE_FILE_OBJECT: u32 = 1;

    #[repr(C)]
    struct FileInformation {
        attributes: u32,
        creation_time: [u32; 2],
        last_access_time: [u32; 2],
        last_write_time: [u32; 2],
        volume_serial: u32,
        size_high: u32,
        size_low: u32,
        links: u32,
        index_high: u32,
        index_low: u32,
    }

    #[repr(C)]
    struct SecurityAttributes {
        length: u32,
        descriptor: *mut c_void,
        inherit_handle: i32,
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileInformationByHandle(
            handle: *mut c_void,
            information: *mut FileInformation,
        ) -> i32;
        fn CreateDirectoryW(path: *const u16, attributes: *mut SecurityAttributes) -> i32;
        fn LocalFree(memory: *mut c_void) -> *mut c_void;
    }

    #[link(name = "advapi32")]
    unsafe extern "system" {
        fn ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl: *const u16,
            revision: u32,
            descriptor: *mut *mut c_void,
            size: *mut u32,
        ) -> i32;
        fn GetSecurityInfo(
            handle: *mut c_void,
            object_type: u32,
            security_information: u32,
            owner: *mut *mut c_void,
            group: *mut *mut c_void,
            dacl: *mut *mut c_void,
            sacl: *mut *mut c_void,
            descriptor: *mut *mut c_void,
        ) -> u32;
        fn ConvertSecurityDescriptorToStringSecurityDescriptorW(
            descriptor: *mut c_void,
            revision: u32,
            security_information: u32,
            sddl: *mut *mut u16,
            length: *mut u32,
        ) -> i32;
    }

    struct LocalAllocation(*mut c_void);

    impl Drop for LocalAllocation {
        fn drop(&mut self) {
            if !self.0.is_null() {
                // Буфер выделен Win32 LocalAlloc и принадлежит только этому объекту.
                unsafe { LocalFree(self.0) };
            }
        }
    }

    fn wide(value: &OsStr) -> io::Result<Vec<u16>> {
        let mut units: Vec<_> = value.encode_wide().collect();
        if units.contains(&0) {
            return Err(invalid("Invalid Windows path"));
        }
        units.push(0);
        Ok(units)
    }

    pub(super) fn configure_open(options: &mut OpenOptions, directory: bool, freeze: bool) {
        let flags = FILE_FLAG_OPEN_REPARSE_POINT
            | if directory {
                FILE_FLAG_BACKUP_SEMANTICS
            } else {
                0
            };
        options
            .custom_flags(flags)
            .share_mode(FILE_SHARE_READ | if freeze { 0 } else { FILE_SHARE_WRITE });
    }

    pub(super) fn identity(file: &File, directory: bool) -> io::Result<FileIdentity> {
        let metadata = file.metadata()?;
        let correct_type = if directory {
            metadata.is_dir()
        } else {
            metadata.is_file()
        };
        if !no_alias(&metadata) || !correct_type {
            return Err(invalid("Unexpected profile file type or reparse point"));
        }
        let mut information = MaybeUninit::<FileInformation>::uninit();
        // Win32 заполняет структуру целиком при успешном возврате.
        if unsafe { GetFileInformationByHandle(file.as_raw_handle(), information.as_mut_ptr()) }
            == 0
        {
            return Err(io::Error::last_os_error());
        }
        let information = unsafe { information.assume_init() };
        if !directory && information.links != 1 {
            return Err(invalid("Profile file has multiple hard links"));
        }
        let identity = FileIdentity {
            volume: u64::from(information.volume_serial),
            index: (u64::from(information.index_high) << 32) | u64::from(information.index_low),
        };
        if identity.index == 0 {
            return Err(invalid(
                "Windows filesystem did not provide a file identity",
            ));
        }
        Ok(identity)
    }

    pub(super) fn create_private_directory(path: &Path) -> io::Result<()> {
        // Protected DACL применяется атомарно при создании каталога.
        // Права выдаются OWNER RIGHTS и LOCAL SYSTEM, с наследованием в файлы.
        let sddl = wide(OsStr::new("D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)"))?;
        let mut descriptor = LocalAllocation(ptr::null_mut());
        if unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl.as_ptr(),
                1,
                &mut descriptor.0,
                ptr::null_mut(),
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        let mut attributes = SecurityAttributes {
            length: size_of::<SecurityAttributes>() as u32,
            descriptor: descriptor.0,
            inherit_handle: 0,
        };
        let path = wide(path.as_os_str())?;
        if unsafe { CreateDirectoryW(path.as_ptr(), &mut attributes) } == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    pub(super) fn verify_private(file: &File, directory: bool) -> io::Result<()> {
        let mut descriptor = LocalAllocation(ptr::null_mut());
        // Проверяем фактическую DACL открытого объекта, не повторно разрешённого пути.
        let status = unsafe {
            GetSecurityInfo(
                file.as_raw_handle(),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION,
                ptr::null_mut(),
                ptr::null_mut(),
                ptr::null_mut(),
                ptr::null_mut(),
                &mut descriptor.0,
            )
        };
        if status != 0 {
            return Err(io::Error::from_raw_os_error(status as i32));
        }
        let mut encoded = ptr::null_mut::<u16>();
        let mut length = 0;
        if unsafe {
            ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor.0,
                1,
                DACL_SECURITY_INFORMATION,
                &mut encoded,
                &mut length,
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        let _encoded_owner = LocalAllocation(encoded.cast());
        if encoded.is_null() || length == 0 {
            return Err(invalid("Cannot read destination DACL"));
        }
        // API возвращает длину с завершающим NUL; буфер жив до конца функции.
        let units = unsafe { std::slice::from_raw_parts(encoded, length as usize) };
        let sddl = String::from_utf16_lossy(units)
            .trim_end_matches('\0')
            .to_owned();
        if !is_private_dacl(&sddl, directory) {
            return Err(invalid(
                "Destination DACL is not restricted to owner and system",
            ));
        }
        Ok(())
    }

    pub(super) fn is_private_dacl(sddl: &str, directory: bool) -> bool {
        let Some((flags, aces)) = sddl
            .strip_prefix("D:")
            .and_then(|value| value.split_once('('))
        else {
            return false;
        };
        if directory && !flags.contains('P') {
            return false;
        }
        let Some(aces) = aces.strip_suffix(')') else {
            return false;
        };
        let mut owner = false;
        let mut system = false;
        for ace in aces.split(")(") {
            let fields: Vec<_> = ace.split(';').collect();
            if fields.len() != 6 {
                return false;
            }
            let valid_flags = if directory {
                matches!(fields[1], "OICI" | "CIOI")
            } else {
                matches!(fields[1], "" | "ID")
            };
            if fields[0] != "A"
                || !matches!(fields[2], "FA" | "0x1f01ff")
                || !fields[3].is_empty()
                || !fields[4].is_empty()
                || !valid_flags
            {
                return false;
            }
            match fields[5] {
                "OW" | "S-1-3-4" if !owner => owner = true,
                "SY" | "S-1-5-18" if !system => system = true,
                _ => return false,
            }
        }
        owner && system
    }
}

fn new_file(path: &Path) -> io::Result<File> {
    let mut options = OpenOptions::new();
    options.read(true).write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    #[cfg(windows)]
    windows_fs::configure_open(&mut options, false, false);
    let file = options.open(path)?;
    verify_handle(path, &file, false)?;
    verify_private(&file, false)?;
    Ok(file)
}

fn write_new(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let mut file = new_file(path)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    verify_handle(path, &file, false)
}

fn check_entries(path: &Path, allowed: &[&str]) -> io::Result<()> {
    for entry in fs::read_dir(path)? {
        let entry = entry?;
        if !entry
            .file_name()
            .to_str()
            .is_some_and(|name| allowed.contains(&name))
        {
            return Err(invalid("Profile contains unexpected files"));
        }
        regular_file(&entry.path())?;
    }
    Ok(())
}

fn lock_profile(source: &Path) -> io::Result<File> {
    let path = source.join(PROFILE_MARKER);
    let mut marker = open_checked(&path, false, true, false)?;
    marker
        .try_lock()
        .map_err(|_| invalid("Profile writer is active or lock unavailable"))?;
    let mut content = Vec::new();
    (&mut marker).take(128).read_to_end(&mut content)?;
    if content != PROFILE_MARKER_CONTENT {
        return Err(invalid("Invalid native profile marker"));
    }
    verify_handle(&path, &marker, false)?;
    regular_file(&source.join(PROFILE_DATABASE))?;
    check_entries(source, NATIVE_PROFILE_FILES)?;
    Ok(marker)
}

fn verify_receipt_ledgers(connection: &Connection) -> io::Result<()> {
    let mut statement = connection
        .prepare("SELECT name, type, \"notnull\", pk FROM pragma_table_info(?1) ORDER BY cid")
        .map_err(|_| invalid("Cannot inspect native receipt ledgers"))?;
    for (table, scope) in [
        ("aw_v1_receipts", Some(("bucketrow", "INTEGER"))),
        ("aw_v1_setting_receipts", Some(("key", "TEXT"))),
        ("aw_v1_bucket_receipts", Some(("bucket", "TEXT"))),
        ("aw_v1_import_receipts", None),
    ] {
        let is_table: bool = connection
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name=?1)",
                [table],
                |row| row.get(0),
            )
            .map_err(|_| invalid("Cannot inspect native receipt ledger"))?;
        if !is_table {
            return Err(invalid("Native receipt ledger is missing"));
        }
        let mut expected = Vec::with_capacity(4);
        if let Some((name, kind)) = scope {
            expected.push((name, kind, 1, 1));
        }
        expected.push(("request_id", "TEXT", 1, if scope.is_some() { 2 } else { 1 }));
        expected.push(("fingerprint", "TEXT", 1, 0));
        expected.push(("receipt", "TEXT", 1, 0));
        let rows = statement
            .query_map([table], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, i32>(2)?,
                    row.get::<_, i32>(3)?,
                ))
            })
            .map_err(|_| invalid("Cannot inspect native receipt ledger"))?;
        let actual = rows
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| invalid("Cannot inspect native receipt ledger"))?;
        if actual.len() != expected.len()
            || actual.iter().zip(expected).any(|(actual, expected)| {
                actual.0 != expected.0
                    || actual.1 != expected.1
                    || actual.2 != expected.2
                    || actual.3 != expected.3
            })
        {
            return Err(invalid("Native receipt ledger schema mismatch"));
        }
    }
    Ok(())
}

fn sqlite_identity(connection: &Connection) -> io::Result<(i32, String)> {
    let schema: i32 = connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(|_| invalid("Cannot read profile schema"))?;
    if schema != NEWEST_DB_VERSION {
        return Err(invalid("Unsupported native profile schema"));
    }
    verify_receipt_ledgers(connection)?;
    // integrity_check проверяет страницы SQLite, но не замечает отсутствие
    // обязательной таблицы или колонки после частичной миграции.
    let tables: i64 = connection
        .query_row(
            "SELECT count(*) FROM sqlite_master WHERE type='table'
             AND name IN ('key_value', 'buckets', 'events')",
            [],
            |row| row.get(0),
        )
        .map_err(|_| invalid("Cannot inspect native profile tables"))?;
    if tables != 3 {
        return Err(invalid("Native profile table is missing"));
    }
    for sql in [
        "SELECT key, value, last_modified FROM key_value LIMIT 0",
        "SELECT id, name, type, client, hostname, created, data FROM buckets LIMIT 0",
        "SELECT id, bucketrow, starttime, endtime, data FROM events LIMIT 0",
    ] {
        connection
            .prepare(sql)
            .map_err(|_| invalid("Native profile column is missing"))?;
    }
    let identities: i64 = connection
        .query_row(
            "SELECT count(*) FROM key_value WHERE key=?1",
            [PROFILE_ID_KEY],
            |row| row.get(0),
        )
        .map_err(|_| invalid("Cannot verify native profile identity"))?;
    if identities != 1 {
        return Err(invalid("Native profile identity must be unique"));
    }
    let id: String = connection
        .query_row(
            "SELECT value FROM key_value WHERE key=?1",
            [PROFILE_ID_KEY],
            |row| row.get(0),
        )
        .map_err(|_| invalid("Native profile identity is missing"))?;
    if !valid_profile_id(&id) {
        return Err(invalid("Invalid native profile identity"));
    }
    Ok((schema, id))
}

fn verify_sqlite(path: &Path) -> io::Result<(i32, String)> {
    let mut file = open_checked(path, false, false, true)?;
    verify_sqlite_handle(path, &mut file)
}

fn verify_sqlite_handle(path: &Path, file: &mut File) -> io::Result<(i32, String)> {
    verify_handle(path, file, false)?;
    file.seek(SeekFrom::Start(0))?;
    // Reject WAL-mode or non-SQLite files before opening them: read-only
    // SQLite may otherwise create WAL/SHM sidecars in the backup directory.
    let mut header = [0u8; 100];
    file.read_exact(&mut header)?;
    if &header[..16] != b"SQLite format 3\0" || header[18] != 1 || header[19] != 1 {
        return Err(invalid("Snapshot is not a standalone SQLite database"));
    }
    let connection = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(|_| invalid("Cannot open profile snapshot"))?;
    let journal: String = connection
        .pragma_query_value(None, "journal_mode", |row| row.get(0))
        .map_err(|_| invalid("Cannot verify snapshot journal mode"))?;
    if journal != "delete" {
        return Err(invalid("Snapshot is not a standalone SQLite database"));
    }
    let mut stmt = connection
        .prepare("PRAGMA integrity_check")
        .map_err(|_| invalid("Cannot check snapshot integrity"))?;
    let mut rows = stmt
        .query([])
        .map_err(|_| invalid("Cannot check snapshot integrity"))?;
    let row = rows
        .next()
        .map_err(|_| invalid("Snapshot integrity check failed"))?
        .ok_or_else(|| invalid("Snapshot integrity check returned no result"))?;
    let result: String = row
        .get(0)
        .map_err(|_| invalid("Invalid integrity check result"))?;
    if result != "ok"
        || rows
            .next()
            .map_err(|_| invalid("Snapshot integrity check failed"))?
            .is_some()
    {
        return Err(invalid("Snapshot integrity check failed"));
    }
    let mut foreign_keys = connection
        .prepare("PRAGMA foreign_key_check")
        .map_err(|_| invalid("Cannot check snapshot foreign keys"))?;
    if foreign_keys
        .query([])
        .map_err(|_| invalid("Cannot check snapshot foreign keys"))?
        .next()
        .map_err(|_| invalid("Snapshot foreign-key check failed"))?
        .is_some()
    {
        return Err(invalid("Snapshot foreign-key check failed"));
    }
    let identity = sqlite_identity(&connection)?;
    verify_handle(path, file, false)?;
    Ok(identity)
}

fn file_manifest(root: &Path, name: &str) -> io::Result<FileManifest> {
    let path = root.join(name);
    let mut file = open_checked(&path, false, false, true)?;
    file_manifest_handle(&path, name, &mut file)
}

fn file_manifest_handle(path: &Path, name: &str, file: &mut File) -> io::Result<FileManifest> {
    verify_handle(path, file, false)?;
    file.seek(SeekFrom::Start(0))?;
    let expected = file.metadata()?.len();
    let mut digest = Sha256::new();
    let mut bytes = 0u64;
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let count = file.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        bytes = bytes
            .checked_add(count as u64)
            .ok_or_else(|| invalid("File length overflow"))?;
        digest.update(&buffer[..count]);
    }
    if bytes != expected || file.metadata()?.len() != expected {
        return Err(invalid("Profile file changed during hashing"));
    }
    verify_handle(path, file, false)?;
    Ok(FileManifest {
        name: name.into(),
        bytes,
        sha256: format!("{:x}", digest.finalize()),
    })
}

fn read_manifest(root: &Path) -> io::Result<ProfileManifest> {
    read_manifest_with_state(root, false)
}

fn read_manifest_with_state(root: &Path, staging: bool) -> io::Result<ProfileManifest> {
    let root_guard = real_directory(root)?;
    let mut allowed = vec![PROFILE_MARKER, PROFILE_DATABASE, MANIFEST, COMPLETE];
    if staging {
        allowed.push(INCOMPLETE);
        regular_file(&root.join(INCOMPLETE))?;
    }
    check_entries(root, &allowed)?;
    for name in [PROFILE_MARKER, PROFILE_DATABASE, MANIFEST, COMPLETE] {
        regular_file(&root.join(name))?;
    }
    let complete = open_checked(&root.join(COMPLETE), false, false, true)?;
    if complete.metadata()?.len() != 0 {
        return Err(invalid("Invalid backup completion marker"));
    }
    let mut marker = open_checked(&root.join(PROFILE_MARKER), false, false, true)?;
    let mut content = Vec::new();
    (&mut marker).take(128).read_to_end(&mut content)?;
    if content != PROFILE_MARKER_CONTENT {
        return Err(invalid("Invalid backup profile marker"));
    }
    let mut file = open_checked(&root.join(MANIFEST), false, false, true)?;
    if file.metadata()?.len() > 32 * 1024 {
        return Err(invalid("Backup manifest is too large"));
    }
    let manifest: ProfileManifest = serde_json::from_reader((&mut file).take(32 * 1024 + 1))
        .map_err(|_| invalid("Invalid backup manifest"))?;
    let db_path = root.join(PROFILE_DATABASE);
    let mut db = open_checked(&db_path, false, false, true)?;
    if !matches!(manifest.version, 1 | MANIFEST_VERSION)
        || manifest.schema_version != NEWEST_DB_VERSION
        || !valid_profile_id(&manifest.profile_id)
        || manifest.files
            != vec![
                file_manifest_handle(&root.join(PROFILE_MARKER), PROFILE_MARKER, &mut marker)?,
                file_manifest_handle(&db_path, PROFILE_DATABASE, &mut db)?,
            ]
    {
        return Err(invalid("Backup manifest does not match files"));
    }
    let (version, id) = verify_sqlite_handle(&db_path, &mut db)?;
    if version != manifest.schema_version || id != manifest.profile_id {
        return Err(invalid("Backup SQLite identity does not match manifest"));
    }
    if file_manifest_handle(&db_path, PROFILE_DATABASE, &mut db)? != manifest.files[1] {
        return Err(invalid("Backup database changed during validation"));
    }
    verify_handle(&root.join(COMPLETE), &complete, false)?;
    verify_handle(&root.join(PROFILE_MARKER), &marker, false)?;
    verify_handle(&root.join(MANIFEST), &file, false)?;
    root_guard.verify()?;
    check_entries(root, &allowed)?;
    Ok(manifest)
}

// Изменяем только копию в закрытом staging-каталоге. Исходный manifest и
// snapshot сохраняют прежнюю identity; содержимое ledger остаётся на месте.
fn fork_profile_identity(path: &Path, original: &str) -> io::Result<String> {
    let file = open_checked(path, false, true, false)?;
    verify_private(&file, false)?;
    let mut connection = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)
        .map_err(|_| invalid("Cannot open restored profile for identity change"))?;
    verify_handle(path, &file, false)?;
    connection
        .execute_batch("PRAGMA trusted_schema=OFF; PRAGMA synchronous=FULL")
        .map_err(|_| invalid("Cannot configure restored profile transaction"))?;
    let transaction = connection
        .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
        .map_err(|_| invalid("Cannot start restored profile transaction"))?;
    if sqlite_identity(&transaction)?.1 != original {
        return Err(invalid("Restored profile identity changed before fork"));
    }
    let triggers: bool = transaction.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name='key_value')",
        [], |row| row.get(0),
    ).map_err(|_| invalid("Cannot verify identity table"))?;
    if triggers {
        return Err(invalid("Unexpected identity table trigger"));
    }
    let new_id: String = transaction
        .query_row("SELECT lower(hex(randomblob(16)))", [], |row| row.get(0))
        .map_err(|_| invalid("Cannot generate restored profile identity"))?;
    if !valid_profile_id(&new_id) || new_id == original {
        return Err(invalid("Invalid fresh profile identity"));
    }
    let changed = transaction
        .execute(
            "UPDATE key_value SET value=?1 WHERE key=?2 AND value=?3",
            rusqlite::params![&new_id, PROFILE_ID_KEY, original],
        )
        .map_err(|_| invalid("Cannot commit restored profile identity"))?;
    if changed != 1 || sqlite_identity(&transaction)?.1 != new_id {
        return Err(invalid("Restored profile identity update mismatch"));
    }
    transaction
        .commit()
        .map_err(|_| invalid("Cannot commit restored profile identity"))?;
    drop(connection);
    file.sync_all()?;
    verify_handle(path, &file, false)?;
    Ok(new_id)
}

fn publish_directory(
    root: &Path,
    directory: &DirectoryGuard,
    parent: &DirectoryGuard,
    marker: Option<&File>,
) -> io::Result<()> {
    let incomplete = root.join(INCOMPLETE);
    let result = (|| {
        directory.verify()?;
        parent.verify()?;
        verify_private(
            &directory
                .0
                .last()
                .ok_or_else(|| invalid("Missing directory handle"))?
                .1,
            true,
        )?;
        regular_file(&incomplete)?;
        directory.sync()?;
        parent.sync()?;
        fs::remove_file(&incomplete)?;
        directory.sync()?;
        directory.verify()?;
        parent.verify()?;
        Ok(())
    })();
    if result.is_err() {
        // Если финальная синхронизация не удалась, возвращаем fence.
        // Для restore дополнительно инвалидируем удерживаемый marker.
        if let Some(marker) = marker {
            let _ = marker.set_len(0).and_then(|_| marker.sync_all());
        }
        if directory.verify().is_ok() && parent.verify().is_ok() {
            let _ = write_new(&incomplete, b"");
            let _ = directory.sync();
        }
    }
    result
}

/// Backup a stopped managed native profile to a new directory. The source
/// marker lock stays held through the SQLite backup, including committed WAL.
pub fn backup_native_profile(source: &Path, destination: &Path) -> io::Result<()> {
    let source_directory = real_directory(source)?;
    let source_lock = lock_profile(source)?;
    let parent = require_separate_destination(source, destination)?;
    let source_db = source.join(PROFILE_DATABASE);
    let source_file = open_checked(&source_db, false, false, false)?;
    source_directory.verify()?;
    check_entries(source, NATIVE_PROFILE_FILES)?;
    // Reserve the SQLite writer lock separately from the read-only backup
    // connection. An uncooperative active writer must not race this snapshot.
    let writer_guard = Connection::open_with_flags(&source_db, OpenFlags::SQLITE_OPEN_READ_WRITE)
        .map_err(|_| invalid("Cannot acquire SQLite writer reservation"))?;
    verify_handle(&source_db, &source_file, false)?;
    writer_guard
        .busy_timeout(std::time::Duration::ZERO)
        .map_err(|_| invalid("Cannot configure SQLite writer reservation"))?;
    writer_guard
        .execute_batch("BEGIN IMMEDIATE")
        .map_err(|_| invalid("SQLite profile writer is active or lock unavailable"))?;
    let connection = Connection::open_with_flags(&source_db, OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(|_| invalid("Cannot open native profile"))?;
    verify_handle(&source_db, &source_file, false)?;
    let (schema_version, profile_id) = sqlite_identity(&connection)?;
    let directory = create_private_directory(destination)?;
    write_new(&destination.join(INCOMPLETE), b"")?;
    let db = destination.join(PROFILE_DATABASE);
    // SQLite открывает заранее созданный private-файл. Backup API включает WAL,
    // при этом default permissions вспомогательного файла не используются.
    let snapshot_file = new_file(&db)?;
    {
        let mut snapshot = Connection::open_with_flags(&db, OpenFlags::SQLITE_OPEN_READ_WRITE)
            .map_err(|_| invalid("Cannot open SQLite backup destination"))?;
        verify_handle(&db, &snapshot_file, false)?;
        {
            use rusqlite::backup::{Backup, StepResult};
            let copy = Backup::new(&connection, &mut snapshot)
                .map_err(|_| invalid("SQLite backup failed"))?;
            // Профиль остановлен и зарезервирован. При конфликте блокировок
            // нельзя бесконечно удерживать marker и незавершённый snapshot.
            loop {
                match copy
                    .step(128)
                    .map_err(|_| invalid("SQLite backup failed"))?
                {
                    StepResult::Done => break,
                    StepResult::More => continue,
                    _ => return Err(invalid("SQLite backup could not acquire a lock")),
                }
            }
        }
        let mode: String = snapshot
            .query_row("PRAGMA journal_mode=DELETE", [], |row| row.get(0))
            .map_err(|_| invalid("Cannot finalize standalone SQLite backup"))?;
        if mode != "delete" {
            return Err(invalid("Cannot finalize standalone SQLite backup"));
        }
    }
    verify_handle(&source_db, &source_file, false)?;
    verify_handle(&source.join(PROFILE_MARKER), &source_lock, false)?;
    source_directory.verify()?;
    drop(connection);
    writer_guard
        .execute_batch("ROLLBACK")
        .map_err(|_| invalid("Cannot release SQLite writer reservation"))?;
    drop(writer_guard);
    source_directory.verify()?;
    check_entries(source, NATIVE_PROFILE_FILES)?;
    snapshot_file.sync_all()?;
    verify_handle(&db, &snapshot_file, false)?;
    verify_private(&snapshot_file, false)?;
    drop(snapshot_file);
    let (snapshot_version, snapshot_id) = verify_sqlite(&db)?;
    if snapshot_version != schema_version || snapshot_id != profile_id {
        return Err(invalid("SQLite snapshot identity changed"));
    }
    write_new(&destination.join(PROFILE_MARKER), PROFILE_MARKER_CONTENT)?;
    let manifest = ProfileManifest {
        version: MANIFEST_VERSION,
        schema_version,
        profile_id,
        files: vec![
            file_manifest(destination, PROFILE_MARKER)?,
            file_manifest(destination, PROFILE_DATABASE)?,
        ],
    };
    let encoded = serde_json::to_vec_pretty(&manifest)
        .map_err(|_| invalid("Cannot encode backup manifest"))?;
    write_new(&destination.join(MANIFEST), &encoded)?;
    check_entries(
        destination,
        &[PROFILE_MARKER, PROFILE_DATABASE, MANIFEST, INCOMPLETE],
    )?;
    write_new(&destination.join(COMPLETE), b"")?;
    if read_manifest_with_state(destination, true)? != manifest {
        return Err(invalid("Backup manifest changed before publication"));
    }
    publish_directory(destination, &directory, &parent, None)
}

/// Восстановление только в новый профиль (fork). Старый profile ID остаётся
/// в backup manifest; новый profile ID отделяет восстановленную историю от
/// отложенных запросов исходного профиля. Частичный target закрыт INCOMPLETE.
pub fn restore_native_profile(backup: &Path, target: &Path) -> io::Result<()> {
    let source_directory = real_directory(backup)?;
    let parent = require_separate_destination(backup, target)?;
    let manifest = read_manifest(backup)?;
    let directory = create_private_directory(target)?;
    let mut marker = new_file(&target.join(PROFILE_MARKER))?;
    marker
        .try_lock()
        .map_err(|_| invalid("Target profile writer is active or lock unavailable"))?;
    write_new(&target.join(INCOMPLETE), b"")?;
    let source_db = backup.join(PROFILE_DATABASE);
    let target_db = target.join(PROFILE_DATABASE);
    let mut source = open_checked(&source_db, false, false, true)?;
    let mut destination = new_file(&target_db)?;
    io::copy(&mut source, &mut destination)?;
    destination.sync_all()?;
    verify_handle(&source_db, &source, false)?;
    verify_handle(&target_db, &destination, false)?;
    verify_private(&destination, false)?;
    source_directory.verify()?;
    directory.verify()?;
    drop(destination);
    if file_manifest(target, PROFILE_DATABASE)? != manifest.files[1]
        || read_manifest(backup)? != manifest
    {
        return Err(invalid("Backup changed during restore"));
    }
    let (version, id) = verify_sqlite(&target_db)?;
    if version != manifest.schema_version || id != manifest.profile_id {
        return Err(invalid("Restored SQLite identity mismatch"));
    }
    let new_id = fork_profile_identity(&target_db, &manifest.profile_id)?;
    if verify_sqlite(&target_db)? != (manifest.schema_version, new_id) {
        return Err(invalid("Restored profile fork identity mismatch"));
    }
    check_entries(target, &[PROFILE_MARKER, PROFILE_DATABASE, INCOMPLETE])?;
    directory.verify()?;
    verify_handle(&target.join(PROFILE_MARKER), &marker, false)?;
    marker.write_all(PROFILE_MARKER_CONTENT)?;
    marker.sync_all()?;
    // Read through the locked handle; Windows may reject a second handle's
    // reads while the marker is exclusively locked.
    marker.seek(SeekFrom::Start(0))?;
    let mut content = Vec::new();
    (&mut marker).take(128).read_to_end(&mut content)?;
    if content != PROFILE_MARKER_CONTENT {
        return Err(invalid("Restored profile marker mismatch"));
    }
    verify_handle(&target.join(PROFILE_MARKER), &marker, false)?;
    publish_directory(target, &directory, &parent, Some(&marker))
}

#[cfg(test)]
mod tests {
    use super::*;

    const LEDGERS: [(&str, &str); 4] = [
        ("aw_v1_receipts", "CREATE TABLE aw_v1_receipts (bucketrow INTEGER NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(bucketrow, request_id)) WITHOUT ROWID"),
        ("aw_v1_setting_receipts", "CREATE TABLE aw_v1_setting_receipts (key TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(key, request_id)) WITHOUT ROWID"),
        ("aw_v1_bucket_receipts", "CREATE TABLE aw_v1_bucket_receipts (bucket TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(bucket, request_id)) WITHOUT ROWID"),
        ("aw_v1_import_receipts", "CREATE TABLE aw_v1_import_receipts (request_id TEXT PRIMARY KEY NOT NULL, fingerprint TEXT NOT NULL, receipt TEXT NOT NULL) WITHOUT ROWID"),
    ];

    #[test]
    fn receipt_ledgers_require_all_four_tables_and_primary_keys() {
        let connection = Connection::open_in_memory().unwrap();
        for (_, ddl) in LEDGERS {
            connection.execute_batch(ddl).unwrap();
        }
        assert!(verify_receipt_ledgers(&connection).is_ok());
        for (table, ddl) in LEDGERS {
            connection
                .execute_batch(&format!("DROP TABLE {table}"))
                .unwrap();
            assert!(verify_receipt_ledgers(&connection).is_err(), "{table}");
            connection.execute_batch(ddl).unwrap();
        }
        connection.execute_batch("DROP TABLE aw_v1_import_receipts; CREATE TABLE aw_v1_import_receipts (request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, receipt TEXT NOT NULL)").unwrap();
        assert!(verify_receipt_ledgers(&connection).is_err());
    }

    #[test]
    fn identity_rejects_missing_data_tables_and_incomplete_schema() {
        let connection = Connection::open_in_memory().unwrap();
        connection
            .pragma_update(None, "user_version", NEWEST_DB_VERSION)
            .unwrap();
        for (_, ddl) in LEDGERS {
            connection.execute_batch(ddl).unwrap();
        }
        connection.execute_batch(
            "CREATE TABLE key_value(key TEXT PRIMARY KEY, value TEXT, last_modified NUMBER);
             CREATE TABLE buckets(id INTEGER, name TEXT, type TEXT, client TEXT, hostname TEXT, created TEXT, data TEXT);"
        ).unwrap();
        connection
            .execute(
                "INSERT INTO key_value VALUES (?1, ?2, 0)",
                [PROFILE_ID_KEY, "0123456789abcdef0123456789abcdef"],
            )
            .unwrap();
        assert!(sqlite_identity(&connection).is_err());
        connection.execute_batch("CREATE TABLE events(id INTEGER, bucketrow INTEGER, starttime INTEGER, endtime INTEGER)").unwrap();
        assert!(sqlite_identity(&connection).is_err());
        connection
            .execute_batch("ALTER TABLE events ADD COLUMN data TEXT")
            .unwrap();
        assert!(sqlite_identity(&connection).is_ok());
    }

    #[test]
    fn rejects_hard_linked_profile_files() {
        let temporary = tempfile::tempdir().unwrap();
        let root = temporary.path().canonicalize().unwrap();
        let source = root.join("source");
        let alias = root.join("alias");
        fs::write(&source, b"synthetic").unwrap();
        fs::hard_link(&source, &alias).unwrap();
        assert!(regular_file(&source).is_err());
        assert!(open_checked(&alias, false, false, true).is_err());
    }

    #[cfg(unix)]
    #[test]
    fn rejects_symlinks_and_detects_replaced_open_files() {
        let temporary = tempfile::tempdir().unwrap();
        let root = temporary.path().canonicalize().unwrap();
        let source = root.join("source");
        let alias = root.join("alias");
        fs::write(&source, b"synthetic").unwrap();
        std::os::unix::fs::symlink(&source, &alias).unwrap();
        assert!(open_checked(&alias, false, false, true).is_err());
        let handle = open_checked(&source, false, false, true).unwrap();
        fs::rename(&source, root.join("original")).unwrap();
        fs::write(&source, b"replacement").unwrap();
        assert!(verify_handle(&source, &handle, false).is_err());
    }

    #[test]
    fn creates_and_verifies_private_destination() {
        let temporary = tempfile::tempdir().unwrap();
        let path = temporary.path().canonicalize().unwrap().join("private");
        let directory = create_private_directory(&path).unwrap();
        let file = new_file(&path.join("synthetic")).unwrap();
        assert!(directory.verify().is_ok());
        assert!(verify_private(&file, false).is_ok());
        assert!(create_private_directory(&path).is_err());
    }

    #[cfg(windows)]
    #[test]
    fn dacl_verification_rejects_broad_or_unprotected_grants() {
        use super::windows_fs::is_private_dacl;
        assert!(is_private_dacl("D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)", true));
        assert!(is_private_dacl("D:AI(A;ID;FA;;;SY)(A;ID;FA;;;OW)", false));
        assert!(!is_private_dacl("D:(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)", true));
        assert!(!is_private_dacl(
            "D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)(A;OICI;FA;;;WD)",
            true
        ));
        assert!(!is_private_dacl("D:NO_ACCESS_CONTROL", false));
    }
}
