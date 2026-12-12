"""Black-box checks. No compositor code is imported or linked into these tests."""

from pathlib import Path
import json
import os
import re
import subprocess
import sys
import time
import traceback

import numpy as np
from PIL import Image

from host import BIN, FRAMES, HOST_NAME, OUT, ROOT, read, require, session, wait
from vision import ALT, BOARD, EDGE, FOOT, MENU, PHOTO, TARGET, Box, locate, parallax, stars, visible, zoomed_stars


def argv(*args):
    return "{" + ", ".join(json.dumps(str(arg)) for arg in args) + "}"


PROBE = Path(__file__).with_name("probe.py").resolve()
TERMINAL = argv("foot", "-c", "/dev/null", "-f", "DejaVu Sans Mono:size=20",
                "-o", "colors-dark.background=131c39",
                "-o", "colors-light.background=131c39", "-o", "cursor.blink=no",
                "python", PROBE, "terminal")
CONFIG = f"""local k = kibernon
k.engine("floating")
k.layouts({{"us","ru"}})
k.bind("Menu", "layout")
k.bind("Super+WheelUp", "zoom", 2)
k.bind("Super+WheelDown", "zoom", 0.5)
k.bind("Super+MouseRight", "pan", 1)
k.bind("Super+MouseLeft", "drag")
k.bind("Super+Shift+MouseLeft", "resize")
k.bind("Super+Q", "close")
k.bind("Super+Shift+Escape", "quit")
k.bind("Super+Return", "spawn", {TERMINAL})
k.bind("Super+B", "spawn", {argv('python', PROBE, 'board')})
k.bind("Super+A", "spawn", {argv('python', PROBE, 'alt')})
k.bind("Super+E", function() k.spawn({{"weston-image", "photo.png"}}) end)
"""


def board(h):
    h.mod("b")
    require(h.expect("board.socket") != HOST_NAME, "GTK client bypassed Kibernon")
    window = visible(h)
    Box(window.x + 80, window.y + 76, 72, 48).check(visible(h, TARGET))
    return window


def terminal(h, name, keys, expected):
    require(h.expect("terminal.socket") != HOST_NAME, "terminal bypassed Kibernon")
    box = visible(h, FOOT)
    before = h.shot(name + "-before")
    for key in keys:
        h.key(key)
    h.key("Return")
    line = h.expect("terminal.line")
    require(line == expected, f"terminal received {line!r}, expected {expected!r}")
    after = h.shot(name)
    # Check the echoed glyphs as well as the bytes delivered through the PTY.
    def ink(image):
        pixels = np.asarray(image.crop(box.crop()))
        return int((pixels[:, :, 0] > 120).sum())
    require(ink(after) - ink(before) >= 20, "terminal did not show the new text")


def check_document_references():
    # Source and tests must be usable with just the documentation in the checkout.
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT, text=True).split("\0")
    shipped = {Path(f).name for f in files if f.endswith(".md")}
    for name in files:
        if name.endswith((".py", ".sh", ".rs", ".lua")):
            references = set(re.findall(r"\b[\w-]+\.md\b", read(ROOT / name)))
            require(references <= shipped, f"{name} refers to an untracked document: {references - shipped}")


def e1():
    check_document_references()
    count = 0
    for args in (["cargo", "build", "--release"], ["cargo", "test"]):
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                                env=os.environ | {"CARGO_TERM_COLOR": "never"})
        log = result.stdout + result.stderr
        warnings = re.search(r"warning: `kibernon`.*generated", log)
        if result.returncode or warnings:
            (OUT / "E1.log").write_text(log)
            raise AssertionError(f"{' '.join(args)} failed or emitted warnings, see E1.log")
        count += sum(map(int, re.findall(r"test result: ok\. (\d+) passed", log)))
    return f"release build, {count} tests, no project warnings"


