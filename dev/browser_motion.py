"""Track a Firefox page and its border across changes in window geometry."""

import time

import numpy as np

from apps import navigate, session_bus
from continuity import rms
from host import FRAMES, OUT, ROOT, require, session, wait
from vision import ALT, Box, peak_ratio, register


SMALL = Box(280, 160, 720, 480)
LARGE = Box(0, 0, 1280, 800)
CONFIG = """
local k = kibernon
k.engine("floating")
k.border("#ff00ff", 4)
k.bind("Ctrl+Super+X", "expand")
k.bind("Ctrl+Super+Z", function() k.restore() end)
"""
NESTED = (ROOT / "config/nested.lua").read_text()
# A resize changes both the line breaks and the background. The two light
# colors make it possible to measure the blend independently of the glyphs.
PAGE = """<!DOCTYPE html><title>Words in a window</title>
<style>
body { background: #fff2db; color: #394149; font: 18px/1.5 sans-serif; overflow: hidden }
@media (min-width: 1000px) { body { background: #d8eefb } }
p { margin: 12px 20px }
</style>
""" + "".join(f"<p><b>{n}.</b> " + "The quick brown fox jumps over the lazy dog. " * (n % 4 + 2)
              for n in range(1, 16))


def launch(h, nested=False, backdrop=False):
    session_bus(h)
    h.env["WAYLAND_DEBUG"] = "client"
    h.start(NESTED if nested else CONFIG)
    small = SMALL
    if backdrop:
        from activation import launch as open_probe
        small = open_probe(h, "alt", ALT).shift(36, 32)
        h.move(640, 400)
    else:
        h.move(1279, 799)
    page = h.dir / "words.html"
    page.write_text(PAGE)
    if nested:
        h.key("Alt_L+b")
    else:
        profile = h.dir / "profile"
        profile.mkdir()
        display, = (p.name for p in h.dir.glob("wayland-*") if p.is_socket())
        h.spawn("firefox", "--profile", profile, env=h.env | {"WAYLAND_DISPLAY": display})
    navigate(h, page, box=small)
    wait(lambda: h.screen().getpixel(small.point(10, 390)) == (255, 242, 219),
         "Firefox did not open the local page", 15)
    time.sleep(1.5)
    return small


