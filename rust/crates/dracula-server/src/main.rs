//! Standalone terminal/daemon entry point for `dracula-server`.

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();

    if std::env::args().any(|a| a == "--doctor") {
        let report = dracula_server::run_doctor(None);
        println!("{}", serde_json::to_string_pretty(&report).unwrap());
        return;
    }

    let port: u16 = std::env::var("DRACULA_PORT")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(dracula_server::DEFAULT_PORT);

    if let Err(err) = dracula_server::run_blocking(port) {
        eprintln!("dracula-server error: {err}");
        std::process::exit(1);
    }
}
