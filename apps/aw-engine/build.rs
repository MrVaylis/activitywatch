use std::collections::hash_map::DefaultHasher;
use std::collections::BTreeMap;
use std::env;
use std::fmt::Write as _;
use std::fs;
use std::hash::{Hash, Hasher};
use std::path::{Path, PathBuf};

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    if env::var_os("CARGO_FEATURE_EMBEDDED_WEBUI").is_none() {
        return;
    }

    let webui = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../webui");
    let output = webui.join("build");
    let ui_paths = webui.join("src/lib/navigation/ui-paths.json");
    println!("cargo:rerun-if-changed={}", output.display());
    println!("cargo:rerun-if-changed={}", ui_paths.display());

    let paths: Vec<String> =
        serde_json::from_slice(&fs::read(ui_paths).expect("read WebUI route inventory"))
            .expect("parse WebUI route inventory");
    let mut source = format!("static UI_PATHS: &[&str] = &{paths:?};\n");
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