def e2():
    center = (640, 400)
    with session("E2", None) as h:
        require("embedded default config" in read(h.log).lower(), "no default config notice")
        image = h.shot("E2")
        points = stars(image)
        require(np.mean(np.asarray(image).max(axis=2) == 0) > 0.94, "sky is not black")
        for x in (True, False):
            for y in (True, False):
                quadrant = ((points[:, 0] < 640) == x) & ((points[:, 1] < 400) == y)
                require(quadrant.sum() > 40, "too few stars in one quadrant")
        h.wheel(4, center)
        wheel = h.shot("E2-wheel")
        require(wheel.tobytes() != image.tobytes(), "default wheel zoom did nothing")
        h.move(*center)
        h.mod("minus")
        require(h.shot("E2-return").tobytes() == image.tobytes(), "minus did not undo wheel zoom")
        h.move(*center)
        h.mod("Shift_L+equal")
        require(h.shot("E2-plus").tobytes() == wheel.tobytes(), "plus and wheel zoom differ")

    with session("E2", (ROOT / "config/nested.lua").read_text()) as h:
        initial = h.shot("E2-nested")
        h.wheel(4, center)
        require(initial.tobytes() == h.shot("E2-super").tobytes(), "Super still active with Alt config")
        h.move(*center)
        h.key("Alt_L+equal")
        require(wheel.tobytes() == h.shot("E2-alt").tobytes(), "nested Alt shortcut did not zoom")
    return f"embedded config, black sky, {len(points)} bright peaks, Super and Alt controls"


def e3():
    cases = [
        ('kibernon.layouts({"us"})', 1, "missing engine"),
        ('-- invalid\nkibernon.engine("absent")', 2, "unknown engine"),
    ]
    with session("E3") as h:
        for text, line, reason in cases:
            h.config.write_text(text)
            offset = len(read(h.log))
            proc = h.spawn(BIN, "--config", h.config)
            wait(lambda: h.listening() or proc.poll() is not None,
                 f"no response to {reason}", 4)
            require(proc.poll() is not None and proc.returncode != 0, f"accepted {reason}")
            require(proc.returncode > 0, f"crash on {reason}")
            message = read(h.log)[offset:]
            require(f"{h.config.name}:{line}:" in message and reason in message.lower(),
                    f"missing diagnostic for {reason}: {message.strip()}")
    return "missing and unknown engines rejected with source locations"


def e4():
    with session("E4", CONFIG) as h:
        Image.new("RGB", (376, 272), PHOTO).save(h.dir / "photo.png")
        require(not any(locate(h.screen(), c) for c in (FOOT, BOARD, PHOTO)),
                "client already present before its shortcut")
        h.mod("Return")
        visible(h, FOOT)
        h.shot("E4-terminal")
        board(h)
        h.shot("E4-gtk")
        h.mod("e")
        visible(h, PHOTO)
        image = h.shot("E4")
        for color in (FOOT, BOARD, PHOTO):
            require(locate(image, color), f"missing window {color} in final frame")
    return "foot, GTK and weston-image opened from bindings including a Lua function"


def click_target(h, target, z):
    h.click(1, target.point(10, 34, z))
    x, y = map(float, h.expect("board.click").split())
    require(abs(x - 10) <= 1 and abs(y - 34) <= 1, f"click at ({x}, {y}), wanted (10, 34)")


def e5():
    with session("E5", CONFIG) as h:
        board(h)
        target = visible(h, TARGET)
        click_target(h, target, 1)
        image = h.shot("E5-click")
        require(image.getpixel(target.point(10, 34)) == (255, 255, 255), "missing click mark")
        h.mod("Return")
        terminal(h, "E5", ["a", "b", "Menu", "z"], "abя")
    return "GTK click (10,34), terminal echoed Latin ab and Cyrillic я after Menu"


