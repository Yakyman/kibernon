"""Check expansion and return through the host display and native clients."""

import re
import signal
import time

import numpy as np
from PIL import Image

from activation import at_pixel, check_border
from apps import check_emacs_geometry
from browser_motion import browser_motion
from check import CONFIG, LOAD_CONFIG, PROBE, argv, board, click_target, frame_intervals, grab, open_load
from continuity import SECONDS, continuity, outline
from host import FRAMES, OUT, ROOT, read, require, session, wait
from kitty_motion import kitty_motion, kitty_return
from sampling import sampling
from stages import stages
from vision import ALT, BOARD, EDGE, FOOT, MENU, TARGET, Box, locate, visible


FULL = Box(0, 0, 1280, 800)
ACTIONS = """
k.bind("Super+F", "expand")
k.bind("Super+Shift+F", "restore")
"""
MOVEMENT = CONFIG + ACTIONS + """
k.activation("pointer")
k.border("#42dcff", 3)
k.bind("Super+Right", "move", -83.375, 17.625)
"""
TRACED = MOVEMENT.replace(argv("python", PROBE, "board"),
                          argv("env", "WAYLAND_DEBUG=client", "python", PROBE, "board"))


def reach(h, expected, color=BOARD):
    def sample():
        image = h.screen()
        return image if locate(image, color) == expected else None

    return wait(sample, f"window {color} did not reach {expected}")


def expanded(h):
    previous = None

    def sample():
        nonlocal previous
        image = h.screen()
        # A zoomed-in client can already cover the output before expansion.
        # The widgets can reach their native bounds before the last blend.
        # Require the whole picture to agree across separate polls.
        if image == previous:
            return image
        if (locate(image, TARGET) == Box(80, 76, 72, 48) and
                locate(image, EDGE) == Box(1176, 712, 56, 40)):
            previous = image
        else:
            previous = None

    h.expect("board.size", "1280 800")
    frame = wait(sample, "expanded widgets did not settle at their native positions")
    FULL.check(locate(frame))
    require(not h.marker("board.fullscreen"), "GTK entered fullscreen mode")
    return frame


def reposition(h, original, z, name, color=BOARD):
    anchor = (420, 280)
    if z != 1:
        h.wheel(4 if z > 1 else 5, anchor)
    h.mod("Right")
    view = original.zoom(anchor, z).shift(83, -18)
    clipped = Box(view.x, view.y, min(view.w, FULL.w - view.x), min(view.h, FULL.h - view.y))
    image = h.shot(name + "-before")
    clipped.check(locate(image, color), 2)
    return image


def check_pixels(h, name):
    h.expect("pixels.size", "1280 800")
    reach(h, FULL)
    with Image.open(h.dir / "sent.png") as sent:
        source = sent.convert("RGB")
    require(source.size == (FULL.w, FULL.h), f"client drew {source.size}")
    source.save(FRAMES / (name + "-source.png"))
    # The host composites its own pointer. Compare the unobstructed half of
    # each capture to cover every pixel, including all four corners.
    left = h.shot(name + "-pointer-left")
    h.move(1250, 750)
    time.sleep(0.1)
    right = h.screen()
    right.save(FRAMES / (name + "-pointer-right.png"))
    different = 0
    for shot, region in [(left, (640, 0, 1280, 800)), (right, (0, 0, 640, 800))]:
        delta = np.asarray(shot.crop(region)) != np.asarray(source.crop(region))
        different += int(np.any(delta, axis=2).sum())
    require(not different, f"{different} expanded pixels differ from client")
    require(not h.marker("pixels.fullscreen"), "pixel client entered fullscreen mode")


def check_widgets(h, name):
    image = expanded(h)
    target = locate(image, TARGET)
    click_target(h, target, 1)
    h.click(1, locate(image, EDGE).point(18, 20))
    x, y = map(float, h.expect("board.edge").split())
    require(abs(x - 18) <= 1 and abs(y - 20) <= 1, "missed far corner of expanded window")
    h.click(1, target.point(138, 20))
    h.key("x")
    h.key("y")
    h.expect("board.entry", "xy")
    h.click(5, target.point(42, 120))
    wait(lambda: float(h.marker("board.offset") or 0) > 0, "expanded scroll area did not move")
    frame = h.shot(name)
    require(frame.getpixel(target.point(10, 34)) == (255, 255, 255), "missing click mark")
    h.click(3, target.point(28, 20))
    menu = visible(h, MENU)
    require(".get_popup(" in read(h.log), "GTK menu is not an xdg_popup")
    Box(target.x, target.y + target.h, 152, 52).check(menu, 2)
    h.screen().save(FRAMES / (name + "-menu.png"))
    h.move(*menu.point(12, 12))
    time.sleep(0.7)
    h.click(1, menu.point(42, 24))
    h.expect("board.selection", "yes")


