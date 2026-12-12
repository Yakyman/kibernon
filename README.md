# Kibernon

Kibernon is a Wayland compositor in design, with floating windows on an infinite, zoomable plane.

Status: early development. Version 0.1.0 is the first step: the infinite space, floating
windows and the Lua config. It is not ready for daily use yet.

Build with stable Rust, a C compiler, pkg-config and the Wayland and XKB libraries.
On Arch Linux, install `base-devel rust wayland libxkbcommon xkeyboard-config libglvnd`
and an EGL driver such as `mesa`. Lua 5.5 builds with the project.

```sh
cargo build --release
```

From a terminal in a Wayland session, run the nested window with Alt shortcuts.

```sh
target/release/kibernon --config config/nested.lua
```

Use Alt and the wheel to zoom, Alt and the right button to pan, Alt+Return
to start `kitty`, and Alt+Shift+Escape to quit. Without `--config`, Kibernon
reads `~/.config/kibernon/config.lua` or uses its embedded Super bindings.
See [the config guide](docs/config.md) for all controls and a complete example.
