"""Exercise sharp text and one-pixel stripes at and between exact scales."""

import os
from pathlib import Path
import signal
import time

import numpy as np

from apps import session_bus
from check import CONFIG as BASE
from continuity import outline, rms
from host import FRAMES, OUT, require, session, wait
from kitty_motion import CONFIG as KITTY, launch as launch_kitty, ordinary_resize
from vision import Box, peak_ratio, register


CONFIG = BASE + """
k.border("#42dcff", 3)
k.bind("Super+F", "expand")
k.bind("Super+Shift+F", "restore")
"""


def chart():
    """A monochrome GTK window with a stripe band above the text."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    def draw(widget, cr):
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        cr.set_source_rgb(0, 0, 0)
        for x in range(0, width, 2):
            cr.rectangle(x, 0, 1, 48)
        cr.fill()
        cr.select_font_face("DejaVu Sans Mono")
        cr.set_font_size(14)
        for y in range(66, height, 18):
            cr.move_to(0, y)
            cr.show_text(f"{y:03d}  Sample 0123456789 abcdefghijklmnopqrstUVWXYZ   " * 4)

    window = Gtk.Window()
    window.set_decorated(False)
    window.set_default_size(400, 300)
    area = Gtk.DrawingArea()
    area.connect("draw", draw)
    window.add(area)
    window.show_all()
    Gtk.main()


def gray_in(image, box):
    return image.crop(box.crop()).convert("L", (1 / 3, 1 / 3, 1 / 3, 0))


def contrast(gray):
    # Measure sharpness at output resolution, before registration. The narrow
    # strip at rows 4..13 stays inside both layouts' stripes on the chart.
    pixels = np.asarray(gray, dtype=np.float32)
    sharp = sum(np.abs(np.diff(pixels, axis=i)).mean() for i in (0, 1))
    return sharp, pixels[4:14, 4:-4].std()


def check_steps(name, rows, samples, summary, duration):
    times, x, y, widths, heights, deltas, sharp, stripes = np.asarray(rows).T
    edges = np.column_stack((x, y, widths, heights))
    changed = (deltas[1:] > 0) | np.diff(edges, axis=0).any(axis=1)
    steps = deltas[1:][changed]
    require(len(steps) >= max(4, int(duration * 15)), f"{name} only {len(steps)} changes")
    middle = steps[len(steps) // 4:3 * len(steps) // 4].max()
    detail = np.abs(np.diff(sharp))
    modulation = np.abs(np.diff(stripes))
    near_half = stripes[widths <= 400]
    rgb_ratio = peak_ratio(steps)
    # The chart has much more high-frequency content than ordinary text.
    # Count an isolated shift above 5% of native detail even on slow runs.
    native = max(sharp[0], sharp[-1])
    sharp_ratio = peak_ratio(detail, native / 80)
    summary.write(f"{name} {len(steps)} changes in {times[-1]:.3f}s, "
                  f"{len(samples)} captures, max gap {np.diff(samples).max() * 1000:.1f}ms, "
                  f"first/middle max/last RMS {steps[0]:.2f}/{middle:.2f}/{steps[-1]:.2f}, "
                  f"peak sharpness/top strip steps {detail.max():.2f}/{modulation.max():.2f}, "
                  f"peak local RMS/sharpness ratios {rgb_ratio:.2f}/{sharp_ratio:.2f}")
    if near_half.size:
        summary.write(f", strip deviation near half size {near_half.max():.2f}")
    summary.write("\n")
    summary.flush()
    require(len(samples) > samples[-1] * 40 and np.diff(samples).max() < 0.1,
            f"{name} sparse captures")
    require(max(steps[0], steps[-1]) <= middle,
            f"{name} endpoint RMS {steps[0]:.2f}/{steps[-1]:.2f} vs middle {middle:.2f}")
    require(rgb_ratio < 3, f"{name} isolated RMS jump, ratio {rgb_ratio:.2f}")
    require(sharp_ratio < 4 and detail.max() < 0.25 * native,
            f"{name} sharpness step {detail.max():.2f}, peak local ratio {sharp_ratio:.2f}")
    # The stripe band has deviation 127.5 at native size. At 2:1 reduction
    # every pair averages to gray. A 400px output still covers 1.8 source
    # pixels per sample and should retain very little of the native contrast.
    if near_half.size:
        require(near_half.max() < 20, f"{name} moiré near half size, deviation {near_half.max():.2f}")
    require(modulation.max() < 0.4 * max(stripes[0], stripes[-1]),
            f"{name} top strip contrast jumped by {modulation.max():.2f}")


def measure(h, client, name, start, target, seconds, late, trace, summary):
    require(h.screen() == start, f"{name} incorrect starting picture")
    previous, box = start, outline(start)
    image = gray_in(start, box)
    grid = register(start, box)
    rows = [(0, *box, 0, *contrast(image))]
    samples = [0]
    shots = {}
    deadline = seconds * (1.5 if late else 1) + 2
    destination = outline(target)
    key = "Super_L+f" if destination.w == target.width else "Super_L+Shift_L+f"
    try:
        if late:
            client.send_signal(signal.SIGSTOP)
            require(os.WIFSTOPPED(os.waitpid(client.pid, os.WUNTRACED)[1]), "client did not stop")
        begin = time.monotonic()
        h.x("key", "--delay", 0, key)
        while True:
            frame = h.screen()
            elapsed = time.monotonic() - begin
            samples.append(elapsed)
            bounds = outline(frame)
            gray = gray_in(frame, bounds)
            if bounds != box or gray != image:
                pixels = register(frame, bounds)
                delta = rms(pixels, grid)
                rows.append((elapsed, *bounds, delta, *contrast(gray)))
                shots.setdefault("first", frame)
                shots["penultimate"] = previous
                if elapsed >= seconds / 2:
                    shots.setdefault("middle", frame)
                previous, box, image, grid = frame, bounds, gray, pixels
            if late and elapsed > seconds + 0.4:
                require(bounds == destination and frame != target,
                        f"{name} did not hold the old picture at the final size")
                shots["held"] = frame
                client.send_signal(signal.SIGCONT)
                late = False
            if not late and elapsed > seconds and frame == target:
                if elapsed - rows[-1][0] > 0.2:
                    break
            require(elapsed < deadline, f"{name} did not settle at native pixels")
    finally:
        if late:
            client.send_signal(signal.SIGCONT)
    for label, shot in shots.items():
        shot.save(FRAMES / f"F7-{name}-{label}.png")
    for t, x, y, w, hgt, delta, sharp, stripes in rows:
        trace.write(f"{name},{t:.5f},{x},{y},{w},{hgt},{delta:.5f},{sharp:.5f},{stripes:.5f}\n")
    trace.flush()
    check_steps(name, rows, samples, summary, seconds)


def references(h, name):
    # Emacs can send a blank buffer before its first real repaint. Require
    # stable pixels for both references, independently of the measured actions.
    def settled(large):
        previous, changed = None, time.monotonic()

        def still():
            nonlocal previous, changed
            image = h.screen()
            bounds = outline(image)
            if (bounds == Box(0, 0, 1280, 800)) != large or bounds.w < 500:
                return
            if image != previous:
                previous, changed = image, time.monotonic()
            elif time.monotonic() - changed > 0.2 and contrast(gray_in(image, bounds))[0] > 20:
                return image

        return wait(still, f"{name} did not draw a stable picture", 10)

    small = settled(False)
    h.mod("f")
    large = settled(True)
    h.mod("Shift_L+f")
    wait(lambda: h.screen() == small, f"{name} did not return")
    large.save(FRAMES / f"F7-{name}-large.png")
    small.save(FRAMES / f"F7-{name}-1x.png")
    return small, large


def launch(h, *args):
    socket = next(p.name for p in h.dir.glob("wayland-*") if p.is_socket())
    h.move(1279, 799)
    return h.spawn(*args, env=h.env | {"WAYLAND_DISPLAY": socket})


def emacs(trace, summary):
    with session("F7") as h:
        session_bus(h)
        h.start(CONFIG + "k.expand_duration(0)\n")
        text = h.dir / "text.txt"
        text.write_text("\n".join(f"{i:04d} " + "A line of text that wraps. " * (4 + i % 3)
                                  for i in range(100)))
        client = launch(h, "emacs", "-Q", "--eval", "(blink-cursor-mode -1)", text)
        small, large = references(h, "emacs")
        h.reload(CONFIG)
        measure(h, client, "emacs-320-expand", small, large, 0.32, False, trace, summary)
        measure(h, client, "emacs-320-restore", large, small, 0.32, False, trace, summary)


def terminal(trace, summary):
    # A long movement separates the first one-pixel change in width
    # from the first one-pixel change in height on the terminal grid.
    before, large, restored, _, _ = ordinary_resize()
    config = KITTY.replace("k.expand_duration(320)", "k.expand_duration(6000)")
    for late in (False, True):
        with session("F7", config) as h:
            client, _ = launch_kitty(h)
            tag = "kitty-6000" + ("-late" if late else "")
            measure(h, client, f"{tag}-expand", before, large, 6, late, trace, summary)
            measure(h, client, f"{tag}-restore", large, restored, 6, late, trace, summary)


def magnify(h):
    # Keep the entire outline visible when the camera doubles the size.
    h.wheel(4, (640, 400))
    original = Box(280, 160, 720, 480)
    wait(lambda: outline(h.screen()) == original, "could not return to native scale")
    h.move(976, 616)
    h.x("keydown", "Super_L+Shift_L", "mousedown", 1)
    h.move(656, 436)
    h.x("mouseup", 1, "keyup", "Super_L+Shift_L")
    small = Box(280, 160, 400, 300)
    wait(lambda: outline(h.screen()) == small, "could not resize the chart")
    center = small.point(200, 150)
    h.wheel(4, center)
    return small.zoom(center, 2)


def stripes(trace, summary):
    floating = Box(280, 160, 720, 480)
    with session("F7", CONFIG + "k.expand_duration(0)\n") as h:
        client = launch(h, "python", "-B", Path(__file__).resolve())
        small, large = references(h, "chart")
        floating.check(outline(small))
        for reference in (small, large):
            sharp, stripe = contrast(gray_in(reference, outline(reference)))
            require(sharp > 60 and stripe > 127, "missing native text or stripes")
        for zoom in (1, 0.5, 2):
            if zoom != 1:
                if zoom == 2:
                    expected = magnify(h)
                else:
                    h.wheel(5, (640, 400))
                    expected = floating.zoom((640, 400), zoom)
                h.move(1279, 799)
                time.sleep(0.2)
                small = h.screen()
                expected.check(outline(small))
                small.save(FRAMES / f"F7-chart-{zoom}x.png")
            for duration in (320, 6000):
                h.reload(CONFIG if duration == 320 else CONFIG + f"k.expand_duration({duration})\n")
                delayed = zoom == 0.5 or (zoom == 2 and duration == 320)
                for late in ((False, True) if delayed else (False,)):
                    tag = f"chart-{zoom}x-{duration}" + ("-late" if late else "")
                    for action, a, b in (("expand", small, large), ("restore", large, small)):
                        measure(h, client, f"{tag}-{action}", a, b, duration / 1000,
                                late, trace, summary)


def sampling():
    with ((OUT / "F7-sampling.txt").open("w") as summary,
          (OUT / "F7-sampling.csv").open("w") as trace):
        trace.write("case,seconds,x,y,width,height,rgb_rms,sharpness,strip_deviation\n")
        emacs(trace, summary)
        terminal(trace, summary)
        stripes(trace, summary)
    return "Emacs, 6 s kitty, text and stripes at 0.5x, 1x and 2x with default and 6 s movements"


if __name__ == "__main__":
    chart()