def outline(image):
    # A shadow can darken the magenta border. Still find the actual interior
    # in this case so the picture measurement remains independent of color.
    def span(line):
        red, green, blue = np.asarray(line).reshape(-1, 3).T
        magenta = (green == 0) & (red == blue) & (red > 64)
        cyan = (red == 66) & (green == 220) & (blue == 255)
        marks = np.flatnonzero(magenta | cyan)
        low = marks[marks < red.size // 2]
        high = marks[marks >= red.size // 2]
        return (int(low[-1]) + 1 if low.size else 0, int(high[0]) if high.size else red.size)

    x, right = span(image.crop((0, 400, 1280, 401)))
    y, bottom = span(image.crop((640, 0, 641, 800)))
    return Box(x, y, right - x, bottom - y)


def movement(h, ms, expanding, small=SMALL, nested=False):
    if nested:
        key = "Alt_L+f" if expanding else "Alt_L+Shift_L+f"
    else:
        key = "Control_L+Super_L+" + ("x" if expanding else "z")
    frames = [(0, h.screen())]
    times = [0]
    start = time.monotonic()
    h.x("key", "--delay", 0, key)
    while times[-1] < ms / 1000 + 0.6:
        image = h.screen()
        times.append(time.monotonic() - start)
        if image != frames[-1][1]:
            frames.append((times[-1], image))
    require(len(times) > 40 * times[-1] and max(np.diff(times)) < 0.1, "sparse Firefox captures")
    (small if expanding else LARGE).check(outline(frames[0][1]))
    (LARGE if expanding else small).check(outline(frames[-1][1]))
    return frames


def browser_border():
    from activation import check_border

    with session("F4") as h:
        # Make even the client-drawn margin beyond the mark measurable.
        small = launch(h, backdrop=True)
        sample = small.point(-6, 208)
        contrast = ALT[0] - h.screen().getpixel(sample)[0]
        require(contrast > 12, "no visible Firefox margin over the lower window")
        for expanding, action in ((True, "expand"), (False, "return")):
            frames = movement(h, 320, expanding, small)
            for i, label in ((0, "start"), (len(frames) // 2, "middle"), (-1, "end")):
                frames[i][1].save(FRAMES / f"F4-firefox-{action}-{label}.png")
            stationary = []
            for _, image in frames:
                box = outline(image)
                check_border(image, box, (255, 0, 255), 4)
                if box == small:
                    stationary.append(image.getpixel(sample)[0])
            # No one-frame loss of the margin while the outline is still.
            require(len(stationary) >= 2 and max(abs(np.diff(stationary))) < contrast / 2,
                    f"Firefox {action} margin jumped at rest: {stationary}")
        # An odd client margin falls between output pixels at half zoom.
        # Dropping that margin must not move the picture or its four strips.
        h.reload(CONFIG + 'k.bind("Ctrl+Super+O", "zoom", 0.5)\nk.expand_duration(2000)\n')
        h.x("key", "Control_L+Super_L+o")
        wait(lambda: outline(h.screen()).w == small.w // 2, "Firefox did not zoom out")
        half = outline(h.screen())
        for expanding, action in ((True, "expand"), (False, "return")):
            frames = movement(h, 2000, expanding, half)
            frames[0][1].save(FRAMES / f"F4-firefox-half-{action}.png")
            for _, image in frames:
                box = outline(image)
                check_border(image, box, (255, 0, 255), 4)
                if box.w == half.w and box.h == half.h:
                    half.check(box)
    return "exact Firefox border at rest and in motion"


def page_pixels(image):
    # The toolbar can change on its own. The page below it is static.
    x, y, right, bottom = outline(image).crop()
    return image.crop((x + 10, y + 100, right - 10, bottom - 10))


def instant(name, frames, report):
    start, end = frames[0][1], frames[-1][1]
    first = next(i for i, (_, frame) in enumerate(frames) if outline(frame) != outline(start))
    frames[first][1].save(FRAMES / f"F7-{name}-first.png")
    for i, (_, frame) in enumerate(frames):
        expected = start if i < first else end
        require(outline(frame) == outline(expected) and page_pixels(frame) == page_pixels(expected),
                f"{name} incomplete page on frame {i}")
    report.write(f"{name} {len(frames)} frames, page changed in one step\n")


def measure(name, frames, ms, expanding, trace, report):
    colors, steps, gaps = [], [], []
    previous = None
    for t, image in frames:
        box = outline(image)
        grid = register(image, box)
        # The page and window controls are light. Allow dark pixels in
        # icons and rounded corners, but not strips of visible sky.
        gap = (grid.max(axis=2) < 35).mean()
        gaps.append(gap)
        page = grid[45:-4, 4:-4]
        colors.append(float((page[:, :, 0] - page[:, :, 2]).mean()))
        step = 0 if previous is None else rms(grid, previous)
        if previous is not None:
            steps.append(step)
        previous = grid
        trace.write(f"{name},{t:.5f},{box.x},{box.y},{box.w},{box.h},"
                    f"{gap:.6f},{colors[-1]:.4f},{step:.4f}\n")

    trace.flush()
    start, end = colors[0], colors[-1]
    require((start - end if expanding else end - start) > 55, f"{name} missing page color change")
    if ms == 0:
        instant(name, frames, report)
        require(max(gaps) < 0.005, f"{name} visible sky over {max(gaps):.2%} of the interior")
        return
    first = next((i + 1 for i, step in enumerate(steps) if step), 1)
    for i, label in ((0, "start"), (first, "first"), (int(np.argmin(np.abs(colors))), "middle"),
                     (int(np.argmax(steps)) + 1, "largest"), (-1, "end")):
        frames[i][1].save(FRAMES / f"F7-{name}-{label}.png")
    progress = (np.array(colors) - start) / (end - start)
    change = np.diff(progress)
    # Ignore identical interiors when comparing the first and last changes
    # to those in the middle half. Check isolated steps anywhere in the run.
    steps = [step for step in steps if step > 0]
    n = len(steps)
    require(n >= 6, f"{name} only {n} changed interiors")
    middle = max(steps[n // 4:3 * n // 4])
    ratio = peak_ratio(steps)
    report.write(f"{name} {len(frames)} frames, peak dark area {max(gaps):.3%}, "
                 f"first/middle max/last/peak RGB RMS {steps[0]:.3f}/{middle:.3f}/"
                 f"{steps[-1]:.3f}/{max(steps):.3f}, peak local ratio {ratio:.2f}, "
                 f"blend steps {min(change):.4f} to {max(change):.4f}\n")
    report.flush()
    require(max(gaps) < 0.005, f"{name} visible sky over {max(gaps):.2%} of the interior")
    require(min(change) > -0.02 and max(change) < (0.3 if ms == 320 else 0.08),
            f"{name} page changed abruptly, blend steps {min(change):.3f} to {max(change):.3f}")
    require(max(steps[0], steps[-1]) <= middle,
            f"{name} endpoint jump, RGB RMS {steps[0]:.2f}/{steps[-1]:.2f} vs {middle:.2f}")
    require(ratio < 3, f"{name} isolated picture jump, RGB RMS ratio {ratio:.2f}")


def browser_motion():
    with (OUT / "F7-firefox.csv").open("w") as trace, (OUT / "F7-firefox.txt").open("w") as report:
        trace.write("case,seconds,x,y,width,height,dark_fraction,red_minus_blue,rgb_rms\n")
        for nested, mode in ((False, "stock"), (True, "nested")):
            with session("F7") as h:
                launch(h, nested)
                page = page_pixels(h.screen())
                for ms in (320, 4000, 0):
                    if ms != 320:
                        config = (NESTED.replace("k.expand_duration(320)", f"k.expand_duration({ms})")
                                  if nested else CONFIG + f"k.expand_duration({ms})\n")
                        h.reload(config)
                    for expanding, action in ((True, "expand"), (False, "return")):
                        name = f"firefox-{mode}-{ms}-{action}"
                        frames = movement(h, ms, expanding, nested=nested)
                        measure(name, frames, ms, expanding, trace, report)
                    require(page == page_pixels(h.screen()), f"{name} page pixels changed after return")
    return "stock and Alt-launched Firefox at 0, 320 and 4000 ms"
