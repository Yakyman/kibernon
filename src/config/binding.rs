use mlua::{Error, Function, Result, Value};
use smithay::input::keyboard::{Keysym, ModifiersState, xkb};

use super::values::{command, number, text};

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub enum Control {
    Key(Keysym),
    Button(u32),
    WheelUp,
    WheelDown,
    WheelLeft,
    WheelRight,
}

impl Control {
    fn parse(name: &str) -> Result<Self> {
        Ok(match name {
            "MouseLeft" => Self::Button(0x110),
            "MouseRight" => Self::Button(0x111),
            "MouseMiddle" => Self::Button(0x112),
            "MouseSide" => Self::Button(0x113),
            "MouseExtra" => Self::Button(0x114),
            "MouseForward" => Self::Button(0x115),
            "MouseBack" => Self::Button(0x116),
            "WheelUp" => Self::WheelUp,
            "WheelDown" => Self::WheelDown,
            "WheelLeft" => Self::WheelLeft,
            "WheelRight" => Self::WheelRight,
            _ => {
                let key = xkb::keysym_from_name(name, xkb::KEYSYM_CASE_INSENSITIVE);
                if key.raw() == 0 {
                    return Err(Error::runtime(format!("unknown control '{name}'")));
                }
                Self::Key(key)
            }
        })
    }
}

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub(super) struct Chord {
    pub control: Control,
    modifiers: ModifiersState,
}

impl Chord {
    pub fn new(mods: &ModifiersState, control: Control) -> Self {
        // Locks and XKB layout state never change the set of shortcuts.
        let modifiers = ModifiersState {
            ctrl: mods.ctrl,
            alt: mods.alt,
            logo: mods.logo,
            shift: mods.shift,
            iso_level3_shift: mods.iso_level3_shift,
            iso_level5_shift: mods.iso_level5_shift,
            ..Default::default()
        };
        Self { control, modifiers }
    }

    fn parse(name: &str) -> Result<Self> {
        let mut parts = name.split('+');
        let control = Control::parse(parts.next_back().unwrap_or_default())?;
        let mut modifiers = ModifiersState::default();
        for part in parts {
            let active = match part {
                "Super" => &mut modifiers.logo,
                "Alt" => &mut modifiers.alt,
                "Ctrl" => &mut modifiers.ctrl,
                "Shift" => &mut modifiers.shift,
                "AltGr" => &mut modifiers.iso_level3_shift,
                "Level5" => &mut modifiers.iso_level5_shift,
                _ => return Err(Error::runtime(format!("unknown modifier '{part}'"))),
            };
            if *active {
                return Err(Error::runtime(format!("repeated modifier '{part}'")));
            }
            *active = true;
        }
        Ok(Self { control, modifiers })
    }
}

pub(super) enum Binding {
    Builtin(Action),
    Callback(Function),
}

impl Binding {
    pub fn parse(values: &[Value]) -> Result<(Chord, Self)> {
        let [chord, action, args @ ..] = values else {
            return Err(Error::runtime("bind expects a control and an action"));
        };
        let chord = Chord::parse(&text(chord, "control")?)?;
        let binding = match action {
            Value::Function(f) if args.is_empty() => Self::Callback(f.clone()),
            Value::Function(_) => {
                return Err(Error::runtime("a callback takes no extra arguments"));
            }
            _ => Self::Builtin(Action::parse(
                &text(action, "action")?,
                args,
                chord.control,
            )?),
        };
        Ok((chord, binding))
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum Action {
    Spawn(Vec<String>),
    Zoom(f64),
    Move(f64, f64),
    Pan(f64),
    Drag,
    Resize,
    Expand,
    Restore,
    Close,
    Quit,
    Layout,
}

impl Action {
    pub const NAMES: [&str; 11] = [
        "spawn", "zoom", "move", "pan", "drag", "resize", "expand", "restore", "close", "quit",
        "layout",
    ];

    pub fn parse(name: &str, args: &[Value], control: Control) -> Result<Self> {
        let action = match (name, args) {
            ("spawn", [program]) => Self::Spawn(command(program)?),
            ("zoom", [factor]) => Self::Zoom(factor_value(factor, "zoom factor")?),
            ("move", [dx, dy]) => Self::Move(number(dx, "dx")?, number(dy, "dy")?),
            ("pan", [speed]) => Self::Pan(factor_value(speed, "pan speed")?),
            ("drag", []) => Self::Drag,
            ("resize", []) => Self::Resize,
            ("expand", []) => Self::Expand,
            ("restore", []) => Self::Restore,
            ("close", []) => Self::Close,
            ("quit", []) => Self::Quit,
            ("layout", []) => Self::Layout,
            _ if Self::NAMES.contains(&name) => {
                return Err(Error::runtime(format!(
                    "wrong number of arguments to '{name}'"
                )));
            }
            _ => return Err(Error::runtime(format!("unknown action '{name}'"))),
        };
        if matches!(action, Self::Drag | Self::Resize | Self::Pan(_))
            && !matches!(control, Control::Button(_) | Control::Key(_))
        {
            return Err(Error::runtime(format!(
                "'{name}' requires a held key or mouse button"
            )));
        }
        Ok(action)
    }
}

fn factor_value(value: &Value, field: &str) -> Result<f64> {
    let n = number(value, field)?;
    if !(1e-6..=1e6).contains(&n) {
        return Err(Error::runtime(format!(
            "{field} must be between 0.000001 and 1000000"
        )));
    }
    Ok(n)
}