def e6():
    scales = []
    for z, button in ((0.5, 5), (2, 4)):
        with session("E6", CONFIG) as h:
            name = f"E6-{z}x"
            anchor = (420, 280)
            initial = h.shot(name + "-sky")
            h.wheel(button, anchor)
            sky = h.shot(name + "-scale")
            scales.append(zoomed_stars(initial, sky, anchor, z))
            h.wheel(9 - button, anchor)
            box = board(h)
            original = visible(h, TARGET)
            anchor = box.point(140, 120)
            h.wheel(button, anchor)
            image = h.shot(name + "-zoom")
            target = locate(image, TARGET)
            original.zoom(anchor, z).check(target, 2)
            click_target(h, target, z)
            h.click(1, target.point(138, 20, z))
            h.key("x")
            h.key("y")
            h.expect("board.entry", "xy")
            before = h.shot(name + "-text")
            h.click(5, target.point(42, 120, z))
            wait(lambda: float(h.marker("board.offset") or 0) > 0, "wheel did not scroll GTK")
            after = h.shot(name)
            target.check(locate(after, TARGET))
            region = (*target.point(5, 90, z), *target.point(150, 168, z))
            diff = np.asarray(before.crop(region)) != np.asarray(after.crop(region))
            require(diff.mean() > 0.3, "wheel did not move visible content")

            # A shrunken window must not catch a click beyond its visible edge.
            if z < 1:
                right, bottom = locate(after).corner()
                h.click(1, (right + 12, bottom + 12))
                h.key("z")
                h.click(1, target.point(180, 20, z))
                require(h.marker("board.entry") == "xy", "outside click left focus on window")
                h.key("End")
                h.key("q")
                h.expect("board.entry", "xyq")

            # Keep the opposite corner in view to test surface hit bounds,
            # separately from coordinate delivery within the selected surface.
            h.wheel(9 - button, anchor)
            anchor = box.point(box.w - 72, box.h - 72)
            h.wheel(button, anchor)
            edge = locate(h.shot(name + "-corner"), EDGE)
            Box(box.x + box.w - 104, box.y + box.h - 88, 56, 40).zoom(anchor, z).check(edge, 2)
            h.click(1, edge.point(18, 20, z))
            x, y = map(float, h.expect("board.edge").split())
            require(abs(x - 18) <= 1 and abs(y - 20) <= 1, "lower-right hit missed")
    return f"0.5x and 2x at pointer, input and scrolling, far/near star scale peaks {scales}"


def e7():
    config = CONFIG + 'k.bind("Super+Right", "move", 200, 0)\n'
    with session("E7", config) as h:
        window = board(h)
        before = h.shot("E7-before")
        h.move(40, 720)
        h.x("keydown", "Super_L", "mousedown", 3)
        h.move(240, 720)
        h.x("mouseup", 3, "keyup", "Super_L")
        after = h.shot("E7-after")
        moved = locate(after)
        window.shift(200, 0).check(moved)
        peaks = parallax(before, after, window, moved)
        h.mod("Right")
        window.check(locate(h.shot("E7-return")))
    return f"window +200 px, measured star shifts {peaks} px, arrow key returned"


