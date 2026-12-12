"""Observe terminal reflow independently of the size of its Wayland buffer."""

from functools import cache
import os
import signal
import time

import numpy as np
from PIL import ImageChops

from check import PROBE
from continuity import outline, picture, rms
from host import FRAMES, OUT, ROOT, require, session, wait
from vision import Box, peak_ratio, register


CONFIG = (ROOT / "config/default.lua").read_text()
SMALL = Box(280, 160, 720, 480)
LARGE = Box(0, 0, 1280, 800)
STAR = 240


class Native:
    """A complete reference picture, with both cursor phases if blinking."""

    def __init__(self, frame, h=None):
        self.frame = frame
        self.bounds = outline(frame)
        self.other = None
        self.cell = None
        if h is not None:
            def changed():
                image = h.screen()
                if image != frame:
                    return image

            self.other = wait(changed, "no blinking cursor in the native picture", 2)
            diff = ImageChops.difference(frame, self.other)
            x, y, right, bottom = diff.getbbox()
            b = self.bounds
            require(b.x <= x < right <= b.x + b.w and b.y <= y < bottom <= b.y + b.h
                    and right - x <= 16 and bottom - y <= 32 and diff.getextrema()[0][1] > 100,
                    f"expected just a cursor blink at rest: {diff.getbbox()}")
            self.cell = ((x - b.x) / b.w, (y - b.y) / b.h,
                         (right - b.x) / b.w, (bottom - b.y) / b.h)

    def matches(self, image):
        return image == self.frame or image == self.other


def without_cursor(grid, start, target):
    # Omit just the observed cells and one filter sample around each.
    # The unmodified endpoint frames must still match in full.
    rows, cols = grid.shape[:2]
    for ref in (start, target):
        if ref.cell:
            x, y, right, bottom = ref.cell
            grid[max(0, int(y * rows) - 1):int(bottom * rows) + 2,
                 max(0, int(x * cols) - 1):int(right * cols) + 2] = 0
    return grid


def check_sky(gray):
    # The terminal's default ink is dimmer than the brightest stars.
    require(gray.getextrema()[1] < STAR, "bright sky visible through kitty")


def launch(h, lines=40, *, steady=False):
    # Each line wraps on the small grid and fits on a single row on the large
    # grid. Leave kitty's resize debounce at its default.
    words = "spring summer autumn winter morning evening sunset sunrise forest ocean valley mountain".split()
    text = "\n".join(f"{i:02} " + " ".join(words[(k + 5 * i) % len(words)] for k in range(16))
                     for i in range(lines))
    (h.dir / "lines").write_text(text + "\n\n")
    socket = next(p.name for p in h.dir.glob("wayland-*") if p.is_socket())
    h.move(1279, 799)
    if not steady:
        wait(lambda: sum(h.screen().crop(SMALL.crop()).getchannel("R").histogram()[STAR:]) > 20,
             "no bright stars behind the terminal")
    # Only the exact whole-view comparison needs a stationary cursor.
    options = ("-o", "cursor_blink_interval=0", "-o", "font_size=11") if steady else ()
    client = h.spawn("kitty", *options,
                     "sh", "-c", 'cat "$HOME/lines"; exec python "$1" terminal', "sh", PROBE,
                     env=h.env | {"WAYLAND_DISPLAY": socket})
    require(steady or client.args[1] == "sh", "expected kitty without option overrides")
    size = h.expect("terminal.size")
    wait(lambda: outline(h.screen()) == SMALL, "kitty did not open at the floating size")
    time.sleep(0.3)
    return client, size


def drag(h, start, end, resize=False):
    mods = "Super_L+Shift_L" if resize else "Super_L"
    h.move(*start)
    h.x("keydown", mods, "mousedown", 1)
    h.move(*end)
    h.x("mouseup", 1, "keyup", mods)
    h.move(1279, 799)