def f6():
    check_emacs_geometry()
    config = TRACED + f'k.bind("Super+P", "spawn", {argv("python", PROBE, "pixels")})\n'
    for z in (0.5, 1, 2):
        name = f"F6-{z}x"
        with session("F6", config) as h:
            h.mod("p")
            reposition(h, visible(h), z, name + "-pixels")
            h.mod("f")
            check_pixels(h, name + "-pixels")
        with session("F6", config) as h:
            reposition(h, board(h), z, name + "-gtk")
            h.mod("f")
            check_widgets(h, name + "-gtk")
        with session("F6", config) as h:
            h.mod("Return")
            before = reposition(h, visible(h, FOOT), z, name + "-foot", FOOT)
            small = h.expect("terminal.size")
            h.mod("f")
            reach(h, FULL, FOOT)
            large = h.expect("terminal.size")
            cols, rows = map(int, small.split())
            wide, tall = map(int, large.split())
            require(wide > cols and tall > rows, f"terminal grid {small} -> {large}")
            h.key("a")
            h.key("Return")
            h.expect("terminal.line", "a")
            h.shot(name + "-foot")
            h.mod("Shift_L+f")
            reach(h, locate(before, FOOT), FOOT)
            h.expect("terminal.size", small)
    return (f"0.5x, 1x and 2x after pan, all {FULL.w * FULL.h:,} pixels match, "
            f"foot {cols}x{rows} to {wide}x{tall}, native Emacs buffer, GTK input and popup without fullscreen")


