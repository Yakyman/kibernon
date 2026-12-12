"""Exercise sharp text and one-pixel stripes at and between exact scales."""

import os
from pathlib import Path
import signal
import time

import numpy as np

from check import CONFIG
from continuity import outline, rms
from host import FRAMES, OUT, require, session, wait
from vision import Box, register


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


def contrast(gray):
    # Measure sharpness at output resolution, before registration. The narrow
    # strip at rows 4..13 stays inside the stripes of both stretched layouts.
    pixels = np.asarray(gray, dtype=np.float32)
    sharp = sum(np.abs(np.diff(pixels, axis=i)).mean() for i in (0, 1))
    return sharp, pixels[4:14, 4:-4].std()


def check_steps(name, rows, samples, summary):
    times, x, y, widths, heights, deltas, sharp, stripes = np.asarray(rows).T
    edges = np.column_stack((x, y, widths, heights))
    changed = (deltas[1:] > 0) | np.diff(edges, axis=0).any(axis=1)
    steps = deltas[1:][changed]
    require(len(steps) >= 4, f"{name} only {len(steps)} changes")
    middle = steps[len(steps) // 4:3 * len(steps) // 4].max()
    detail = np.abs(np.diff(sharp))
    modulation = np.abs(np.diff(stripes))
    near_half = stripes[widths <= 400].max(initial=0)
    summary.write(f"{name} {len(steps)} changes in {times[-1]:.3f}s, "
                  f"{len(samples)} captures, max gap {np.diff(samples).max() * 1000:.1f}ms, "
                  f"first/middle max/last RMS {steps[0]:.2f}/{middle:.2f}/{steps[-1]:.2f}, "
                  f"peak sharpness/stripe steps {detail.max():.2f}/{modulation.max():.2f}, "
                  f"stripe deviation near half size {near_half:.2f}\n")
    summary.flush()
    require(len(samples) > samples[-1] * 40 and np.diff(samples).max() < 0.1,
            f"{name} sparse captures")
    require(max(steps[0], steps[-1]) <= middle,
            f"{name} endpoint RMS {steps[0]:.2f}/{steps[-1]:.2f} vs middle {middle:.2f}")
    # The stripe band has deviation 127.5 at native size. At 2:1 reduction
    # every pair averages to gray. A 400px output still covers 1.8 source
    # pixels per sample and should retain very little of the native contrast.
    require(near_half < 20, f"{name} moiré near half size, stripe deviation {near_half:.2f}")
    require(modulation.max() < 40, f"{name} stripe contrast jumped by {modulation.max():.2f}")
    require(detail.max() < 14, f"{name} sharpness jumped by {detail.max():.2f}")


def measure(h, client, name, start, target, seconds, late, trace, summary):
    require(h.screen() == start, f"{name} incorrect starting picture")
    previous, box = start, outline(start)
    image = start.crop(box.crop()).getchannel("R")
    grid = register(start, box)
    rows = [(0, *box, 0, *contrast(image))]
    samples = [0]
    shots = {}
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
            gray = frame.crop(bounds.crop()).getchannel("R")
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
            require(elapsed < seconds + 2, f"{name} did not settle at native pixels")
    finally:
        if late:
            client.send_signal(signal.SIGCONT)
    for label, shot in shots.items():
        shot.save(FRAMES / f"F7-{name}-{label}.png")
    for t, x, y, w, hgt, delta, sharp, stripes in rows:
        trace.write(f"{name},{t:.5f},{x},{y},{w},{hgt},{delta:.5f},{sharp:.5f},{stripes:.5f}\n")
    trace.flush()
    check_steps(name, rows, samples, summary)


def sampling():
    config = CONFIG + """
k.border("#42dcff", 3)
k.bind("Super+F", "expand")
k.bind("Super+Shift+F", "restore")
"""
    floating = Box(280, 160, 720, 480)
    with (session("F7", config + "k.expand_duration(0)\n") as h,
          (OUT / "F7-sampling.txt").open("w") as summary,
          (OUT / "F7-sampling.csv").open("w") as trace):
        trace.write("case,seconds,x,y,width,height,rgb_rms,sharpness,stripe_deviation\n")
        socket = next(p.name for p in h.dir.glob("wayland-*") if p.is_socket())
        client = h.spawn("python", "-B", Path(__file__).resolve(),
                         env=h.env | {"WAYLAND_DISPLAY": socket})
        h.move(1279, 799)
        wait(lambda: outline(h.screen()) == floating, "no floating test chart")
        small = h.screen()
        h.mod("f")
        wait(lambda: outline(h.screen()) == Box(0, 0, 1280, 800), "no expanded test chart")
        large = h.screen()
        for reference in (small, large):
            gray = reference.crop(outline(reference).crop()).getchannel("R")
            sharp, stripes = contrast(gray)
            require(sharp > 60 and stripes > 127, "missing native text or stripes")
        large.save(FRAMES / "F7-chart-large.png")
        h.mod("Shift_L+f")
        wait(lambda: h.screen() == small, "test chart did not return")
        for zoom in (1, 0.5):
            if zoom != 1:
                h.wheel(5, (640, 400))
                h.move(1279, 799)
                time.sleep(0.2)
                small = h.screen()
                floating.zoom((640, 400), zoom).check(outline(small))
            small.save(FRAMES / f"F7-chart-{zoom}x.png")
            for duration in (320, 6000):
                h.reload(config if duration == 320 else config + f"k.expand_duration({duration})\n")
                delayed = duration == 320 and zoom == 0.5
                for late in ((False, True) if delayed else (False,)):
                    tag = f"chart-{zoom}x-{duration}" + ("-late" if late else "")
                    for action, a, b in (("expand", small, large), ("restore", large, small)):
                        measure(h, client, f"{tag}-{action}", a, b, duration / 1000,
                                late, trace, summary)
    return "text and stripes at 1x and 0.5x with default and 6 s movements"


if __name__ == "__main__":
    chart()
