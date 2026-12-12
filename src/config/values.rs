use mlua::{Error, Result, Value};
use smithay::input::keyboard::xkb;

pub fn integer(value: &Value, field: &str, max: u32) -> Result<u32> {
    let n = number(value, field)?;
    if n.fract() != 0.0 || !(0.0..=f64::from(max)).contains(&n) {
        return Err(Error::runtime(format!(
            "{field} must be a whole number between 0 and {max}"
        )));
    }
    Ok(n as u32)
}

pub fn color(value: &Value) -> Result<[u8; 3]> {
    let color = text(value, "border color")?;
    let rgb = color
        .strip_prefix('#')
        .filter(|digits| digits.len() == 6 && digits.bytes().all(|b| b.is_ascii_hexdigit()))
        .and_then(|digits| u32::from_str_radix(digits, 16).ok())
        .ok_or_else(|| Error::runtime("border color must be #RRGGBB"))?;
    let [_, r, g, b] = rgb.to_be_bytes();
    Ok([r, g, b])
}

pub fn number(value: &Value, field: &str) -> Result<f64> {
    let n = match value {
        Value::Integer(n) => *n as f64,
        Value::Number(n) => *n,
        _ => return Err(Error::runtime(format!("{field} must be a number"))),
    };
    if !n.is_finite() || n.abs() > 1e12 {
        return Err(Error::runtime(format!(
            "{field} must be finite with magnitude at most 1e12"
        )));
    }
    Ok(n)
}

pub fn text(value: &Value, field: &str) -> Result<String> {
    let Some(bytes) = value.as_string() else {
        return Err(Error::runtime(format!("{field} must be a string")));
    };
    let s = bytes.to_str()?;
    if s.len() > 4096 || s.contains('\0') {
        return Err(Error::runtime(format!(
            "{field} is too long or contains NUL"
        )));
    }
    Ok(s.to_owned())
}

// Reject sparse or keyed tables instead of silently truncating the list at the first hole.
pub fn list(value: &Value, field: &str, limit: usize) -> Result<Vec<Value>> {
    let Some(table) = value.as_table() else {
        return Err(Error::runtime(format!("{field} must be a list")));
    };
    let n = table.raw_len();
    if n > limit {
        return Err(Error::runtime(format!(
            "{field} accepts at most {limit} items"
        )));
    }
    let mut items = vec![Value::Nil; n];
    for pair in table.pairs::<Value, Value>() {
        let (key, value) = pair?;
        match key.as_usize() {
            Some(i) if i > 0 && i <= n => items[i - 1] = value,
            _ => return Err(Error::runtime(format!("{field} must be a contiguous list"))),
        }
    }
    if items.iter().any(Value::is_nil) {
        return Err(Error::runtime(format!("{field} must be a contiguous list")));
    }
    Ok(items)
}

pub fn command(value: &Value) -> Result<Vec<String>> {
    let mut command = Vec::new();
    let mut bytes = 0;
    for arg in list(value, "command", 128)? {
        let arg = text(&arg, "command argument")?;
        bytes += arg.len();
        if bytes > 8192 {
            return Err(Error::runtime("command exceeds 8192 bytes"));
        }
        command.push(arg);
    }
    if command.first().is_none_or(String::is_empty) {
        return Err(Error::runtime("command needs a nonempty program name"));
    }
    Ok(command)
}

pub fn layouts(value: &Value) -> Result<String> {
    let mut names = Vec::new();
    for item in list(value, "layouts", 4)? {
        let name = text(&item, "layout")?;
        if name.is_empty()
            || !name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
        {
            return Err(Error::runtime(format!("invalid layout name '{name}'")));
        }
        names.push(name);
    }
    if names.is_empty() {
        return Err(Error::runtime("layouts must contain at least one layout"));
    }
    let layout = names.join(",");
    let map = xkb::Keymap::new_from_names(
        &xkb::Context::new(xkb::CONTEXT_NO_FLAGS),
        "",
        "",
        &layout,
        "",
        None,
        xkb::KEYMAP_COMPILE_NO_FLAGS,
    );
    if map.is_none_or(|map| map.num_layouts() as usize != names.len()) {
        return Err(Error::runtime(format!(
            "cannot load XKB layouts '{layout}'"
        )));
    }
    Ok(layout)
}
