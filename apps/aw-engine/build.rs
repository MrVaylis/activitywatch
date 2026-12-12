use sha2::{Digest, Sha256};
use std::collections::hash_map::DefaultHasher;
use std::collections::BTreeMap;
use std::env;
use std::fmt::Write as _;
use std::fs;
use std::hash::{Hash, Hasher};
use std::path::{Path, PathBuf};

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    for variable in [
        "AW_VERSION",
        "AW_RESEARCH_EDITION",
        "AW_BUILD_SOURCE_REVISION",
        "AW_BUILD_SOURCE_HASH",
        "AW_WEBUI_BUILD_ID",
        "AW_WEBUI_MANIFEST_SHA256",
    ] {
        println!("cargo:rerun-if-env-changed={variable}");
    }
    if env::var_os("CARGO_FEATURE_EMBEDDED_WEBUI").is_none() {
        return;
    }
    assert_eq!(
        env::var("AW_VERSION")
            .unwrap_or_default()
            .ends_with("-research"),
        env::var("AW_RESEARCH_EDITION").as_deref() == Ok("true"),
        "Research Edition and embedded WebUI must share a release identity"
    );

    let webui = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../webui");
    let output = webui.join("build");
    let ui_paths = webui.join("src/lib/navigation/ui-paths.json");
    println!("cargo:rerun-if-changed={}", output.display());
    println!("cargo:rerun-if-changed={}", ui_paths.display());

    let paths: Vec<String> =
        serde_json::from_slice(&fs::read(ui_paths).expect("read WebUI route inventory"))
            .expect("parse WebUI route inventory");
    let mut source = format!("static UI_PATHS: &[&str] = &{paths:?};\n");
    let version_manifest = output.join("_app/version.json");
    let (manifest, manifest_bytes) = read_version_manifest(&version_manifest);
    if let Some(expected) = release_webui_identity() {
        assert_eq!(
            manifest, expected,
            "Embedded WebUI belongs to a different release or source snapshot"
        );
        let expected_digest = env::var("AW_WEBUI_MANIFEST_SHA256")
            .expect("Release WebUI requires version manifest SHA-256");
        assert!(
            valid_lower_hex(&expected_digest, 64),
            "Invalid WebUI manifest SHA-256"
        );
        assert_eq!(
            format!("{:x}", Sha256::digest(&manifest_bytes)),
            expected_digest,
            "WebUI version manifest bytes changed after the UI build"
        );
    }
    writeln!(source, "static UI_BUILD_ID: &str = {manifest:?};")
        .expect("write WebUI build identity");
    let mut files = BTreeMap::new();
    for (name, content_type) in [
        ("index.html", "text/html; charset=utf-8"),
        ("200.html", "text/html; charset=utf-8"),
        ("favicon.svg", "image/svg+xml"),
        ("_app/version.json", "application/json"),
    ] {
        files.insert(name.to_owned(), (output.join(name), content_type));
    }
    collect_immutable(&output, &output.join("_app/immutable"), &mut files);
    for extension in [".js", ".css"] {
        assert!(
            files.keys().any(|name| name.ends_with(extension)),
            "embedded-webui requires a complete static build: run bun run build:static in webui/"
        );
    }

    source.push_str("static ASSETS: &[(&str, Asset)] = &[\n");
    for (name, (path, content_type)) in files {
        if name == "_app/version.json" {
            let mut hasher = DefaultHasher::new();
            manifest_bytes.hash(&mut hasher);
            let etag = format!("W/\"{:016x}\"", hasher.finish());
            writeln!(source, "    ({name:?}, Asset {{ bytes: &{manifest_bytes:?}, content_type: {content_type:?}, etag: {etag:?} }}),")
                .expect("write validated version manifest bytes");
            continue;
        }
        let metadata = fs::symlink_metadata(&path).unwrap_or_else(|error| {
            panic!("embedded-webui requires bun run build:static in webui/: {name}: {error}")
        });
        assert!(
            metadata.is_file() && metadata.len() > 0,
            "Invalid WebUI asset: {name}"
        );
        let mut hasher = DefaultHasher::new();
        fs::read(&path).expect("read WebUI asset").hash(&mut hasher);
        let etag = format!("W/\"{:016x}\"", hasher.finish());
        writeln!(
            source,
            "    ({name:?}, Asset {{ bytes: include_bytes!({path:?}), content_type: {content_type:?}, etag: {etag:?} }}),"
        )
        .expect("write WebUI asset entry");
    }
    source.push_str("];\n");

    let generated = PathBuf::from(env::var_os("OUT_DIR").expect("Cargo OUT_DIR"));
    fs::write(generated.join("embedded_webui.rs"), source).expect("generate embedded asset table");
}

