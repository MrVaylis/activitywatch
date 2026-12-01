use std::process::Command;

#[test]
fn password_configuration_fails_before_binding_or_opening_data() {
    let output = Command::new(env!("CARGO_BIN_EXE_aw-engine"))
        .env("AW_DB_PASSWORD", "SYNTHETIC_SECRET_MUST_NOT_LEAK")
        .env("AW_ENGINE_PORT", "0")
        .env_remove("AW_ENGINE_DB_PATH")
        .output()
        .expect("run aw-engine with unsupported encryption configuration");
    assert!(!output.status.success());
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(stderr.contains("AW_DB_PASSWORD requires SQLCipher support"));
    assert!(!stderr.contains("SYNTHETIC_SECRET_MUST_NOT_LEAK"));
    assert!(output.stdout.is_empty());
}