@cache
def ordinary_resize(steady=False):
    # A full scrollback can change which row is at the top when kitty
    # rewraps. Obtain its own native pictures without using either action.
    with session("F8" if steady else "F7", CONFIG) as h:
        def still():
            return Native(h.screen(), None if steady else h)

        _, small = launch(h, steady=steady)
        before = still()
        drag(h, (560, 320), (280, 160))
        drag(h, (660, 420), (1220, 740), resize=True)
        wait(lambda: h.marker("terminal.size") != small, "kitty grid did not grow on ordinary resize")
        large = h.expect("terminal.size")
        require(all(a < b for a, b in zip(map(int, small.split()), map(int, large.split()))),
                f"unexpected grid change from {small} to {large}")
        time.sleep(0.2)
        expanded = still()
        LARGE.check(expanded.bounds)
        drag(h, (1220, 740), (660, 420), resize=True)
        h.expect("terminal.size", small)
        drag(h, (280, 160), (560, 320))
        time.sleep(0.2)
        restored = still()
        SMALL.check(restored.bounds)
        if not steady:
            for name, ref in (("start", before), ("large", expanded), ("return", restored)):
                ref.frame.save(FRAMES / f"F7-kitty-{name}.png")
                ref.other.save(FRAMES / f"F7-kitty-{name}-blink.png")
        return before, expanded, restored, small, large


def kitty_return():
    before, expanded, restored, small, large = ordinary_resize(steady=True)
    before, expanded, restored = before.frame, expanded.frame, restored.frame
    restored.save(FRAMES / "F8-kitty-resize-control.png")
    for name, lines in (("short", 8), ("scrollback", 40)):
        with session("F8", CONFIG) as h:
            launch(h, lines, steady=True)
            first = h.screen()
            first.save(FRAMES / f"F8-kitty-{name}-before.png")
            if name == "scrollback":
                require(first == before, "kitty did not start at the same scroll position")
            h.mod("f")
            h.expect("terminal.size", large)
            wait(lambda: outline(h.screen()) == LARGE, "kitty failed to expand")
            time.sleep(0.3)
            full = h.screen()
            full.save(FRAMES / f"F8-kitty-{name}-expanded.png")
            if name == "scrollback":
                require(full == expanded, "expanded kitty differed from its native layout")
            h.mod("Shift_L+f")
            h.expect("terminal.size", small)
            wait(lambda: outline(h.screen()) == SMALL, "kitty did not return")
            time.sleep(0.3)
            last = h.screen()
            last.save(FRAMES / f"F8-kitty-{name}-restored.png")
            expected = first if name == "short" else restored
            require(last == expected, f"kitty {name} failed to restore the native frame")
            h.key("x")
            h.key("Return")
            h.expect("terminal.line", "x")
            wait(lambda: h.screen() != last, "kitty output frozen after return")
    return "kitty matched its original frame and its ordinary scrollback resize"


def capture(h, client, key, delay, start, target):
    frames = [(0, h.screen())]
    samples = [0]
    stopped = bool(delay)
    try:
        if stopped:
            client.send_signal(signal.SIGSTOP)
            _, status = os.waitpid(client.pid, os.WUNTRACED)
            require(os.WIFSTOPPED(status), "kitty did not stop")
        begin = time.monotonic()
        h.x("key", "--delay", 0, "Super_L+" + key)
        while samples[-1] < delay + 0.75:
            image = h.screen()
            elapsed = time.monotonic() - begin
            samples.append(elapsed)
            if image != frames[-1][1]:
                frames.append((elapsed, image))
            if stopped and elapsed >= delay:
                client.send_signal(signal.SIGCONT)
                stopped = False
    finally:
        if stopped:
            client.send_signal(signal.SIGCONT)
    require(len(samples) > samples[-1] * 40 and max(np.diff(samples)) < 0.08,
            "sparse captures of kitty")
    # A cursor-only update can precede or follow even an instant resize.
    while len(frames) > 1 and start.matches(frames[1][1]):
        del frames[1]
    while len(frames) > 1 and target.matches(frames[-1][1]) and target.matches(frames[-2][1]):
        frames.pop()
    require(samples[-1] - frames[-1][0] > 0.12, "kitty never settled")
    return frames


