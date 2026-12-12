use super::*;
use smithay::input::keyboard::xkb;

const PATH: &str = "some/directory/with/a/long/path/that/would/be/truncated/by/lua/settings.lua";
const ENGINE: &str = "kibernon.engine('floating')";

fn compile(s: &str) -> Result<Config, String> {
    Config::compile(PATH.into(), Some(s.as_bytes().to_vec()))
}

fn key(name: &str) -> Control {
    Control::Key(xkb::keysym_from_name(name, xkb::KEYSYM_NO_FLAGS))
}

#[test]
fn explicit_engine_has_no_implicit_bindings() {
    assert!(compile("").err().unwrap().contains("missing engine"));
    let config = compile(ENGINE).unwrap();
    assert_eq!(config.engine, "floating");
    assert_eq!(config.layouts, "us");
    assert_eq!(config.activation, Activation::Click);
    assert_eq!(config.border.width, 0);
    assert_eq!(config.expand_duration, Duration::from_millis(320));
    assert!(config.bindings.is_empty());
    assert!(config.autostart.is_empty());
}

#[test]
fn shipped_configs_share_controls_and_use_session_specific_launches() {
    let defaults = include_str!("../../config/default.lua");
    let nested = include_str!("../../config/nested.lua");
    for (source, expected) in [(defaults, "Super"), (nested, "Alt")] {
        assert!(source.starts_with(&format!("local mod = \"{expected}\"")));
    }
    let shared = |source: &str| {
        let (controls, launches) = source.split_once("k.bind(mod .. \"+Return\"").unwrap();
        let (_, autostart) = launches.split_once("k.autostart(").unwrap();
        format!("{controls}{autostart}")
    };
    assert_eq!(
        shared(&defaults.replacen("Super", "Alt", 1)),
        shared(nested)
    );
    let mods = ModifiersState {
        logo: true,
        caps_lock: true,
        num_lock: true,
        ..Default::default()
    };
    let shift = ModifiersState {
        shift: true,
        ..mods
    };
    let config = Config::compile(PATH.into(), None).unwrap();
    assert_eq!(config.layouts, "us,ru");
    assert_eq!(config.activation, Activation::Pointer);
    assert_eq!(config.expand_duration, Duration::from_millis(320));
    assert_eq!(config.actions(&mods, key("f")), Some(vec![Action::Expand]));
    assert_eq!(
        config.actions(&shift, key("f")),
        Some(vec![Action::Restore])
    );
    assert_eq!(
        config.border,
        Border {
            color: [0x42, 0xdc, 0xff],
            width: 3
        }
    );
    assert!(config.autostart.is_empty());
    assert_eq!(
        config.actions(&mods, key("equal")),
        Some(vec![Action::Zoom(1.25)])
    );
    assert_eq!(
        config.actions(&shift, key("equal")),
        Some(vec![Action::Zoom(1.25)])
    );
    assert_eq!(
        config.actions(&mods, key("b")),
        Some(vec![Action::Spawn(vec!["firefox".into()])])
    );
    assert_eq!(
        config.actions(&mods, key("e")),
        Some(vec![Action::Spawn(
            ["emacsclient", "-c", "-n", "-a", ""]
                .map(String::from)
                .into()
        )])
    );
    let plain = ModifiersState::default();
    for menu in ["Menu", "XF86MenuKB"] {
        assert_eq!(
            config.actions(&plain, key(menu)),
            Some(vec![Action::Layout])
        );
    }
    assert_eq!(config.actions(&plain, Control::Button(0x111)), None);
    assert_eq!(config.actions(&plain, Control::WheelUp), None);
    assert_eq!(
        config.actions(&shift, Control::Button(0x110)),
        Some(vec![Action::Resize])
    );
    assert_eq!(
        config.actions(&mods, Control::Button(0x110)),
        Some(vec![Action::Drag])
    );
    let nested = compile(nested).unwrap();
    assert_eq!(nested.actions(&mods, Control::WheelDown), None);
    let alt = ModifiersState { alt: true, ..plain };
    assert_eq!(
        nested.actions(&alt, key("Return")),
        config.actions(&mods, key("Return"))
    );
    assert_eq!(
        nested.actions(&alt, key("e")),
        Some(vec![Action::Spawn(vec!["emacs".into()])])
    );
    assert_eq!(
        nested.actions(&alt, Control::WheelDown),
        Some(vec![Action::Zoom(0.8)])
    );
}