fn release_webui_identity() -> Option<String> {
    // AW_VERSION explicitly selects strict release identity for embedded WebUI.
    // A developer build without release metadata uses the normal SvelteKit ID.
    let version = env::var("AW_VERSION")
        .ok()
        .filter(|value| !value.is_empty());
    let declared = env::var("AW_WEBUI_BUILD_ID").ok();
    let Some(version) = version else {
        assert!(declared.is_none(), "AW_WEBUI_BUILD_ID requires AW_VERSION");
        assert!(
            env::var_os("AW_WEBUI_MANIFEST_SHA256").is_none(),
            "AW_WEBUI_MANIFEST_SHA256 requires AW_VERSION"
        );
        return None;
    };
    let version = version.strip_prefix('v').unwrap_or(&version);
    assert!(!version.is_empty(), "Empty release product version");
    let revision =
        env::var("AW_BUILD_SOURCE_REVISION").expect("Release WebUI requires source revision");
    let snapshot =
        env::var("AW_BUILD_SOURCE_HASH").expect("Release WebUI requires source snapshot SHA-256");
    assert!(
        valid_lower_hex(&revision, 40) && valid_lower_hex(&snapshot, 64),
        "Invalid release source identity"
    );
    let expected = format!("aw-native:{version}:{revision}:{snapshot}");
    assert_eq!(
        declared.as_deref(),
        Some(expected.as_str()),
        "Release WebUI identity must match product version and source snapshot"
    );
    Some(expected)
}

fn valid_lower_hex(value: &str, len: usize) -> bool {
    value.len() == len
        && value
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

fn read_version_manifest(path: &Path) -> (String, Vec<u8>) {
    let metadata = fs::symlink_metadata(path).expect("read WebUI version manifest metadata");
    assert!(
        metadata.is_file() && metadata.len() > 0 && metadata.len() <= 4096,
        "Invalid WebUI version manifest"
    );
    let bytes = fs::read(path).expect("read WebUI version manifest");
    assert!(
        !bytes.is_empty() && bytes.len() <= 4096,
        "Invalid WebUI version manifest length"
    );
    let manifest: serde_json::Value =
        serde_json::from_slice(&bytes).expect("parse WebUI version manifest");
    let identity = manifest
        .as_object()
        .filter(|object| object.len() == 1)
        .and_then(|object| object.get("version"))
        .and_then(serde_json::Value::as_str)
        .filter(|value| !value.is_empty())
        .expect("WebUI version manifest requires a version string")
        .to_owned();
    (identity, bytes)
}

fn collect_immutable(
    root: &Path,
    directory: &Path,
    files: &mut BTreeMap<String, (PathBuf, &'static str)>,
) {
    let entries =
        fs::read_dir(directory).expect("embedded-webui requires bun run build:static in webui/");
    for entry in entries {
        let entry = entry.expect("read WebUI build directory");
        let path = entry.path();
        let file_type = entry.file_type().expect("inspect WebUI build asset");
        if file_type.is_dir() {
            collect_immutable(root, &path, files);
        } else {
            assert!(file_type.is_file(), "Invalid WebUI build asset: {path:?}");
            let content_type = match path.extension().and_then(|value| value.to_str()) {
                Some("js") => "text/javascript; charset=utf-8",
                Some("css") => "text/css; charset=utf-8",
                _ => panic!("Unsupported immutable WebUI asset type: {path:?}"),
            };
            let name = path
                .strip_prefix(root)
                .expect("WebUI build asset under output root")
                .to_str()
                .expect("UTF-8 WebUI build asset path")
                .replace('\\', "/");
            files.insert(name, (path, content_type));
        }
    }
}
