mod config;

use std::env;
use std::error::Error;
use std::io::{self, IsTerminal, Read};
use std::net::{Ipv4Addr, SocketAddrV4};
use std::path::PathBuf;

use aw_config::Environment;
use aw_engine::{
    backup_native_profile, open_durable_profile, open_read_only_datastore, product_version,
    restore_native_profile, router_with_api_key, seed_synthetic_datastore, AppState,
};
use tokio::net::TcpListener;

fn managed_shutdown() -> io::Result<tokio::sync::oneshot::Receiver<()>> {
    if io::stdin().is_terminal() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "Managed engine requires a private stdin pipe",
        ));
    }
    let (sender, receiver) = tokio::sync::oneshot::channel();
    std::thread::Builder::new()
        .name("managed-stdin".into())
        .spawn(move || {
            // EOF, unexpected data or loss of the parent channel ends the child.
            let _ = io::stdin().lock().read(&mut [0_u8; 1]);
            let _ = sender.send(());
        })?;
    Ok(receiver)
}

fn managed_parent_gone(receiver: &mut Option<tokio::sync::oneshot::Receiver<()>>) -> bool {
    receiver.as_mut().is_some_and(|receiver| {
        !matches!(
            receiver.try_recv(),
            Err(tokio::sync::oneshot::error::TryRecvError::Empty)
        )
    })
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn Error>> {
    if env::var_os("AW_DB_PASSWORD").is_some() {
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "AW_DB_PASSWORD requires SQLCipher support, which this aw-engine slice does not provide",
        ).into());
    }
    let args: Vec<_> = env::args_os().skip(1).collect();
    if aw_engine::research_edition() {
        let allowed = match args.as_slice() {
            [command] => command == "product-version",
            [command, profile] => command == "native-paths" && profile == "research",
            [command, profile, _] => command == "serve-managed" && profile == "research",
            _ => false,
        };
        if !allowed {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "Research Edition requires the managed research profile",
            )
            .into());
        }
    }
    let mut managed_directory = None;
    let mut managed_receiver = None;
    if !args.is_empty() {
        match args.as_slice() {
            [command] if command == "product-version" => {
                println!("{}", product_version());
                return Ok(());
            }
            [command, profile] if command == "native-paths" => {
                let profile = profile.to_str().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "Profile must be Unicode"))?;
                println!("{}", config::native_paths(profile)?);
                return Ok(());
            }
            [command, profile, expected_directory] if command == "serve-managed" => {
                let profile = profile.to_str().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "Profile must be Unicode"))?;
                if env::var_os("AW_ENGINE_WRITE_DIR").is_some() || env::var_os("AW_ENGINE_DB_PATH").is_some() || env::var_os("AW_ENGINE_TESTING_LAYOUT").is_some() {
                    return Err(io::Error::new(io::ErrorKind::InvalidInput, "Managed engine cannot use legacy path overrides").into());
                }
                let paths = config::native_paths(profile)?;
                let resolved = paths["modules"]["aw-engine"]["data"].as_str().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "Engine path unavailable"))?;
                let expected_directory = PathBuf::from(expected_directory);
                if expected_directory != PathBuf::from(resolved) {
                    return Err(io::Error::new(io::ErrorKind::InvalidData, "Native profile paths changed before launch").into());
                }
                managed_receiver = Some(managed_shutdown()?);
                managed_directory = Some(expected_directory);
            }
            [command, source, destination] if command == "backup-profile" => {
                backup_native_profile(&PathBuf::from(source), &PathBuf::from(destination))?;
                println!("Native profile backup complete");
                return Ok(());
            }
            [command, source, destination] if command == "restore-profile" => {
                restore_native_profile(&PathBuf::from(source), &PathBuf::from(destination))?;
                println!("Native profile restore complete");
                return Ok(());
            }
            _ => return Err(io::Error::new(io::ErrorKind::InvalidInput, "Expected native-paths, serve-managed, product-version, backup-profile or restore-profile").into()),
        }
    }
    let port = env::var("AW_ENGINE_PORT")
        .unwrap_or_else(|_| {
            if aw_engine::research_edition() {
                "5667"
            } else {
                "5600"
            }
            .to_owned()
        })
        .parse::<u16>()?;
    if port == 0 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "AW_ENGINE_PORT must be between 1 and 65535",
        )
        .into());
    }
    let api_key = match env::var("AW_ENGINE_API_KEY") {
        Ok(key) if (16..=256).contains(&key.len()) && key.bytes().all(|b| b.is_ascii_graphic()) => {
            Some(key)
        }
        Err(env::VarError::NotPresent) => None,
        _ => {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "AW_ENGINE_API_KEY must contain 16-256 visible ASCII characters",
            )
            .into())
        }
    };
    let address = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port);
    if managed_parent_gone(&mut managed_receiver) {
        return Ok(());
    }
    let listener = TcpListener::bind(address).await?;
    if managed_parent_gone(&mut managed_receiver) {
        return Ok(());
    }

    let state = if let Some(directory) = managed_directory {
        tokio::task::spawn_blocking(move || open_durable_profile(directory)).await??
    } else if let Some(directory) = env::var_os("AW_ENGINE_WRITE_DIR") {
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
    if managed_parent_gone(&mut managed_receiver) {
        state.close().await?;
        return Ok(());
    }
    let app = router_with_api_key(state.clone(), port, api_key.as_deref());
    drop(api_key);

    eprintln!("aw-engine listening on http://{address}");
    let result = axum::serve(listener, app)
        .with_graceful_shutdown(async move {
            if let Some(receiver) = managed_receiver {
                tokio::select! {
                    _ = receiver => {},
                    _ = tokio::signal::ctrl_c() => {},
                }
            } else {
                let _ = tokio::signal::ctrl_c().await;
            }
        })
        .await;

    state.close().await?;
    result?;
    Ok(())
}
