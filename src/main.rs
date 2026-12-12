#![forbid(unsafe_code)]

mod decoration;
mod input;
mod protocol;
mod render;
mod server;
mod shell;
mod sky;

use std::{env, path::PathBuf, process::ExitCode};

use kibernon::config::Config;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

fn run() -> Result<()> {
    let mut args = env::args_os().skip(1);
    let usage = "Usage: kibernon [--config <path>]";
    let path = match args.next().as_deref().and_then(|arg| arg.to_str()) {
        Some("--config") => Some(PathBuf::from(args.next().ok_or(usage)?)),
        Some("--help" | "-h") => {
            println!("{usage}");
            return Ok(());
        }
        Some(_) => return Err(usage.into()),
        None => None,
    };
    if args.next().is_some() {
        return Err(usage.into());
    }
    let config = Config::load(path)?;
    server::run(config)
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("kibernon: {error}");
            ExitCode::FAILURE
        }
    }
}
