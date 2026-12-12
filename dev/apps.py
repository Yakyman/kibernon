"""Exercise decoration negotiation and application launch in a shared desktop session."""

from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import quote

import numpy as np

from check import argv
from host import BIN, FRAMES, HOST_NAME, OUT, ROOT, read, require, session, wait


@contextmanager
def original_binary():
    """Build the comparison release without replacing the binary under test."""
    with tempfile.TemporaryDirectory(prefix="release-", dir=OUT) as directory:
        root = Path(directory)
        source = subprocess.check_output(
            ["git", "archive", "v0.1.0", "Cargo.toml", "Cargo.lock", "src", "config"], cwd=ROOT)
        with tarfile.open(fileobj=BytesIO(source)) as archive:
            archive.extractall(root, filter="data")
        # Reuse compiled dependencies only. Both versions have the same package name
        # and version, so a shared target could silently supply the wrong executable.
        cache = ROOT / "target/release/build"
        if cache.is_dir():
            shutil.copytree(cache, root / "target/release/build",
                            ignore=shutil.ignore_patterns("kibernon*"))
        result = subprocess.run(["cargo", "build", "--locked", "--release", "--target-dir", "target"],
                                cwd=root, capture_output=True, text=True)
        require(result.returncode == 0, f"v0.1.0 build failed: {result.stderr[-500:]}")
        yield root / "target/release/kibernon"


def session_bus(h):
    socket = h.dir / "bus"
    address = "unix:path=" + quote(str(socket))
    h.spawn("dbus-daemon", "--session", "--nofork", "--address=" + address)
    wait(socket.is_socket, "session bus did not start")
    h.env["DBUS_SESSION_BUS_ADDRESS"] = address


def mapped(h, name, offset, host=False):
    """Match the named application's toplevel on the intended display."""
    size = "1280, 800" if host else "720, 480"

    def active():
        trace = read(h.log)[offset:]
        match = re.search(rf'(xdg_toplevel#\d+)\.set_app_id\("{name}"\)', trace)
        if match and not host:
            require(f"{match[1]}.configure(1280, 800," not in trace,
                    f"{name} opened on the host display")
        return (match and f"{match[1]}.configure({size}," in trace
                and re.search(r"wl_keyboard#\d+\.enter\(", trace)
                and (name != "firefox" or '.set_title("Mozilla Firefox")' in trace))

    wait(active, f"{name} did not open at {size} and receive keyboard focus", 15)


def toolbar_visible(image, right, top):
    # A wide first buffer can be clipped at the requested right edge. Wait
    # for the application menu below the tabs, independent of window buttons.
    menu = np.asarray(image.crop((right - 32, top + 44, right - 6, top + 78)))
    return (menu.max(axis=2) < 120).sum() > 15 and (menu.min(axis=2) > 180).mean() > 0.6


def navigate(h, page, offset=0, box=None):
    """Open a local file from the first-run Firefox window using real keys."""
    wait(lambda: "Welcome to Firefox" in read(h.log)[offset:],
         "missing first-run page in the new Firefox profile", 12)
    h.key("Return")

    def tabs():
        # A bright splash screen or another window behind the browser
        # must not be mistaken for the tab labels.
        x, y = (box.x, box.y) if box else (280, 160)
        image = h.screen()
        strip = np.asarray(image.crop((x + 8, y + 2, x + 460, y + 36)))
        if ((strip.min(axis=2) > 180).mean() > 0.7 and (strip.max(axis=2) < 120).sum() > 200
                and toolbar_visible(image, x + 720, y)):
            return image

    first = wait(tabs, "Firefox did not show its tabs", 12)
    title = re.search(r"<title>([^<]+)</title>", page.read_text())[1]
    # The first-run page may take focus just as the tabs appear.
    for attempt in range(2):
        h.key("Control_L+l")
        h.x("type", "--delay", 8, page.as_uri())
        h.key("Return")
        try:
            wait(lambda: f'.set_title("{title}' in read(h.log)[offset:],
                 "Firefox did not open the test page from its address bar", 4)
            return first
        except AssertionError:
            if attempt:
                raise


def capture(h, name, filename, host=False, sky=None):
    """Keep the observed frame. A later grab may land in a startup transition."""
    x, y = (0, 0) if host else (280, 160)

    def painted():
        image = h.screen()
        pixels = np.asarray(image)
        top = pixels[y+2:y+80, x+8:x+300, 0]
        if name == "kitty":
            if image.getpixel((900, 250)) != (23, 53, 78) or (top > 180).sum() < 100:
                return
        elif (top > 180).mean() < 0.6 or (top < 120).sum() < 200:
            return  # Wait for the menu or tabs beyond the first blank buffer.
        if name == "firefox" and not host:
            if (pixels[200:620, 1060:, 0] > 140).mean() > 0.05 or not toolbar_visible(image, x + 720, y):
                return  # The first Firefox buffer can extend past the requested size.
        if name == "emacs":
            # Compare the same welcome text in both releases. An existing
            # daemon shows just two lines in the scratch buffer.
            ink = (pixels[y+70:y+280, x+12:x+660, 1] < 120).sum()
            if ink < (1300 if host or sky is not None else 3000):
                return
        if sky is not None and not (
            np.array_equal(pixels[48:, :220], sky[48:, :220])
            and np.array_equal(pixels[48:, -220:], sky[48:, -220:])
            and (pixels[200:600, 320:960, 0] > 140).mean() > 0.5
        ):
            return
        return image

    image = wait(painted, f"{filename} window did not appear on the expected display", 12)
    image.save(FRAMES / (filename + ".png"))
    return np.asarray(image)