def grab(h, delta, resize, name):
    right, bottom = visible(h).corner()
    h.move(right - 24, bottom - 24)
    h.x("keydown", "Super_L")
    if resize:
        h.x("keydown", "Shift_L")
    h.x("mousedown", 1)
    # Sample in-flight motion, before a button release can snap the window.
    for dx, dy in [(delta[0] // 2, delta[1] // 2), delta]:
        h.move(right - 24 + dx, bottom - 24 + dy)
        target = (right + dx, bottom + dy)
        wait(lambda: visible(h).corner() == target, f"grab missed {target}", 2)
    h.screen().save(FRAMES / (name + ".png"))
    h.x("mouseup", 1)
    if resize:
        h.x("keyup", "Shift_L")
    h.x("keyup", "Super_L")


def e8():
    for z, button in ((1, None), (0.5, 5), (2, 4)):
        name = f"E8-{z}x"
        with session("E8", CONFIG) as h:
            original = board(h)
            right, bottom = original.corner()
            anchor = (right - 44, bottom - 44)
            if button:
                h.wheel(button, anchor)
            view = locate(h.shot(name + "-before"))
            require(view.corner() == original.zoom(anchor, z).corner(), "wrong zoom for grab")
            grab(h, (40, 24), False, name + "-drag")
            grab(h, (48, 32), True, name + "-resize")
            if button:
                h.wheel(9 - button, anchor)
            # Undo only the camera transform. This also exposes the far corner at 2x.
            expected = original.shift(round(40 / z), round(24 / z))
            expected = expected._replace(w=original.w + round(48 / z),
                                         h=original.h + round(32 / z))
            expected.check(locate(h.shot(name + "-result")))
    return "drag and resize tracked the pointer during each grab at 1x, 0.5x and 2x"


def e9():
    config = CONFIG.replace(argv("python", PROBE, "board"),
                            argv("env", "WAYLAND_DEBUG=client", "python", PROBE, "board"))
    for z, button in ((1, None), (0.5, 5), (2, 4)):
        with session("E9", config) as h:
            window = board(h)
            original = visible(h, TARGET)
            anchor = window.point(140, 120)
            if button:
                h.wheel(button, anchor)
            name = f"E9-{z}x"
            target = locate(h.shot(name + "-before"), TARGET)
            original.zoom(anchor, z).check(target, 2)
            h.click(3, target.point(28, 20, z))
            menu = visible(h, MENU)
            require(".get_popup(" in read(h.log), "GTK did not open an xdg_popup")
            Box(target.x, target.y + target.h, round(152 * z), round(52 * z)).check(menu, 2)
            h.screen().save(FRAMES / (name + ".png"))
            h.move(*menu.point(12, 12, z))
            # GTK suppresses accidental activation immediately after the menu opens.
            time.sleep(0.7)
            h.move(*menu.point(42, 24, z))
            h.x("mousedown", 1, "sleep", 0.05, "mouseup", 1)
            h.expect("board.selection", "yes")
            wait(lambda: locate(h.screen(), MENU) is None, "popup remained after selection")
    return "GTK xdg_popup anchored, sized and selectable at 1x, 0.5x and 2x"


def e10():
    with session("E10", CONFIG) as h:
        first = board(h)
        h.mod("a")
        visible(h, ALT)
        h.shot("E10-two")
        h.click(1, first.point(14, 14))
        h.shot("E10-focused")
        h.mod("q")
        h.expect("board.closed", "yes")
        after = h.shot("E10")
        require(not locate(after) and locate(after, ALT), "wrong window survived close")
        h.mod("Shift_L+Escape")
        wait(lambda: h.proc.poll() is not None, "quit control did not stop Kibernon", 4)
        require(h.proc.returncode == 0, "unclean compositor exit")
    return "selected the lower window, closed only it, then quit with status 0"


def e11():
    with session("E11", CONFIG) as h:
        original = board(h)
        center = original.point(original.w // 2, original.h // 2)
        half = original.zoom(center, 0.5)
        h.wheel(5, center)
        half.check(locate(h.shot("E11-old")))
        h.wheel(4, center)
        updated = CONFIG.replace("Super+WheelDown", "Super+J")
        h.reload(updated)
        h.wheel(5, center)
        original.check(locate(h.shot("E11-disabled")))
        h.move(*center)
        h.mod("j")
        half.check(locate(h.shot("E11-new")))
        # A malformed script, invalid action, omitted engine and unbounded
        # computation must leave the same live binding in place.
        bad = [
            ('local k = kibernon\nk.engine("floating")\nerror("edit failed")', 3),
            ('kibernon.engine("floating")\nkibernon.bind("F1", "zoom", -1)', 2),
            ('kibernon.layouts({"us"})', 1),
            ('kibernon.engine("floating")\nwhile true do end', 2),
        ]
        for i, (text, line) in enumerate(bad):
            start = len(read(h.log))
            h.config.write_text(text)
            diagnostic = f"{h.config}:{line}:"
            wait(lambda: diagnostic in read(h.log)[start:], f"missing {diagnostic}")
            h.wheel(4, center)
            original.check(locate(h.shot(f"E11-{i}-restore")))
            h.move(*center)
            h.mod("j")
            half.check(locate(h.shot(f"E11-{i}-retained")))
            require(h.proc.poll() is None, "process exited during config reload")
        # Recover from the last invalid edit. A looping binding should lose
        # its pending quit and leave the next callback usable.
        recovered = """local k = kibernon
k.engine("floating")
k.bind("F5", function() k.quit() while true do end end)
k.bind("F6", function() k.zoom(2) k.move(37, -21) end)
"""
        start = len(read(h.log))
        h.config.write_text(recovered)
        wait(lambda: "Reloaded" in read(h.log)[start:], "valid edit after error was ignored")
        h.wheel(4, center)
        half.check(locate(h.shot("E11-unbound")))
        h.key("F5")
        wait(lambda: f"{h.config}:3:" in read(h.log)[start:], "looping callback did not time out")
        h.move(*center)
        h.key("F6")
        original.shift(-37, 21).check(locate(h.shot("E11-recovered")))
    return "rebound zoom, rejected 4 bad edits, recovered and interrupted a looping callback"


def e12():
    config = CONFIG + """
k.bind("Super+Right", "move", 10000000, 0)
k.bind("Super+Left", "move", -9999917, 0)
k.bind("Super+Up", "move", 1, -1)
k.bind("Super+Down", "move", -1, 1)
"""
    with session("E12", config) as h:
        h.mod("a")
        origin = visible(h, ALT)
        h.mod("Right")
        require(not locate(h.shot("E12-away"), ALT), "origin window did not leave the output")
        window = board(h)
        target = visible(h, TARGET)
        anchor = window.point(140, 120)
        h.wheel(4, anchor)
        first = h.shot("E12-a")
        expected = target.zoom(anchor, 2)
        expected.check(locate(first, TARGET), 2)
        # A single output pixel now spans half a world pixel. Rounding world
        # coordinates to f32 at ten million loses precisely this displacement.
        h.mod("Up")
        moved = h.shot("E12-step")
        locate(first, TARGET).shift(-1, 1).check(locate(moved, TARGET))
        h.mod("Down")
        second = h.shot("E12-b")
        require(first.tobytes() == second.tobytes(), "round trip changed output pixels")
        h.wheel(5, anchor)
        h.mod("Left")
        back = h.shot("E12-return")
        origin.shift(-83, 0).check(locate(back, ALT))
        require(not locate(back), "distant window remained at the origin")
    return "10,000,000 px out, half-pixel world step, identical frames after return"


def e13():
    config = CONFIG + f"""
k.bind("Super+P", "spawn", {argv("python", PROBE, "pixels")})
k.bind("Super+Right", "move", 73.375, -38.625)
"""
    with session("E13", config) as h:
        h.mod("p")
        box = visible(h)
        h.mod("Right")
        frame = h.shot("E13")
        moved = locate(frame)
        box.shift(-73, 39).check(moved, 1)
        with Image.open(h.dir / "sent.png") as source:
            source = source.convert("RGB")
        source.save(FRAMES / "E13-source.png")
        captured = frame.crop(moved.crop())
        require(captured.size == source.size, "window dimensions changed")
        different = int(np.any(np.asarray(captured) != np.asarray(source), axis=2).sum())
        require(not different, f"{different} window pixels differ from the client image")
    return f"all {source.width * source.height:,} client pixels equal at 1x after fractional pan"


def e14():
    config = f"""local k = kibernon
k.engine("floating")
k.layouts({{"ru","us"}})
k.bind("F9", "layout")
k.autostart({{{TERMINAL}}})
"""
    with session("E14", config) as h:
        terminal(h, "E14", ["z", "F9", "z", "F9", "z"], "яzя")
    return "autostarted foot, F9 switched ru → us → ru"


def frame_intervals(log, minimum=25, skip=5):
    """Pair wl_surface.frame requests with their actual server callback times."""
    requests = {}
    samples = {}
    pattern = r"wl_surface#(\d+)\.frame\(new id wl_callback#(\d+)|wl_callback#(\d+)\.done\((\d+)"
    for surface, callback, done, stamp in re.findall(pattern, log):
        if callback:
            requests[callback] = surface
        elif done in requests:
            samples.setdefault(requests.pop(done), []).append(int(stamp))
    # Skip startup and count only regularly redrawn surfaces, excluding the cursor.
    intervals = [np.diff(times[skip:]) for times in samples.values() if len(times) >= minimum]
    require(len(intervals) == 30, f"only {len(intervals)} repainting surfaces")
    require(all(np.all(dt >= 0) and dt.sum() > 0 for dt in intervals),
            "frame timestamps stopped advancing or ran backwards")
    return np.concatenate(intervals)


LOAD_CONFIG = CONFIG + f"""
k.bind("Super+L", "spawn", {argv("python", PROBE, "load")})
k.bind("Super+Right", "move", 760, 0)
k.bind("Super+Left", "move", -3800, 520)
k.bind("Super+End", "move", -1810, -960)
"""


def open_load(h, name):
    h.mod("l")
    for i in range(30):
        if i:
            # Each new window is near the current camera. Move to a new
            # patch of space, continuing on the next row every six opens.
            h.mod("Right" if i % 6 else "Left")
            h.key("n")
        h.expect("load.count", str(i + 1))
        native = visible(h, (20 + 7 * i, 88, 176))
    h.mod("End")
    h.wheel(5, (640, 400))
    h.wheel(5, (640, 400))
    image = h.shot(name)
    bounds = [locate(image, (20 + 7 * i, 88, 176)) for i in range(30)]
    require(all(box and abs(box.w - native.w / 4) <= 1 and abs(box.h - native.h / 4) <= 1
                for box in bounds), "not all thirty windows are fully visible at 0.25x")
    return image, bounds


def e15():
    with session("E15", LOAD_CONFIG) as h:
        image, bounds = open_load(h, "E15")
        trace = h.dir / "callbacks.log"
        start = trace.stat().st_size
        h.key("space")
        ticks = wait(lambda: h.marker("load.repaints"), "too few frames to measure", 45)
        repaint = h.shot("E15-repaint")
        for box in bounds:
            center = box.point(box.w // 2, box.h // 2)
            require(image.getpixel(center) != repaint.getpixel(center),
                    "client repaint did not reach the host")
        intervals = frame_intervals(read(trace)[start:])
        median, p95 = np.percentile(intervals, (50, 95))
        # The client clock is independent of the server's millisecond stamps.
        tick_ms = np.diff(np.array(ticks.splitlines(), dtype=np.int64)[5:]) / 1e6
        require(len(tick_ms) == 94 and np.all(tick_ms > 0), "incomplete client timing sample")
        return (f"30 visible GTK windows at 0.25x, {median:g} ms median frame interval, "
                f"{p95:g} ms p95 over {len(intervals)} Wayland callback intervals, "
                f"{np.median(tick_ms):.1f} ms median by the client clock")


def experiment(name):
    if name.startswith("E"):
        return globals()[name.lower()]()
    if name in ("F2", "F3", "F4", "F14"):
        import activation as tests
    elif name in ("F5", "F13"):
        import apps as tests
    else:
        import movement as tests
    return getattr(tests, name.lower())()


def main():
    earlier = [f"E{i}" for i in range(1, 16)]
    cases = earlier + [f"F{i}" for i in range(1, 16)]
    names = sys.argv[1:] or os.environ.get("KIBERNON_CHECKS", "").replace(",", " ").split() or cases
    if not set(names).issubset(cases):
        sys.exit("Expected experiment names, for example E4 F3")
    if "F1" in names:
        # Always run the complete regression suite first, exactly once.
        names = earlier + ["F1"] + [n for n in names if n not in earlier and n != "F1"]
    FRAMES.mkdir(parents=True, exist_ok=True)
    failed = []
    for name in names:
        try:
            if name == "F1":
                require(not failed, "failed regressions " + ", ".join(failed))
                detail = "E1–E15 passed including the release build and Rust tests"
            else:
                detail = experiment(name)
            print(f"PASS {name} {detail}", flush=True)
        except Exception as error:
            failed.append(name)
            message = " ".join(str(error).split()) or type(error).__name__
            print(f"FAIL {name} {message}", flush=True)
            with (OUT / f"{name}.log").open("a") as log:
                traceback.print_exc(file=log)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
