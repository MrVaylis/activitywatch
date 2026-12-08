mod config;

use std::env;
use std::error::Error;
use std::io;
use std::net::{Ipv4Addr, SocketAddrV4};
use std::path::PathBuf;

use aw_config::Environment;
use aw_engine::{
    open_durable_profile, open_read_only_datastore, router, seed_synthetic_datastore, AppState,
};
use tokio::net::TcpListener;

#[tokio::main]
async fn main() -> Result<(), Box<dyn Error>> {
    if env::var_os("AW_DB_PASSWORD").is_some() {
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "AW_DB_PASSWORD requires SQLCipher support, which this aw-engine slice does not provide",
        ).into());
    }
    let port = env::var("AW_ENGINE_PORT")
        .unwrap_or_else(|_| "5600".to_owned())
        .parse::<u16>()?;
    if port == 0 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "AW_ENGINE_PORT must be between 1 and 65535",
        )
        .into());
    }
    let address = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
    let listener = TcpListener::bind(address).await?;

    let state = if let Some(directory) = env::var_os("AW_ENGINE_WRITE_DIR") {
        if env::var_os("AW_ENGINE_DB_PATH").is_some() || config::has_path_configuration() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "AW_ENGINE_WRITE_DIR cannot be combined with database or profile overrides",
            )
            .into());
        }
        tokio::task::spawn_blocking(move || open_durable_profile(PathBuf::from(directory)))
            .await??
    } else {
        match env::var_os("AW_ENGINE_DB_PATH") {
            Some(path) => {
                let defaults = config::desktop_defaults()?;
                let environment = Environment::capture()?;
                let testing_layout = config::testing_layout_from_environment()?;
                let path = config::resolve_database_path(
                    &defaults,
                    &environment,
                    PathBuf::from(path),
                    testing_layout,
                )?;
                let path = path
                    .to_str()
                    .ok_or_else(|| {
                        io::Error::new(
                            io::ErrorKind::InvalidInput,
                            "AW_ENGINE_DB_PATH must be a valid Unicode path",
                        )
                    })?
                    .to_owned();
                let datastore =
                    tokio::task::spawn_blocking(move || open_read_only_datastore(path)).await??;
                AppState::read_only(datastore)
            }
            None => {
                if config::has_path_configuration() {
                    return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "AW_ENGINE_DB_PATH is required when ActivityWatch path or profile overrides are set",
                )
                .into());
                }
                let datastore = tokio::task::spawn_blocking(seed_synthetic_datastore).await??;
                AppState::new(datastore)
            }
        }
    };
    let app = router(state.clone(), port);

    eprintln!("aw-engine listening on http://{address}");
    axum::serve(listener, app)
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await?;

    state.close().await?;
    Ok(())
}
