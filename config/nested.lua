local mod = "Alt"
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
-- Use a separate Firefox profile and a standalone editor in this session.
k.bind(mod .. "+B", "spawn", { "sh", "-c", [[
    d="${XDG_DATA_HOME:-$HOME/.local/share}/kibernon/firefox"
    mkdir -p -m 700 "$d" && exec firefox --profile "$d"
]] })
k.bind(mod .. "+E", "spawn", { "emacs" })

k.autostart({
    -- { "kitty" },
})