def travel(h, original, outward, name, instant=False):
    start, end = (original, FULL) if outward else (FULL, original)
    previous = start
    samples = []
    begin = time.monotonic()
    # Avoid spending the first few frames waiting for key release.
    h.x("key", "--delay", 0, "Super_L+f" if outward else "Super_L+Shift_L+f")
    while time.monotonic() - begin < 2:
        image = h.screen()
        box = locate(image)
        require(box is not None, "window disappeared during movement")
        if box == previous:
            continue
        small, large = (previous, box) if outward else (box, previous)
        right, bottom = large.corner()
        require(large.x <= small.x and large.y <= small.y and
                right >= small.corner()[0] and bottom >= small.corner()[1],
                f"movement reversed from {previous} to {box}")
        if box == end:
            break
        require(not instant, f"instant movement showed an intermediate frame at {box}")
        samples.append((box, image))
        previous = box
    else:
        raise AssertionError(f"movement stopped at {previous}, wanted {end}")

    elapsed = round((time.monotonic() - begin) * 1000)
    image.save(FRAMES / (name + ".png"))
    if not instant:
        require(len(samples) >= 3, f"only {len(samples)} intermediate states")
        require(200 <= elapsed <= 750, f"default movement took {elapsed} ms")
        # A stall on the first draw can cause a large second step even when
        # all frames are in order. Exclude the largest step from its baseline.
        bounds = [start.crop(), *(box.crop() for box, _ in samples), end.crop()]
        steps = np.abs(np.diff(bounds, axis=0)).max(axis=1)
        typical = np.percentile(np.delete(steps, steps.argmax()), 95)
        ends = steps[[0, 1, -2, -1]]
        with (OUT / "F7-default.txt").open("w" if outward else "a") as log:
            log.write(f"{name} edge steps {steps.tolist()} px, p95 excluding peak {typical:.1f}\n")
        require(ends.max() <= 2 * typical and steps.max() <= 2.5 * typical,
                f"{name} abrupt edge movement, steps {steps.tolist()} px, other p95 {typical:.1f}")
        for i, index in enumerate((0, len(samples) // 2, len(samples) - 1)):
            samples[index][1].save(FRAMES / f"{name}-{i}.png")
        middle, frame = samples[len(samples) // 2]
        check_border(frame, middle, (66, 220, 255), 3)
    return image, len(samples), elapsed


def moving_target(image, native):
    # Both layouts can be visible. Project the live client button and check
    # its green top strip, where the other layout has only background.
    window = outline(image)
    sx, sy = window.w / native.w, window.h / native.h
    button = Box(window.x + round(80 * sx), window.y + round(76 * sy),
                 round(72 * sx), round(48 * sy))
    strip = np.asarray(image.crop(button.crop()), dtype=np.int16)[2:button.h // 5]
    require((strip[:, :, 1] - strip[:, :, 0] > 48).mean() > 0.8,
            f"live button missing at {button}")
    return button


def moving_input(h, original, outward):
    (h.dir / "board.click").unlink(missing_ok=True)
    offset = float(h.marker("board.offset") or 0)
    start = time.monotonic()
    h.mod("f" if outward else "Shift_L+f")
    native = FULL if outward else original
    h.expect("board.size", f"{native.w} {native.h}")
    wait(lambda: 880 < outline(h.screen()).w < 1100, "missed moving window")
    target = moving_target(h.screen(), native)
    h.click(1, target.point(target.w // 2, target.h // 2))
    x, y = map(float, h.expect("board.click").split())
    require(abs(x - 36) < 15 and abs(y - 24) < 12, f"moving click landed at {(x, y)}")
    h.key("t")
    h.expect("board.keys", "t" if outward else "tt")
    target = moving_target(h.screen(), native)
    h.click(5, target.point(target.w // 2, target.h * 2.7))
    wait(lambda: float(h.marker("board.offset") or 0) > offset, "wheel missed moving scroll area")
    target = moving_target(h.screen(), native)
    h.click(3, target.point(target.w // 2, target.h // 2))
    visible(h, MENU)
    moving = h.screen()
    require(locate(moving) not in (None, FULL, original), "input was delayed until after movement")
    target = moving_target(moving, native)
    menu = locate(moving, MENU)
    require(menu and target and abs(menu.x - target.x) <= 3 and abs(menu.y - target.y - target.h) <= 3,
            f"popup {menu} detached from moving button {target}")
    moving.save(FRAMES / ("F7-input.png" if outward else "F7-return-input.png"))
    if not outward:
        restored = reach(h, original)
        Box(original.x + 80, original.y + 124, 152, 52).check(locate(restored, MENU), 2)
        return
    # Miss the remainder of the movement deliberately. A frame-counted
    # animation would need to replay the missing frames after this pause.
    h.proc.send_signal(signal.SIGSTOP)
    try:
        time.sleep(max(0, start + 2.6 - time.monotonic()))
    finally:
        h.proc.send_signal(signal.SIGCONT)
    resumed = time.monotonic()
    final = expanded(h)
    require(time.monotonic() - resumed < 0.35, "movement did not catch up after a pause")
    Box(80, 124, 152, 52).check(locate(final, MENU), 2)


def reverse_movement(before):
    # An early return captures a mixture into a texture instead of drawing
    # it directly to the display. Exercise that path on its very first use.
    with session("F7", MOVEMENT + "k.expand_duration(2400)\n") as h:
        h.mod("b")
        # Reuse the complete initial picture from the ordinary round trip.
        # A first patch of background color does not establish a reference.
        wait(lambda: h.screen() == before, "missing initial picture for reversal")
        h.x("key", "--delay", 0, "Super_L+f")
        wait(lambda: 920 <= outline(h.screen()).w <= 1100, "missed expansion")
        previous = h.screen()
        previous.save(FRAMES / "F7-reverse-start.png")
        turning = outline(previous)
        start = time.monotonic()
        h.x("key", "--delay", 0, "Super_L+Shift_L+f")
        changes = [0]
        while changes[-1] < 0.8:
            image = h.screen()
            elapsed = time.monotonic() - start
            require(elapsed < 1.5, "return stalled")
            if image != previous:
                changes.append(elapsed)
                previous = image
        image.save(FRAMES / "F7-reverse-moving.png")
        gap = max(np.diff(changes))
        require(gap < 0.25, f"first reversal froze for {gap * 1000:.1f} ms")
        require(outline(before).w < outline(image).w < turning.w, "failed to reverse in motion")
        wait(lambda: h.screen() == before, "interrupted expansion failed to return exactly")
        return f"first reversal max gap {gap * 1000:.1f} ms"


def f7():
    config = (ROOT / "config/default.lua").read_text()
    config += f'\nk.bind("F2", "spawn", {argv("python", PROBE, "board")})\n'
    with session("F7", config) as h:
        h.key("F2")
        original = visible(h)
        before = h.shot("F7-start")
        _, outward, up = travel(h, original, True, "F7-expand")
        final = expanded(h)
        _, inward, down = travel(h, original, False, "F7-restore")
        h.expect("board.size", f"{original.w} {original.h}")
        require(h.shot("F7-restored").tobytes() == before.tobytes(), "inexact return")
        h.reload(MOVEMENT + "k.expand_duration(0)\n")
        opened, _, _ = travel(h, original, True, "F7-instant-expand", instant=True)
        require(opened.tobytes() == final.tobytes(), "first instant frame was not final")
        expanded(h)
        restored, _, _ = travel(h, original, False, "F7-instant-restore", instant=True)
        require(restored.tobytes() == before.tobytes(), "first instant return was not final")
        # Give the host time to deliver events before the moving target passes.
        h.reload(MOVEMENT + "k.expand_duration(2400)\n")
        moving_input(h, original, True)
        h.key("Escape")
        wait(lambda: not locate(h.screen(), MENU), "menu failed to close")
        moving_input(h, original, False)
    # A fixed-size client can answer the resize with a new buffer of the
    # same size. An instant switch must still show it across the output.
    fixed = MOVEMENT.replace(argv("python", PROBE, "board"), argv("python", PROBE, "fixed"))
    with session("F7", fixed + "k.expand_duration(0)\n") as h:
        h.mod("b")
        window = visible(h)
        fixed_before = h.shot("F7-fixed")
        travel(h, window, True, "F7-fixed-expand", instant=True)
        h.expect("fixed.size", "720 480")
        restored, _, _ = travel(h, window, False, "F7-fixed-restore", instant=True)
        require(restored == fixed_before, "fixed-size window did not return exactly")
    apps = ", ".join((reverse_movement(before), stages(), kitty_motion(), browser_motion(), sampling()))
    continuity(MOVEMENT)
    return (f"{outward}/{inward} ordered intermediate frames in {up}/{down} ms, "
            "instant frames match, input and popup both ways, caught up after a pause, "
            f"smooth outline and content in 12 GTK and foot runs at {SECONDS} s "
            f"with early, halfway and post-motion redraws, {apps}")


def f8():
    # Use an independent, instant expansion as the reference at every zoom.
    with session("F8", MOVEMENT + "k.expand_duration(0)\n") as h:
        board(h)
        h.mod("f")
        native_frame = expanded(h)
        native_frame.save(FRAMES / "F8-native.png")

    for z in (0.5, 1, 2):
        name = f"F8-{z}x"
        with session("F8", MOVEMENT) as h:
            first = board(h)
            grab(h, (-40, 16), False, name + "-drag")
            grab(h, (-216, -124), True, name + "-resize")
            native = first.shift(-40, 16)._replace(w=first.w - 216, h=first.h - 124)
            native.check(visible(h))
            before = reposition(h, native, z, name)
            h.mod("f")
            expanded(h)
            wait(lambda: h.screen() == native_frame, f"{name} did not reach the native picture")
            require(h.shot(name + "-reference") == native_frame, f"{name} unstable expansion")
            h.mod("Right")
            h.wheel(4, (510, 321))
            for button, mods in ((3, "Super_L"), (1, "Super_L"), (1, "Super_L+Shift_L")):
                h.move(640, 400)
                h.x("keydown", mods, "mousedown", button)
                h.move(689, 435)
                h.x("mouseup", button, "keyup", mods)
            require(h.shot(name + "-expanded") == native_frame,
                    f"{name} camera or window controls changed the expanded view")
            h.mod("Shift_L+f")
            h.expect("board.size", f"{native.w} {native.h}")
            reach(h, locate(before))
            wait(lambda: h.screen() == before, f"{name} did not restore the original view")
            after = h.shot(name + "-restored")
            require(before == after, f"{name} view changed again after return")
    return ("identical whole frames and native sizes at 0.5x, 1x and 2x after camera and grab controls, "
            + kitty_return())


def f9():
    with session("F9", MOVEMENT) as h:
        window = board(h)
        h.mod("a")
        other = visible(h, ALT)
        h.move(*window.point(14, 14))
        overlap = (600, 500)
        require(h.screen().getpixel(overlap) == ALT, "expected overlapping windows")
        h.mod("f")
        require(locate(expanded(h), ALT) is None, "expansion did not raise the lower window")
        # This point will be inside the other window after the return. Do
        # not move the pointer again until the second return has finished.
        x, y = other.point(other.w - 14, other.h - 14)
        h.move(x, y)
        h.mod("Shift_L+f")
        reach(h, window)
        image = at_pixel(h, overlap, ALT)
        image.save(FRAMES / "F9-restored.png")
        require(image.getpixel((x - 6, y)) == ALT, "pointer did not end over the other window")
        h.key("r")
        h.expect("board.keys", "r")
        h.mod("f")
        expanded(h).save(FRAMES / "F9-reopened.png")
        h.mod("Shift_L+f")
        reach(h, window)
        h.move(x + 4, y)
        h.key("s")
        h.expect("alt.keys", "s")
        h.expect("board.keys", "r")
    return "returned window kept typing and expanded again, pointer motion then switched windows"


def expand_with_dialog():
    with session("F10", TRACED) as h:
        parent = board(h)
        h.key("F3")
        color = (176, 98, 224)
        dialog = visible(h, color)
        h.mod("a")
        other = visible(h, ALT)
        overlap = other.point(20, 20)
        h.move(*parent.point(14, 14))
        at_pixel(h, (parent.x - 1, parent.y + 10), (66, 220, 255))
        before = h.shot("F10-group-before")
        require(before.getpixel(overlap) == ALT, "missing overlap over the dialog")
        h.mod("f")
        image = expanded(h)
        require(locate(image, ALT) is None, "another client remained over the expanded parent")
        dialog.check(locate(image, color))
        image.save(FRAMES / "F10-group-expanded.png")
        h.mod("Shift_L+f")
        reach(h, parent)
        after = h.shot("F10-group-restored")
        require(after.tobytes() == before.tobytes(), "dialog stacking changed on return")
        h.click(1, parent.point(12, 12))
        at_pixel(h, overlap, color)
        h.move(*dialog.point(12, 12))
        h.mod("q")
        wait(lambda: locate(h.screen(), color) is None, "dialog failed to close")
        at_pixel(h, other.point(480, 300), BOARD).save(FRAMES / "F10-group-raised.png")


def f10():
    with session("F10", TRACED) as h:
        board(h)
        target = visible(h, TARGET)
        anchor = (390, 260)
        for _ in range(3):
            h.wheel(4, anchor)
        zoomed = h.shot("F10-8x")
        target.zoom(anchor, 8).check(locate(zoomed, TARGET), 8)
        h.mod("f")
        expanded(h)
        h.click(3, (108, 96))
        visible(h, MENU)
        h.screen().save(FRAMES / "F10-menu.png")
        h.mod("a")
        above = visible(h, ALT)
        require((above.w, above.h) == tuple(map(int, h.expect("alt.size").split())),
                "new window clipped or scaled")
        h.key("u")
        h.expect("alt.keys", "u")
        image = h.screen()
        require(locate(image, MENU) is None, "menu stayed open over the new client")
        FULL.check(locate(image))
        image.save(FRAMES / "F10-new.png")
        h.mod("f")
        h.key("v")
        h.expect("alt.keys", "uv")
        above.check(locate(h.screen(), ALT))
        h.mod("q")
        h.expect("alt.closed", "yes")
        wait(lambda: locate(h.screen(), ALT) is None, "new window did not close")
        expanded(h)
        h.key("F3")
        dialog = visible(h, (176, 98, 224))
        require(dialog.w >= 240 and dialog.h == 80, "dialog clipped or scaled")
        require(re.search(r"xdg_toplevel#\d+\.set_parent\(xdg_toplevel#\d+\)", read(h.log)),
                "dialog has no xdg_toplevel parent")
        h.key("d")
        h.expect("board.dialog", "d")
        image = h.shot("F10-dialog")
        FULL.check(locate(image))
        dialog.check(locate(image, (176, 98, 224)))
        h.click(1, (30, 730))
        dialog.check(locate(h.shot("F10-parent-click"), (176, 98, 224)))
        h.move(*dialog.point(14, 14))
        h.key("e")
        h.expect("board.dialog", "de")
    expand_with_dialog()
    return "8x view, new client took keys from open menu, transient stayed above its parent at 1:1"


def f11():
    config = MOVEMENT.replace('"pointer"', '"click"')
    with session("F11", config) as h:
        sky = h.shot("F11-start")
        h.mod("f")
        require(h.shot("F11-empty").tobytes() == sky.tobytes(), "expanded without a window")
        h.mod("a")
        area = reposition(h, visible(h, ALT), 0.5, "F11", ALT)
        h.click(1, (20, 20))
        inactive = h.shot("F11-inactive")
        require(inactive.tobytes() != area.tobytes(), "sky click did not clear activation")
        h.mod("f")
        require(h.shot("F11-no-active").tobytes() == inactive.tobytes(), "expanded inactive window")
        h.click(1, locate(area, ALT).point(20, 20))
        h.mod("Shift_L+f")
        require(h.shot("F11-no-return").tobytes() == area.tobytes(), "unexpected restore")
        h.mod("b")
        visible(h)
        h.mod("f")
        full = expanded(h)
        h.mod("Right")
        h.reload(config + 'k.bind("F8", "close")\n')
        require(h.shot("F11-reloaded").tobytes() == full.tobytes(), "reload lost expanded view")
        start = len(read(h.log))
        bad = config + 'k.bind("F8", "quit")\nk.expand_duration(-1)\n'
        h.config.write_text(bad)
        diagnostic = f"{h.config}:{len(bad.splitlines())}:"
        wait(lambda: diagnostic in read(h.log)[start:], f"missing {diagnostic}")
        require(h.shot("F11-invalid").tobytes() == full.tobytes(), "invalid edit changed view")
        h.key("F8")
        h.expect("board.closed", "yes")
        reach(h, locate(area, ALT), ALT)
        require(h.shot("F11-closed").tobytes() == area.tobytes(), "closing changed saved view")
        h.key("t")
        h.expect("alt.keys", "t")
    return "no-op controls, valid and invalid reload during expansion, close restored the view"


def f12():
    with session("F12", MOVEMENT) as h:
        window = board(h)
        still = h.shot("F12-start")

        def returned(name):
            # Reaching the original bounds can precede the last blended
            # picture. Require the original frame and check it stays put.
            wait(lambda: h.screen() == still, "did not restore the floating picture")
            require(h.shot(name) == still, "restored frame changed again")

        h.mod("f")
        expanded(h).save(FRAMES / "F12-old.png")
        h.mod("Shift_L+f")
        returned("F12-original-return")
        changed = MOVEMENT.replace(ACTIONS, """
k.bind("F8", function() k.expand() end)
k.bind("F9", function() k.restore() end)
k.bind("Ctrl+WheelUp", "expand")
k.bind("Ctrl+MouseMiddle", "restore")
""")
        h.reload(changed)
        h.mod("f")
        window.check(locate(h.shot("F12-disabled")))
        h.key("F8")
        expanded(h).save(FRAMES / "F12-new.png")
        h.key("F9")
        returned("F12-callback-return")
        h.x("keydown", "Control_L", "click", 4, "keyup", "Control_L")
        expanded(h).save(FRAMES / "F12-wheel.png")
        h.x("keydown", "Control_L", "click", 2, "keyup", "Control_L")
        returned("F12-button-return")
    return "rebound expand and restore live to callbacks, wheel and button, old key inactive"


def f15():
    # Use a longer movement so even a slow host provides enough intervals.
    with session("F15", LOAD_CONFIG + ACTIONS + "k.expand_duration(2400)\n") as h:
        before, bounds = open_load(h, "F15-start")
        last = bounds[-1]
        color = (20 + 7 * 29, 88, 176)
        center = last.point(last.w // 2, last.h // 2)
        trace = h.dir / "callbacks.log"
        h.key("space")
        wait(lambda: h.screen().getpixel(center) != before.getpixel(center), "no client repaint")
        h.mod("f")
        stamps = []
        middle = None
        previous = last
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            image = h.screen()
            box = locate(image, color)
            require(box is not None, "expanding window disappeared under load")
            if box == FULL:
                break
            if box != previous:
                stamps.append((time.monotonic(), trace.stat().st_size))
                previous = box
                if middle is None and box.w >= 640:
                    middle = image
        else:
            raise AssertionError("did not finish expanding under load")
        require(len(stamps) >= 3 and middle is not None, "no expansion to measure under load")
        middle.save(FRAMES / "F15-moving.png")
        image.save(FRAMES / "F15.png")
        # Only parse callbacks between the first and last observed intermediate
        # frames. Measure visible geometry changes independently on the host.
        log = trace.read_bytes()[stamps[0][1]:stamps[-1][1]]
        intervals = frame_intervals(log.decode(errors="replace"), minimum=3, skip=0)
        host = np.diff([t for t, _ in stamps]) * 1000
        median, p95 = np.percentile(host, (50, 95))
    return (f"30 windows, 2400 ms expansion, {median:.1f} ms median, {p95:.1f} ms p95 "
            f"over {len(host)} visible frame intervals, {np.median(intervals):g} ms median "
            f"over {len(intervals)} Wayland callback intervals")