def request_buttons(h):
    # Request all three window buttons in this temporary home only.
    h.env["GSETTINGS_BACKEND"] = "keyfile"
    subprocess.run(["gsettings", "set", "org.gnome.desktop.wm.preferences",
                    "button-layout", "appmenu:minimize,maximize,close"],
                   env=h.env, check=True, timeout=5)


def decoration_frame(name, binary, suffix="", native=False):
    with session("F5") as h:
        session_bus(h)
        request_buttons(h)
        if name == "kitty":
            args = ["kitty", "--title", "kitty", "-o", "background=#17354e",
                    "sh", "-c", 'echo "A terminal in Kibernon"; cat']
        elif name == "emacs":
            args = ["emacs", "--title", "Emacs"]
        else:
            profile = h.dir / "browser"
            profile.mkdir()
            if native:
                (profile / "user.js").write_text('user_pref("browser.tabs.inTitlebar", 0);\n')
            args = ["firefox", "--profile", profile, "about:blank"]
        command = argv("env", "WAYLAND_DEBUG=client", *args)
        h.start(f'kibernon.engine("floating")\nkibernon.bind("F1", "spawn", {command})', binary)
        offset = len(read(h.log))
        h.key("F1")
        mapped(h, name, offset)
        pixels = capture(h, name, f"F5-{name}{suffix}")
        return pixels, read(h.log)[offset:]


def button_areas(frame):
    # Each third of the right end of the tab strip fits one window button.
    # Compare with the strip around each icon as the startup theme changes.
    strip = frame[164:196, 888:994, 0]
    return tuple(int((part < int(np.percentile(part, 95)) - 8).sum())
                 for part in np.array_split(strip, 3, axis=1))


def f5():
    evidence = []
    with original_binary() as original:
        for name in ("kitty", "emacs", "firefox"):
            old, before = decoration_frame(name, original, "-v0.1.0")
            new, trace = decoration_frame(name, BIN)
            require("_decoration_manager" not in before, "unexpected decorations in v0.1.0")
            if name == "kitty":
                require(re.search(r"zxdg_toplevel_decoration_v1#\d+\.configure\(2\)", trace),
                        "kitty did not receive server-side XDG decorations")
                background = (23, 53, 78)
                require(tuple(old[170, 900]) != background and tuple(new[170, 900]) == background,
                        "kitty title bar did not give way to terminal pixels")
            else:
                require(re.search(r"org_kde_kwin_server_decoration_manager#\d+\.default_mode\(2\)", trace)
                        and re.search(r"org_kde_kwin_server_decoration#\d+\.mode\(2\)", trace),
                        f"{name} did not receive server-side KDE decorations")
            if name == "emacs":
                # The File and Edit menus move up into the previous title bar.
                require((old[163:185, 288:565, 0] < 140).sum() < 10
                        and (new[163:185, 288:565, 0] < 140).sum() > 100,
                        "Emacs still has a title bar above the menu")
            if name == "firefox":
                plain, opted = decoration_frame(name, BIN, "-native", native=True)
                require(".request_mode(1)" in trace and ".request_mode(2)" in opted,
                        "Firefox did not change its decoration preference")
                areas = tuple(map(button_areas, (old, new, plain)))
                evidence.append(f"Firefox button areas in v0.1.0, stock and without buttons: {areas}")
                require(min(areas[0] + areas[1]) > 300 and sum(areas[2]) < 200,
                        f"unexpected Firefox button areas before and after preference: {areas}")
                trace += "\nFirefox with browser.tabs.inTitlebar=0\n" + opted
            evidence.append(name)
            evidence.extend(line for line in trace.splitlines()
                            if "_decoration" in line or "browser.tabs.inTitlebar" in line)
    (OUT / "F5-protocols.txt").write_text("\n".join(evidence) + "\n")
    return "v0.1.0 comparison, kitty XDG, Emacs KDE, Firefox KDE with and without all three window buttons"


