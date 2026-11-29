use std::env;
use std::error::Error;
use std::io;
use std::net::{Ipv4Addr, SocketAddrV4};

use aw_engine::{open_read_only_datastore, router, seed_synthetic_datastore, AppState};
use tokio::net::TcpListener;

#[tokio::main]
async fn main() -> Result<(), Box<dyn Error>> {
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

    let state = match env::var_os("AW_ENGINE_DB_PATH") {
        Some(path) => {
            let path = path.to_string_lossy().into_owned();
            let datastore =
                tokio::task::spawn_blocking(move || open_read_only_datastore(path)).await??;
            AppState::read_only(datastore)
        }
        None => {
            let datastore = tokio::task::spawn_blocking(seed_synthetic_datastore).await??;
            AppState::new(datastore)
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
