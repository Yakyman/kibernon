# Configure Kibernon

Kibernon reads a Lua 5.5 program from `~/.config/kibernon/config.lua`. If the file
is absent at startup, Kibernon logs that it is using the embedded
[default config](../config/default.lua). Use `--config <path>` to select another
file. An explicitly selected file must exist.

To try Kibernon inside another Wayland session, run this from the project directory.

```sh
target/release/kibernon --config config/nested.lua
```

The [nested config](../config/nested.lua) changes the modifier from Super to Alt
so that a host using Super can keep its shortcuts.

## Complete example

```lua
local mod = "Super"
local k = kibernon

k.engine("floating")
k.layouts({ "us", "ru" })
k.bind("Menu", "layout")
k.bind("XF86MenuKB", "layout")

local zoom = 1.25
for _, key in ipairs({ "WheelUp", "equal", "Shift+equal", "plus", "KP_Add" }) do
    k.bind(mod .. "+" .. key, "zoom", zoom)
end
for _, key in ipairs({ "WheelDown", "minus", "KP_Subtract" }) do
    k.bind(mod .. "+" .. key, "zoom", 1 / zoom)
end

local step = 100
k.bind(mod .. "+Left", "move", -step, 0)
k.bind(mod .. "+Right", "move", step, 0)
k.bind(mod .. "+Up", "move", 0, -step)
k.bind(mod .. "+Down", "move", 0, step)
k.bind(mod .. "+MouseRight", "pan", 1)

k.bind(mod .. "+MouseLeft", "drag")
k.bind(mod .. "+Shift+MouseLeft", "resize")
k.bind(mod .. "+Q", "close")
k.bind(mod .. "+Shift+Escape", "quit")

k.bind(mod .. "+Return", "spawn", { "kitty" })
k.bind(mod .. "+B", function()
    k.spawn({ "firefox" })
end)
k.bind(mod .. "+E", "spawn", { "emacsclient", "-c", "-n", "-a", "" })

k.autostart({
    -- { "kitty" },
})
```

## Declarations

The global table `kibernon` contains the configuration API. The example gives it
the local name `k`.

- `k.engine("floating")` is required exactly once. It selects the only available
  engine. Omitting this line or naming an unknown engine rejects the config.
- `k.layouts({ "us", "ru" })` sets one to four XKB layout names in order. The
  first is active initially. Omitting the declaration selects `us`.
- `k.autostart({ { "kitty" }, { "firefox", "--new-window" } })` starts each
  command once when the compositor starts. The default list is empty.
- `k.bind(control, action, ...)` assigns a built-in action and its arguments.
  `k.bind(control, function() ... end)` assigns a Lua callback. Each control can
  have one binding. Undeclared controls remain available to applications.

Each command is a list of strings. Kibernon starts the first item directly and
passes the others as separate arguments. Spaces and empty arguments are
preserved. Shell quoting, variable expansion and pipelines do not apply.

## Controls

Join zero or more modifiers and one control with `+`, as in `Ctrl+Shift+B`.
The modifier names are `Super`, `Alt`, `Ctrl`, `Shift`, `AltGr` and `Level5`.
Modifiers must match exactly. Caps Lock and Num Lock do not affect matching.

- **Keys** use unshifted XKB keysym names such as `Return`, `Menu`, `F2`, `B`,
  `equal` or `minus`. Names ignore case. Write `Shift+equal` for the shifted US
  plus key. Kibernon uses a Latin key from another configured layout when the
  active layout produces a non-ASCII character, so the example's shortcuts also
  work while typing Russian. The two Menu bindings cover keyboards that report
  this key as either `Menu` or `XF86MenuKB`.
- **Buttons** are `MouseLeft`, `MouseRight`, `MouseMiddle`, `MouseSide`,
  `MouseExtra`, `MouseForward` and `MouseBack`.
- **Wheel directions** are `WheelUp`, `WheelDown`, `WheelLeft` and `WheelRight`.
  In both shipped configs the wheel and right button go to the program under
  the pointer when the modifier is up.

## Actions

| Action | Arguments | Effect |
| --- | --- | --- |
| `zoom` | factor | Multiply the camera zoom around the pointer. Use `2` to double and `0.5` to halve. Zoom stays between 1/8 and 8. |
| `move` | dx, dy | Move the camera in screen pixels. Positive values move it right and down. |
| `pan` | speed | Hold the control and drag the space. At speed `1` the space follows the pointer one for one. |
| `drag` | none | Hold and move the window under the pointer. |
| `resize` | none | Hold and resize the window from the nearest corner. |
| `close` | none | Ask the focused window to close. |
| `spawn` | command list | Start a program in this compositor. |
| `layout` | none | Switch to the next layout, wrapping to the first. |
| `quit` | none | Exit Kibernon. |

Use a key or mouse button for `pan`, `drag` and `resize` so it can be held until
release. Speed and zoom factors must be between `0.000001` and `1000000`.
Movement components can be fractional and must have magnitude at most `1e12`.

Callbacks take no arguments. Every action is also a function with the same
name and arguments, available inside callbacks. Actions run in order after
the callback returns successfully. If it fails, Kibernon logs an error and
discards its actions. Local variables captured by the callback persist
between presses.

```lua
local next_step = 50
k.bind("Ctrl+Right", function()
    k.move(next_step, 0)
    next_step = math.min(400, next_step * 2)
end)
```

## Editing and limits

Save the file to reload it. Kibernon checks for changed contents every 200 ms,
including creation of a previously absent default file. A successful reload
resets Lua state and replaces all bindings. Autostart runs only at startup.
If a file is invalid at startup Kibernon exits with the file and line in the
diagnostic. If a reload fails or the file disappears, the previous config stays
active. A missing engine declaration is reported at line 1.

Only load configs you trust to start programs. The Lua environment has no file,
network or shell interfaces. A config can explicitly launch programs with
`spawn` and `autostart`. It has `_G`, `_VERSION`, `assert`, `error`, `ipairs`,
`next`, `pairs`, `select`, `tonumber`, `tostring`, `type`, `math`, `utf8`, `table`
and `string`. The environment omits `table.move` and the string functions
`dump`, `find`, `match`, `gmatch`, `gsub` and `rep`.

Use a regular Lua text file up to 1 MiB. Lua has 8 MiB of memory. Each load or
callback has a limit of 250,000 instructions with a time check every 1,000
instructions at 100 ms. A config can declare up to 1,024 bindings and 128
autostart commands. A callback can queue up to 64 actions. Commands allow
128 strings including the program name and 8,192 bytes in total. API strings
are UTF-8 with no NUL bytes and can contain up to 4,096 bytes each.