#[test]
fn errors_identify_the_file_and_call_site() {
    for code in [
        "k.engine('unknown')",
        "k.engine(1)",
        "k.layouts({})",
        "k.layouts({'../private'})",
        "k.layouts({'us', nil, 'ru'})",
        "k.activation('hover')",
        "k.activation(true)",
        "k.activation('pointer') k.activation('click')",
        "k.border('#123456')",
        "k.border('123456', 1)",
        "k.border('#ffGG00', 3)",
        "k.border('#123456', -1)",
        "k.border('#abcdef', 1.5)",
        "k.border('#123456', 257)",
        "k.border('#123456', 0) k.border('#123456', 1)",
        "k.expand_duration(-1)",
        "k.expand_duration(0.5)",
        "k.expand_duration(60001)",
        "k.expand_duration(0) k.expand_duration(1)",
        "k.expand_duration('300')",
        "k.bind('F1', 'expand', true)",
        "k.bind('F2', 'restore', 0)",
        "k.autostart({{'a', false}})",
        "k.autostart({{'', 'a'}})",
        "k.autostart({bogus = {'a'}})",
        "k.bind('MouseRight', 'zoom', 0)",
        "k.bind('F1', 'move', 1/0, 2)",
        "k.bind('F1', 'move', 1e20, 2)",
        "k.bind('F1', 'pan', '1')",
        "k.bind('WheelUp', 'drag')",
        "k.bind('F1', 'unknown')",
        "k.bind('F1', 'quit', true)",
        "k.bind('F1', function() end, 1)",
        "k.bind('F1', 'close') k.bind('F1', 'quit')",
        "k.bind('NoSuchKey', 'quit')",
        "k.bind('Bogus+E', 'quit')",
        "k.bind('Alt+Alt+E', 'quit')",
        r"k.bind('F1\0', 'quit')",
        "k.spawn({'a'})",
        "error('broken')",
        "local a = )",
        "while true do end",
        "while true do pcall(function() while true do end end) end",
        "setmetatable({}, {__gc = function() while true do end end})",
        "setmetatable({}, {__close = function() while true do end end})",
        "getmetatable('').__index = {}",
        "loadfile('x')",
        "os.execute()",
    ] {
        let error = compile(&format!("local k = kibernon\n\n{code}\n{ENGINE}"))
            .err()
            .unwrap();
        assert!(
            error.starts_with(&format!("{PATH}:3:")),
            "{code} => {error}"
        );
    }
}

#[test]
fn callbacks_keep_state_and_discard_partial_actions_on_error() {
    let config = compile(
        r#"
        local k = kibernon
        k.engine("floating")
        k.autostart({ {"test", "a b", ""} })
        local n = 0
        k.bind("F1", function()
            n = n + 1
            k.move(n, -n)
            k.spawn({"test", tostring(n)})
        end)
        k.bind("F2", function() k.quit() while true do end end)
        k.bind("F3", function() k.close() k.engine("floating") end)
    "#,
    )
    .unwrap();
    assert_eq!(config.autostart, vec![vec!["test", "a b", ""]]);
    let mods = ModifiersState::default();
    for n in 1..=2 {
        assert_eq!(
            config.actions(&mods, key("F1")),
            Some(vec![
                Action::Move(n as f64, -n as f64),
                Action::Spawn(vec!["test".into(), n.to_string()]),
            ])
        );
        assert_eq!(config.actions(&mods, key("F2")), Some(vec![]));
        assert_eq!(config.actions(&mods, key("F3")), Some(vec![]));
    }
}

