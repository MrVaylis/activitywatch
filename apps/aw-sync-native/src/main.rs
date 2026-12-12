//! Только явно выбранные локальные операции. Legacy daemon не входит в бинарник.

#[path = "../../../aw-server-rust/aw-sync/src/native_copy.rs"]
mod native_copy;

use clap::{Parser, Subcommand};
use std::error::Error;

#[derive(Parser)]
#[command(about = "Explicit local ActivityWatch native sync; no daemon")]
struct Cli {
    #[command(subcommand)]
    command: Operation,
}

#[derive(Subcommand)]
enum Operation {
    ProductVersion,
    /// Explicit local file snapshot, delta and publication operations.
    NativeFile(native_copy::NativeFile),
    /// Compatibility append-only copy between explicitly selected local profiles.
    NativeCopy {
        #[arg(long)]
        enable_local_sync: bool,
        #[command(flatten)]
        args: native_copy::NativeCopy,
    },
}

fn product_version() -> &'static str {
    option_env!("AW_VERSION")
        .map(|value| value.strip_prefix('v').unwrap_or(value))
        .filter(|value| !value.is_empty())
        .unwrap_or(env!("CARGO_PKG_VERSION"))
}

fn run(cli: Cli) -> Result<(), Box<dyn Error>> {
    match cli.command {
        Operation::ProductVersion => {
            println!("{}", product_version());
            Ok(())
        }
        Operation::NativeFile(args) => native_copy::run_file(&args),
        Operation::NativeCopy {
            enable_local_sync: true,
            args,
        } => native_copy::run(&args),
        Operation::NativeCopy { .. } => Err("native copy requires --enable-local-sync".into()),
    }
}

fn main() -> Result<(), Box<dyn Error>> {
    run(Cli::parse())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_implicit_action_or_daemon() {
        assert!(Cli::try_parse_from(["aw-sync-native"]).is_err());
        assert!(Cli::try_parse_from(["aw-sync-native", "daemon"]).is_err());
    }

    #[test]
    fn copy_without_opt_in_fails_before_network() {
        let cli = Cli::try_parse_from([
            "aw-sync-native",
            "native-copy",
            "--source-port",
            "1",
            "--source-profile",
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "--destination-port",
            "2",
            "--destination-profile",
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "--bucket",
            "synthetic",
            "--start",
            "2026-01-01T00:00:00Z",
            "--end",
            "2026-01-01T01:00:00Z",
        ])
        .unwrap();
        assert_eq!(
            run(cli).unwrap_err().to_string(),
            "native copy requires --enable-local-sync"
        );
    }
}
