use std::{
    cell::Cell,
    collections::HashMap,
    time::{Duration, Instant},
};

use mlua::{
    Error, Function, HookTriggers, Lua, MultiValue, Result, StdLib, Table, Value, VmState,
    chunk::ChunkMode,
};

use super::{
    Action, Activation, Border, Control,
    binding::{Binding, Chord},
    values,
};
use crate::engine;

#[derive(Default)]
pub(super) struct Draft {
    pub engine: Option<String>,
    pub layouts: Option<String>,
    pub activation: Option<Activation>,
    pub border: Option<Border>,
    pub expand_duration: Option<Duration>,
    pub autostart: Option<Vec<Vec<String>>>,
    pub bindings: HashMap<Chord, Binding>,
}

impl Draft {
    fn declare(&mut self, name: &str, args: &[Value]) -> Result<()> {
        match (name, args) {
            ("engine", [value]) if self.engine.is_none() => {
                let name = values::text(value, "engine")?;
                if !engine::available(&name) {
                    return Err(Error::runtime(format!("unknown engine '{name}'")));
                }
                self.engine = Some(name);
            }
            ("layouts", [value]) if self.layouts.is_none() => {
                self.layouts = Some(values::layouts(value)?);
            }
            ("activation", [value]) if self.activation.is_none() => {
                self.activation = Some(match values::text(value, name)?.as_str() {
                    "click" => Activation::Click,
                    "pointer" => Activation::Pointer,
                    _ => return Err(Error::runtime("activation must be 'click' or 'pointer'")),
                });
            }
            ("border", [color, width]) if self.border.is_none() => {
                self.border = Some(Border {
                    color: values::color(color)?,
                    width: values::integer(width, "border width", 256)? as i32,
                });
            }
            ("border", [_, _]) => return Err(Error::runtime("duplicate 'border' declaration")),
            ("border", _) => return Err(Error::runtime("'border' expects a color and width")),
            ("expand_duration", [value]) if self.expand_duration.is_none() => {
                let ms = values::integer(value, name, 60_000)?;
                self.expand_duration = Some(Duration::from_millis(u64::from(ms)));
            }
            ("autostart", [value]) if self.autostart.is_none() => {
                self.autostart = Some(
                    values::list(value, "autostart", 128)?
                        .iter()
                        .map(values::command)
                        .collect::<Result<_>>()?,
                );
            }
            ("bind", _) => {
                if self.bindings.len() >= 1024 {
                    return Err(Error::runtime("too many bindings"));
                }
                let (chord, binding) = Binding::parse(args)?;
                if self.bindings.insert(chord, binding).is_some() {
                    return Err(Error::runtime("control is already bound"));
                }
            }
            (_, [_]) => return Err(Error::runtime(format!("duplicate '{name}' declaration"))),
            _ => return Err(Error::runtime(format!("'{name}' expects one argument"))),
        }
        Ok(())
    }
}

struct Pending {
    control: Control,
    actions: Vec<Action>,
}

fn api(lua: &Lua) -> Result<Table> {
    let api = lua.create_table()?;
    for name in [
        "engine",
        "layouts",
        "activation",
        "border",
        "expand_duration",
        "autostart",
        "bind",
    ] {
        api.set(
            name,
            lua.create_function(move |lua, mut args: MultiValue| {
                let mut draft = lua.app_data_mut::<Draft>().ok_or_else(|| {
                    Error::runtime(format!("'{name}' is only available at load time"))
                })?;
                draft.declare(name, args.make_contiguous())
            })?,
        )?;
    }
    for name in Action::NAMES {
        api.set(
            name,
            lua.create_function(move |lua, mut args: MultiValue| {
                let mut pending = lua.app_data_mut::<Pending>().ok_or_else(|| {
                    Error::runtime(format!("'{name}' is only available inside a callback"))
                })?;
                if pending.actions.len() >= 64 {
                    return Err(Error::runtime("too many actions in a callback"));
                }
                let action = Action::parse(name, args.make_contiguous(), pending.control)?;
                pending.actions.push(action);
                Ok(())
            })?,
        )?;
    }
    Ok(api)
}

fn environment(lua: &Lua) -> Result<Table> {
    let env = lua.create_table()?;
    let globals = lua.globals();
    // A protected call could swallow a hook error. No coroutines, finalizers or loaders either.
    for name in [
        "_VERSION", "assert", "error", "ipairs", "next", "pairs", "select", "tonumber", "tostring",
        "type", "math", "string", "table", "utf8",
    ] {
        env.set(name, globals.get::<Value>(name)?)?;
    }

    // Long native loops do not run the instruction hook. Restrict the original string
    // table too, since string literals can reach it through their method syntax.
    let strings = env.get::<Table>("string")?;
    for name in ["dump", "find", "match", "gmatch", "gsub", "rep"] {
        strings.set(name, Value::Nil)?;
    }
    env.get::<Table>("table")?.set("move", Value::Nil)?;
    env.set("_G", &env)?;
    env.set("kibernon", api(lua)?)?;
    Ok(env)
}

fn set_budget(lua: &Lua) -> Result<()> {
    let start = Instant::now();
    let ticks = Cell::new(0);
    lua.set_hook(
        HookTriggers::new().every_nth_instruction(1000),
        move |_, debug| {
            ticks.set(ticks.get() + 1);
            if ticks.get() >= 250 || start.elapsed() > Duration::from_millis(100) {
                let line = debug.current_line().unwrap_or(1);
                return Err(Error::runtime(format!(
                    "config.lua:{line}: Lua execution limit exceeded"
                )));
            }
            Ok(VmState::Continue)
        },
    )
}

pub(super) fn load(source: &[u8]) -> Result<(Lua, Draft)> {
    let libraries = StdLib::MATH | StdLib::STRING | StdLib::TABLE | StdLib::UTF8;
    let lua = Lua::new_with(libraries, Default::default())?;
    lua.set_memory_limit(8 * 1024 * 1024)?;
    lua.set_app_data(Draft::default());
    let program = lua
        .load(source)
        .set_mode(ChunkMode::Text)
        .set_name("@config.lua")
        .set_environment(environment(&lua)?);
    set_budget(&lua)?;
    program.exec()?;
    let draft = lua.remove_app_data::<Draft>().unwrap();
    Ok((lua, draft))
}

pub(super) fn invoke(lua: &Lua, f: &Function, control: Control) -> Result<Vec<Action>> {
    set_budget(lua)?;
    lua.set_app_data(Pending {
        control,
        actions: Vec::new(),
    });
    let result = f.call::<()>(());
    // Publish no partial commands when a callback fails or exceeds its budget.
    let pending = lua.remove_app_data::<Pending>().unwrap();
    result.map(|()| pending.actions)
}
