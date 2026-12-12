mod binding;
mod script;
mod values;

use std::{
    collections::HashMap,
    fs::{self, File},
    io::{self, Read},
    path::{Path, PathBuf},
    time::{Duration, Instant},
};

use mlua::Lua;
use smithay::input::keyboard::ModifiersState;

pub use binding::{Action, Control};
use binding::{Binding, Chord};

const DEFAULT: &[u8] = include_bytes!("../config/default.lua");
const INTERVAL: Duration = Duration::from_millis(200);
const MAX_BYTES: u64 = 1024 * 1024;

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub enum Activation {
    #[default]
    Click,
    Pointer,
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct Border {
    pub color: [u8; 3],
    pub width: i32,
}

pub struct Config {
    pub engine: String,
    pub layouts: String,
    pub activation: Activation,
    pub border: Border,
    pub expand_duration: Duration,
    pub autostart: Vec<Vec<String>>,
    bindings: HashMap<Chord, Binding>,
    lua: Lua,
    path: PathBuf,
    seen: Result<Option<Vec<u8>>, String>,
    next_check: Instant,
}

impl Config {
    pub fn load(path: Option<PathBuf>) -> Result<Self, String> {
        let explicit = path.is_some();
        let path = match path {
            Some(path) => std::path::absolute(path).map_err(|e| e.to_string())?,
            None => std::env::home_dir()
                .ok_or("cannot find home directory")?
                .join(".config/kibernon/config.lua"),
        };
        let source = read(&path)?;
        if source.is_none() {
            if explicit {
                return Err(format!("{}:1: file not found", path.display()));
            }
            eprintln!(
                "{} not found, using the embedded default config",
                path.display()
            );
        }
        Self::compile(path, source)
    }

    fn compile(path: PathBuf, source: Option<Vec<u8>>) -> Result<Self, String> {
        let (lua, draft) = script::load(source.as_deref().unwrap_or(DEFAULT))
            .map_err(|error| diagnostic(&path, error))?;
        let engine = draft.engine.ok_or_else(|| {
            format!(
                "{}:1: missing engine declaration, add kibernon.engine(\"floating\")",
                path.display()
            )
        })?;
        Ok(Self {
            engine,
            layouts: draft.layouts.unwrap_or_else(|| "us".into()),
            activation: draft.activation.unwrap_or_default(),
            border: draft.border.unwrap_or_default(),
            expand_duration: draft.expand_duration.unwrap_or(Duration::from_millis(320)),
            autostart: draft.autostart.unwrap_or_default(),
            bindings: draft.bindings,
            lua,
            path,
            seen: Ok(source),
            next_check: Instant::now() + INTERVAL,
        })
    }

    /// Reopen by name so an editor's atomic rename is visible. Remember failed edits
    /// as well, to avoid rerunning a faulty script or repeating the same diagnostic.
    pub fn poll(&mut self) -> Option<Self> {
        if Instant::now() < self.next_check {
            return None;
        }
        self.next_check = Instant::now() + INTERVAL;
        let current = read(&self.path);
        if current == self.seen {
            return None;
        }
        self.seen = current.clone();
        let next = match current {
            Ok(Some(source)) => Self::compile(self.path.clone(), Some(source)),
            Ok(None) => Err(format!("{}:1: file not found", self.path.display())),
            Err(error) => Err(error),
        };
        match next {
            Ok(config) => {
                eprintln!("Reloaded {}", self.path.display());
                Some(config)
            }
            Err(error) => {
                eprintln!("{error}. Keeping the previous config.");
                None
            }
        }
    }

    /// None forwards the event. A callback can consume it even without issuing actions.
    pub fn actions(&self, mods: &ModifiersState, control: Control) -> Option<Vec<Action>> {
        match self.bindings.get(&Chord::new(mods, control))? {
            Binding::Builtin(action) => Some(vec![action.clone()]),
            Binding::Callback(f) => Some(script::invoke(&self.lua, f, control).unwrap_or_else(
                |error| {
                    eprintln!("{}", diagnostic(&self.path, error));
                    Vec::new()
                },
            )),
        }
    }
}

fn read(path: &Path) -> Result<Option<Vec<u8>>, String> {
    let read_file = || -> io::Result<Vec<u8>> {
        if !fs::metadata(path)?.is_file() {
            return Err(io::Error::other("expected a regular file"));
        }
        let mut bytes = Vec::new();
        File::open(path)?
            .take(MAX_BYTES + 1)
            .read_to_end(&mut bytes)?;
        if bytes.len() > MAX_BYTES as usize {
            return Err(io::Error::other("config exceeds 1 MiB"));
        }
        Ok(bytes)
    };
    match read_file() {
        Ok(source) => Ok(Some(source)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!("{}:1: {e}", path.display())),
    }
}

// Lua truncates long source names. Keep the chunk name short and supply the full
// path here. For a Rust callback error the call site is in the traceback.
fn diagnostic(path: &Path, error: mlua::Error) -> String {
    let message = error.to_string();
    let line = message
        .split_once("config.lua:")
        .and_then(|(_, rest)| rest.split_once(':'))
        .and_then(|(line, _)| line.parse::<usize>().ok())
        .unwrap_or(1);
    let summary = message
        .lines()
        .next()
        .unwrap_or("invalid config")
        .replace(&format!("config.lua:{line}: "), "");
    format!("{}:{line}: {summary}", path.display())
}

#[cfg(test)]
mod tests;
