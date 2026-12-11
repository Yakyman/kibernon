"""Black-box checks. No compositor code is imported or linked into these tests."""

from pathlib import Path
import json
import os
import re
import subprocess
import sys
import traceback

import numpy as np
from PIL import Image

from host import BIN, FRAMES, HOST_NAME, OUT, ROOT, read, require, session, wait
from vision import ALT, BOARD, FOOT, MENU, PHOTO, TARGET, Box, locate, parallax, stars, visible, zoomed_stars


def argv(*args):
    return "{" + ", ".join(json.dumps(str(arg)) for arg in args) + "}"


PROBE = Path(__file__).with_name("probe.py").resolve()
TERMINAL = argv("foot", "-c", "/dev/null", "-o", "colors-dark.background=131c39",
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


def e1():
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
    with session("E2", None) as h:
        require("default" in read(h.log).lower(), "no default config notice")
        image = h.shot("E2")
        points = stars(image)
        require(np.mean(np.asarray(image).max(axis=2) == 0) > 0.94, "sky is not black")
        for x in (True, False):
            for y in (True, False):
                quadrant = ((points[:, 0] < 640) == x) & ((points[:, 1] < 400) == y)
                require(quadrant.sum() > 40, "too few stars in one quadrant")
        return f"embedded config, black sky, {len(points)} bright peaks"


def e3():
    cases = [
        ('kibernon.layouts({"us"})', 1, "missing engine"),
        ('-- invalid\nkibernon.engine("absent")', 2, "engine"),
    ]
    with session("E3") as h:
        for text, line, reason in cases:
            h.config.write_text(text)
            offset = h.log.stat().st_size
            proc = h.spawn(BIN, "--config", h.config)
            require(proc.wait(timeout=4) > 0, "invalid config accepted or process crashed")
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
        click_target(h, visible(h, TARGET), 1)
        h.shot("E5-click")
        h.mod("Return")
        terminal(h, "E5", ["a", "b", "Menu", "f"], "abа")
    return "GTK click (10,34), terminal echoed Latin ab and Cyrillic а after Menu"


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


def main():
    names = sys.argv[1:] or os.environ.get("KIBERNON_CHECKS", "").replace(",", " ").split()
    cases = {f"E{i}": globals()[f"e{i}"] for i in range(1, 8)}
    if names and not set(names).issubset(cases):
        sys.exit("Expected experiment names, for example E4 E9")
    FRAMES.mkdir(parents=True, exist_ok=True)
    failed = False
    for name in names or cases:
        try:
            detail = cases[name]()
            print(f"PASS {name} {detail}", flush=True)
        except Exception as error:
            failed = True
            message = " ".join(str(error).split()) or type(error).__name__
            print(f"FAIL {name} {message}", flush=True)
            with (OUT / f"{name}.log").open("a") as log:
                traceback.print_exc(file=log)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