def examine(name, frames, delay, start, target, trace, report):
    require(start.matches(frames[0][1]) and target.matches(frames[-1][1]),
            f"{name} did not match native pictures from ordinary resizing")
    old = without_cursor(picture(start.frame, start.bounds), start, target)
    new = without_cursor(picture(target.frame, target.bounds), start, target)
    difference = new - old
    require(rms(old, new) > 10, f"{name} indistinct layouts")
    previous = without_cursor(register(start.frame, start.bounds), start, target)
    residual = np.zeros_like(old)
    steps, weights, errors = [], [], []
    for elapsed, image in frames:
        box = outline(image)
        check_sky(image.crop(box.crop()).getchannel("R"))
        pixels = without_cursor(register(image, box), start, target)
        # Filter away subpixel changes of individual glyphs. Project the
        # remaining change onto the two layouts, and also test the part
        # that projection misses, such as a third, temporary wrapping.
        delta = without_cursor(picture(image, box), start, target) - old
        weight = np.mean(delta * difference) / np.mean(difference ** 2)
        remainder = delta - weight * difference
        steps.append(rms(pixels, previous))
        weights.append(weight)
        errors.append(rms(remainder, residual))
        trace.write(f"{name},{elapsed:.5f},{box.w},{box.h},{steps[-1]:.3f},"
                    f"{weight:.5f},{errors[-1]:.3f}\n")
        previous, residual = pixels, remainder
    trace.flush()
    mid = np.argmin(np.abs(np.array(weights) - 0.5))
    for index, phase in ((mid, "middle"), (np.argmax(errors), "largest-residual-change")):
        frames[index][1].save(FRAMES / f"F7-kitty-{name}-{phase}.png")
    peak = max(errors)
    changes = np.diff(weights)
    steps = [step for step in steps if step > 0]
    n = len(steps)
    require(n >= 6, f"kitty {name} only {n} changed interiors")
    middle = max(steps[n // 4:3 * n // 4])
    ratio = peak_ratio(steps)
    report.write(f"{name} {n} changes, first/middle max/last/peak RGB RMS "
                 f"{steps[0]:.3f}/{middle:.3f}/{steps[-1]:.3f}/{max(steps):.3f}, "
                 f"peak local ratio {ratio:.2f}, weight steps {min(changes):.3f} to "
                 f"{max(changes):.3f}, peak residual change {peak:.3f} RMS\n")
    report.flush()
    require(peak < 2, f"kitty {name} layout jumped by {peak:.2f} RMS outside the blend")
    require(min(changes) > -0.03 and max(changes) < 0.33,
            f"kitty {name} abrupt change of layout weight")
    require(max(steps[0], steps[-1]) <= middle,
            f"kitty {name} endpoint RMS {steps[0]:.2f}/{steps[-1]:.2f} vs {middle:.2f}")
    require(ratio < 3, f"kitty {name} isolated picture jump, ratio {ratio:.2f}")
    require(sum(0.1 < w < 0.9 for w in weights) >= 3, f"kitty {name} too few blended frames")
    if delay:
        held = max(i for i, (t, _) in enumerate(frames) if t <= delay)
        box = outline(frames[held][1])
        require(abs(weights[held]) < 0.05, f"kitty {name} changed before release")
        if delay > 0.32:
            require(box == target.bounds, f"kitty {name} still moving at release")
        else:
            require(SMALL.w < box.w < LARGE.w, f"kitty {name} missed the moving outline")


def kitty_motion():
    before, expanded, restored, small, large = ordinary_resize()
    with (OUT / "F7-kitty.csv").open("w") as trace, (OUT / "F7-kitty.txt").open("w") as report:
        trace.write("case,seconds,width,height,rgb_rms,weight,other_rms\n")
        for timing, delay in (("prompt", 0), ("halfway", 0.16), ("late", 0.72), ("instant", 0)):
            config = CONFIG
            if timing == "instant":
                config = CONFIG.replace("k.expand_duration(320)", "k.expand_duration(0)")
            with session("F7", config) as h:
                client, _ = launch(h)
                for action, key, source, target, size in (
                    ("expand", "f", before, expanded, large),
                    ("restore", "Shift_L+f", expanded, restored, small),
                ):
                    frames = capture(h, client, key, delay, source, target)
                    h.expect("terminal.size", size)
                    name = f"{timing}-{action}"
                    if timing == "instant":
                        # The first buffer with the correct dimensions can still
                        # show the old wrapping. Inspect every changed frame.
                        require(len(frames) > 1, f"kitty {name} never changed")
                        frames[1][1].save(FRAMES / f"F7-kitty-{name}-first.png")
                        report.write(f"{name} changed frames {len(frames) - 1}, "
                                     f"first at {frames[1][0] * 1000:.1f} ms\n")
                        require(len(frames) == 2 and source.matches(frames[0][1])
                                and target.matches(frames[1][1]),
                                f"kitty {name} did not show the native layout in one change")
                    else:
                        examine(name, frames, delay, source, target, trace, report)
    return "default kitty with blinking cursor, prompt, halfway, post-motion and instant reflow"