#[test]
fn language_is_lua_55_with_a_restricted_environment_and_memory_limit() {
    compile(
        r#"
        assert(_VERSION == "Lua 5.5")
        assert(not (os or io or package or require or debug or coroutine))
        assert(not (load or dofile or loadfile or getmetatable or setmetatable or pcall or xpcall))
        assert(not (_G.io or string.dump or ("").rep or table.move))
        kibernon.engine("floating")
    "#,
    )
    .unwrap();
    assert!(
        compile("local s = 'x' for i = 1,30 do s = s..s end")
            .err()
            .unwrap()
            .contains("memory")
    );
    assert!(compile("\x1bLua").is_err());
}

#[test]
fn atomic_edits_recover_after_a_bad_file() {
    let path = PathBuf::from(format!("target/reload-{}.lua", std::process::id()));
    fs::create_dir_all("target").unwrap();
    fs::write(&path, format!("{ENGINE}\nkibernon.bind('F1','quit')")).unwrap();
    let mut config = Config::load(Some(path.clone())).unwrap();
    fs::write(&path, "while true do end").unwrap();
    config.next_check = Instant::now();
    assert!(config.poll().is_none());
    assert_eq!(
        config.actions(&ModifiersState::default(), key("F1")),
        Some(vec![Action::Quit])
    );
    let edit = path.with_extension("tmp");
    fs::write(&edit, format!("{ENGINE}\nkibernon.bind('F2','quit')")).unwrap();
    fs::rename(edit, &path).unwrap();
    config.next_check = Instant::now();
    let replacement = config.poll().unwrap();
    fs::remove_file(path).unwrap();
    assert_eq!(
        replacement.actions(&ModifiersState::default(), key("F1")),
        None
    );
    assert_eq!(
        replacement.actions(&ModifiersState::default(), key("F2")),
        Some(vec![Action::Quit])
    );
}

#[test]
fn documented_example_matches_the_shipped_window_controls() {
    let docs = include_str!("../../docs/config.md");
    let (_, examples) = docs.split_once("```lua\n").unwrap();
    let (source, _) = examples.split_once("\n```").unwrap();
    let config = compile(source).unwrap();
    let shipped = Config::compile(PATH.into(), None).unwrap();
    assert_eq!(config.activation, shipped.activation);
    assert_eq!(config.border, shipped.border);
    assert_eq!(config.expand_duration, shipped.expand_duration);
    let mods = ModifiersState {
        logo: true,
        ..Default::default()
    };
    for control in ["b", "e", "f"] {
        assert_eq!(
            config.actions(&mods, key(control)),
            shipped.actions(&mods, key(control))
        );
    }
    let shift = ModifiersState {
        shift: true,
        ..mods
    };
    assert_eq!(
        config.actions(&shift, key("f")),
        Some(vec![Action::Restore])
    );
}

#[test]
fn expansion_controls_can_use_callbacks_buttons_and_wheels() {
    let config = compile(
        r##"
        local k = kibernon
        k.engine("floating")
        k.activation("click")
        k.border("#123AbC", 0)
        k.expand_duration(0)
        k.bind("WheelUp", "expand")
        k.bind("MouseRight", function() k.restore() end)
        k.bind("F1", function() k.expand() k.restore() end)
        "##,
    )
    .unwrap();
    assert_eq!(config.activation, Activation::Click);
    assert_eq!(
        config.border,
        Border {
            color: [0x12, 0x3a, 0xbc],
            width: 0
        }
    );
    assert!(config.expand_duration.is_zero());
    let mods = ModifiersState::default();
    assert_eq!(
        config.actions(&mods, Control::WheelUp),
        Some(vec![Action::Expand])
    );
    assert_eq!(
        config.actions(&mods, Control::Button(0x111)),
        Some(vec![Action::Restore])
    );
    assert_eq!(
        config.actions(&mods, key("F1")),
        Some(vec![Action::Expand, Action::Restore])
    );
}