def check_emacs_geometry():
    # A grid-sized client can round a floating configure by several pixels.
    # Check the buffers it actually allocates as well as its XDG geometry.
    with session("F6") as h:
        session_bus(h)
        config = (ROOT / "config/default.lua").read_text()
        command = argv("env", "WAYLAND_DEBUG=client", "emacs", "--title", "Emacs")
        h.start(config + f'\nk.bind("F1", "spawn", {command})\n')
        h.key("F1")
        mapped(h, "emacs", 0)
        capture(h, "emacs", "F6-emacs-start")
        geometry = r"xdg_surface#\d+\.set_window_geometry\(0, 0, (\d+, \d+)\)"
        initial = re.findall(geometry, read(h.log))[-1]
        for key, size, phase in (("f", "1280, 800", "expanded"), ("Shift_L+f", initial, "restored")):
            start = len(read(h.log))
            h.mod(key)

            def resized():
                trace = read(h.log)[start:]
                return (size in re.findall(geometry, trace)
                        and re.search(rf"create_buffer\(new id wl_buffer#\d+, \d+, {size},", trace))

            wait(resized, f"Emacs did not draw a {size.replace(', ', 'x')} buffer")
            if phase == "expanded":
                def fills_output():
                    image = h.screen()
                    red = np.asarray(image)[:, :, 0]
                    edges = (red[0], red[-1], red[:, 0], red[:, -1])
                    if all((edge > 140).mean() > 0.6 for edge in edges):
                        return image

                full = wait(fills_output, "Emacs did not reach all four edges")
                full.save(FRAMES / "F6-emacs-expanded.png")
            else:
                wait(lambda: h.screen().getpixel((279, 160)) == (66, 220, 255),
                     "Emacs did not return to its floating position")
                capture(h, "emacs", "F6-emacs-restored")
        lines = (line for line in read(h.log).splitlines()
                 if ".set_window_geometry(" in line or ".create_buffer(" in line)
        (OUT / "F6-emacs.txt").write_text("\n".join(lines) + "\n")


def host_emacs(h):
    daemon = h.spawn("emacs", "--fg-daemon")

    def ready():
        check = subprocess.run(["emacsclient", "--eval", "(emacs-pid)"], env=h.env,
                               capture_output=True, text=True, timeout=5)
        return check.returncode == 0 and check.stdout.strip() == str(daemon.pid)

    wait(ready, "host Emacs daemon did not answer")
    subprocess.run(["emacsclient", "-c", "-n"], env=h.env, capture_output=True,
                   check=True, timeout=10)
    return daemon


def daemon_displays(h):
    result = subprocess.run(["emacsclient", "--eval", "(mapcar #'terminal-name (frame-list))"],
                            env=h.env, capture_output=True, check=True, text=True, timeout=5)
    return result.stdout


def f13():
    import browser_keys

    config = (ROOT / "config/nested.lua").read_text()
    launches = (("firefox", "b", False), ("firefox", "b", True), ("emacs", "e", False))
    for name, key, earlier in launches:
        label = f"F13-{name}" + ("-earlier" if earlier else "")
        with session("F13") as h:
            session_bus(h)
            # Both instances inherit the same home, runtime directory and bus.
            h.env["WAYLAND_DEBUG"] = "client"
            if name == "firefox":
                request_buttons(h)
            host = h.spawn("firefox", "about:blank") if name == "firefox" else host_emacs(h)
            mapped(h, name, 0, host=True)
            capture(h, name, label + "-host", host=True)
            if name == "emacs":
                displays = daemon_displays(h)
                require(f'"{HOST_NAME}"' in displays, "missing host Emacs frame")
            h.start(config)
            sky = np.asarray(h.shot(label + "-sky"))
            require((sky[:, :, 0] == 0).mean() > 0.9, "host still covering Kibernon")
            if name == "firefox":
                profile = browser_keys.profile(h.dir, earlier)
                page = h.dir / "page.html"
                page.write_text(browser_keys.PAGE)
            offset = len(read(h.log))
            h.key("Alt_L+" + key)
            mapped(h, name, offset)
            if name == "firefox":
                browser_keys.check_profile(profile, earlier)
                first = navigate(h, page, offset)
                first.crop((277, 157, 1003, 235)).save(FRAMES / (label + "-top.png"))
                wait(lambda: h.screen().getpixel((640, 400)) == (197, 223, 239),
                     "Firefox did not open the local test page", 10)
            frame = capture(h, name, label, sky=sky)
            require(host.poll() is None, f"host {name} exited")
            if name == "emacs":
                require(daemon_displays(h) == displays, "nested launch reused the host Emacs daemon")
            else:
                # With no buttons the tab search icon still occupies about 116 pixels.
                area = max(sum(button_areas(np.asarray(first))), sum(button_areas(frame)))
                require(area < 200, f"nested Firefox still has window buttons ({area} dark pixels)")
                browser_keys.check_keys(h, label, area)
    return ("Alt+B opened fresh and earlier Firefox profiles without buttons or an Alt menu, "
            "Alt+E opened Emacs, host browser and daemon kept their windows")
