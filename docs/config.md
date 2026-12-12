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
so that a host using Super can keep its shortcuts. Try **Alt+Return** to open
kitty, **Alt+F** to expand it and **Alt+Shift+F** to return to the space.

Two launch commands also differ in the nested example. **Alt+B** opens Firefox
with a separate persistent profile in `kibernon/firefox` under the XDG data
directory. It has its own logins and history. The example marks this profile
with `.kibernon-nested` and hides the window buttons through `user.js`.
It also disables menu bar activation by Alt, including in older marked profiles.
It skips unmarked profiles and symbolic links, trying `firefox-1`, `firefox-2`
and so on. **Alt+E** starts a separate Emacs process. A browser or editor
daemon running in the host session can keep its own windows.

## Complete example

```lua
local mod = "Super"
local k = kibernon

k.engine("floating")
k.activation("pointer")
k.border("#42dcff", 3)
k.expand_duration(320)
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
k.bind(mod .. "+F", "expand")
k.bind(mod .. "+Shift+F", "restore")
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
- `k.activation("pointer")` sends keyboard input to the window the pointer
  moves onto. Moving onto empty space keeps the last window active. Moving a
  window under a still pointer leaves keyboard input where it was.
  Use `k.activation("click")` to select a window by clicking. Omitting the
  declaration selects `"click"`, as in 0.1.0.
- `k.border("#42dcff", 3)` marks the active window. Supply a color as six
  hexadecimal digits after `#` and a width from 0 to 256 whole screen pixels.
  The border stays outside the content and keeps its thickness at any zoom.
  Width 0 or an omitted declaration disables the mark.
- `k.expand_duration(320)` sets the time for each direction of movement.
  Use a whole number from 0 to 60000 milliseconds. Zero switches instantly.
  The default is 320 ms.
- `k.layouts({ "us", "ru" })` sets one to four XKB layout names in order. The
  first is active initially. Omitting the declaration selects `us`.
- `k.autostart({ { "kitty" }, { "firefox", "--new-window" } })` starts each
  command once when the compositor starts. The default list is empty.
- `k.bind(control, action, ...)` assigns a built-in action and its arguments.
  `k.bind(control, function() ... end)` assigns a Lua callback. Each control can
  have one binding. Undeclared controls remain available to applications.

Each command is a list of strings. Kibernon starts the first item directly and
passes the others as separate arguments. Spaces and empty arguments are
preserved. To use shell features, explicitly launch a shell. The nested
example uses `sh -c` to create the Firefox profile directory on first use.

## Active windows and stacking

The active window receives the keyboard. Moving the pointer alone leaves
the stacking order unchanged. A mouse press on a window raises it, as do
the drag and resize controls. Clicking empty space clears activation. A new
window opens on top and becomes active. Dialogs stay above their parent.

Kibernon asks applications to leave title bars to the compositor and draws
no title bar. This behavior has no configuration switch. Some applications
draw their own controls anyway. In your own Firefox profile, set
`browser.tabs.inTitlebar` to `0` in `about:config` to hide the window buttons.
When Kibernon handles an Alt shortcut, Firefox can see Alt alone and toggle its menu bar.
Set `ui.key.menuAccessKeyFocuses` to `false` in `about:config` to prevent this.

## Expanding and returning

In the example, **Super+F** raises the active window and expands it to the
whole output at 1:1, even when the camera is zoomed out. The application
receives the output size with the XDG maximized state, so it can redraw
at that size and keep its normal menus and controls. Kibernon never sets
the fullscreen state. A program's own requests to maximize, minimize or
enter fullscreen still leave the view unchanged.

During either movement Kibernon keeps the original picture while the
application redraws. It briefly groups consecutive repaints so a temporary
layout, such as terminal text waiting to wrap, stays out of the blend.
A late redraw can finish fading in after the window stops moving. With a
duration of zero, Kibernon waits for the redraw and shows it in one step.

Sharp 1:1 output requires the application to draw at the requested size.
If a fixed-size client keeps sending a smaller buffer, Kibernon scales
that buffer to fill the screen.

**Super+Shift+F** restores the expanded window to its original position,
size and stacking order. The camera stays in place throughout. The restored
window remains active even if the pointer now rests over another window.
Press Super+F again without moving the pointer to expand the same window.

Only one window can expand at a time. Another `expand` does nothing until
the return finishes. A new window or dialog opens above the expanded window
at 1:1 and receives keyboard input. The `restore` action still applies to
the expanded window. Closing it immediately reveals the space.

During expansion, including both movements, the camera, drag and resize
controls have no effect. Unbound input still goes to applications. The
border follows the moving window and is clipped at the output edges, leaving
the entire screen for the application when fully expanded.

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
| `expand` | none | Expand the active window. Does nothing when there is no active window. |
| `restore` | none | Return the expanded window. Does nothing when there is no expanded window. |
| `close` | none | Ask the active window to close. |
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

For example, to use two keys in place of the example's expansion controls,
replace those two bindings with the following. Each form also works with
buttons and wheel directions.

```lua
k.bind("F8", "expand")
k.bind("F9", function() k.restore() end)
```

The same callback form accepts `k.expand()`. A callback can also track a
value across presses. Here each key press increases the next camera step.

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
resets Lua state and replaces all bindings. An expanded window stays expanded.
Border changes take effect immediately. A new duration applies to the next
movement. Autostart runs only at startup.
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
