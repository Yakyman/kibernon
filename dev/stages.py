"""Observe successive client layouts during a single resize."""

from pathlib import Path
import re
import sys
import time

import numpy as np
from PIL import Image, ImageChops, ImageDraw

from continuity import outline, picture, rms
from host import FRAMES, OUT, ROOT, read, require, session, wait
from vision import Box, peak_ratio


SMALL = Box(280, 160, 720, 480)
LARGE = Box(0, 0, 1280, 800)
# Start at the new size with layout 1. Subsequent timers repaint it, ending
# at the native layout (0). The second schedule includes a repaint at rest.
ORDER = (1, 2, 3, 4, 0)
BURST = (25, 50, 75, 100)
LIVE = (40, 100, 200, 500)


def chart(box, stage):
    # Rewrap contrasting cells, with a distinct header on each layout.
    columns = (box.w // 30, 28, 31, 35, 39)[stage]
    colors = ("#2965e2" if box == LARGE else "#ef6e36", "#21a181", "#c951d6", "#efc549", "#49beef")
    image = Image.new("RGB", (box.w, box.h), "#f9f0e3")
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, 0, box.w, 60), fill=colors[stage])
    for i in range(900):
        row, col = divmod(i, columns)
        x, y = col * box.w // columns, 68 + row * 20
        pen.rectangle((x + 1, y, (col + 1) * box.w // columns - 3, y + 16),
                      fill=(45 + i * 71 % 198, 42 + i * 37 % 181, 56 + i * 57 % 180))
    return image


def client(delays):
    import cairo
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    # Preload every layout before mapping to keep file I/O out of the measured burst.
    layouts = {(b.w, i): cairo.ImageSurface.create_from_png(f"{b.w}-{i}.png")
               for b in (SMALL, LARGE) for i in ORDER}
    window = Gtk.Window()
    window.set_decorated(False)
    window.set_default_size(400, 300)
    width, stage = None, 0

    def repaint(index):
        nonlocal stage
        stage = index
        window.queue_draw()

    def draw(widget, cr):
        nonlocal width, stage
        size = widget.get_allocated_width()
        if width and width != size:
            stage = ORDER[0]
            for delay, index in zip(delays, ORDER[1:]):
                GLib.timeout_add(delay, repaint, index)
        width = size
        cr.set_source_surface(layouts[width, stage], 0, 0)
        cr.paint()
        print(f"layout {stage} {time.monotonic()}", flush=True)

    window.connect_after("draw", draw)
    window.show_all()
    Gtk.main()


def deliveries(h, offset, name, delays):
    # Require a buffer and a commit on the actual toplevel for each timed draw.
    log = read(h.log)
    surface = re.search(r"\.get_xdg_surface\(.+, (wl_surface#\d+)\)", log)
    require(surface, f"{name} missing toplevel trace")
    events = re.findall(rf"^layout (\d+) ([\d.]+)|{surface[1]}\.(attach|commit)\(",
                        log[offset:], re.MULTILINE)
    order = [op or index for index, _, op in events]
    require(order == [op for i in ORDER for op in (str(i), "attach", "commit")],
            f"{name} unexpected client paints and commits {order}")
    times = np.array([float(t) for _, t, _ in events if t])
    ms = np.round((times - times[0]) * 1000, 1)
    require(max(abs(ms - (0, *delays))) < 25, f"{name} unexpected draws at {ms.tolist()} ms")
    if delays == BURST:
        require(np.diff(ms).max() < 40, f"{name} pause in client burst at {ms.tolist()} ms")
    return ms.tolist()


def matches(frame, box, image):
    if outline(frame) != box:
        return False
    delta = ImageChops.difference(frame.crop(box.crop()), image).getbbox()
    # The pointer tip can cover the last pixel of a fully expanded window.
    return not delta or (box == LARGE and delta[0] >= box.w - 2 and delta[1] >= box.h - 2)


def capture(h, name, duration, start, end, layouts, delays):
    # Fit every frame against all pictures sent by the client, independently
    # of when they should arrive or what blend curve is used.
    images = [layouts[start, 0], *(layouts[end, i] for i in ORDER)]
    basis = np.array([picture(i, Box(0, 0, *i.size)).ravel() for i in images])
    fit = np.linalg.pinv(basis.T)
    frame = h.screen()
    require(matches(frame, start, layouts[start, 0]), f"{name} wrong initial pixels")
    offset = len(read(h.log))
    previous = picture(frame, start).ravel()
    initial = fit @ previous
    rows = [(0, *start, rms(previous, initial @ basis), 0, *initial)]
    shots = {}
    samples = [0]
    begin = time.monotonic()
    key = "Super_L+f" if end == LARGE else "Super_L+Shift_L+f"
    h.x("key", "--delay", 0, key)
    while samples[-1] < max(duration, delays[-1]) / 1000 + 0.3:
        image = h.screen()
        t = time.monotonic() - begin
        samples.append(t)
        if frame == image:
            continue
        box = outline(image)
        interior = image.crop(box.crop()).convert("L")
        if box.corner() == image.size:
            interior.putpixel((box.w - 1, box.h - 1), 255)
        require(interior.getextrema()[0] > 25, f"{name} visible sky at {t:.3f}s")
        pixels = picture(image, box).ravel()
        weights = fit @ pixels
        rows.append((t, *box, rms(pixels, weights @ basis), rms(pixels, previous), *weights))
        shots.setdefault("first", image)
        if weights[0] <= 0.5:
            shots.setdefault("middle", image)
        if delays == LIVE and weights[4] > 0.1:
            shots.setdefault("before-repaint", frame)
            shots.setdefault("after-repaint", image)
        shots["penultimate"] = frame
        frame, previous = image, pixels
    for label, shot in shots.items():
        shot.save(FRAMES / f"F7-{name}-{label}.png")
    require(matches(frame, end, layouts[end, 0]), f"{name} wrong final pixels")
    if delays == LIVE:
        require(matches(shots["penultimate"], end, layouts[end, 4]),
                f"{name} post-motion redraw did not replace its predecessor in one frame")
    gap = np.diff(samples).max() * 1000
    require(len(samples) > 40 * samples[-1] and gap < 100, f"{name} sparse captures")
    ms = deliveries(h, offset, name, delays)
    return np.array(rows), f"draws at {ms} ms, {len(samples)} captures, gap {gap:.1f} ms"


def measure(h, duration, start, end, layouts, delays, report, trace):
    live = delays == LIVE
    action = "expand" if end == LARGE else "return"
    name = f"stages-{'live' if live else duration}-{action}"
    rows, timing = capture(h, name, duration, start, end, layouts, delays)
    for row in rows:
        trace.write(name + "," + ",".join(f"{v:.5f}" for v in row) + "\n")
    trace.flush()
    times, x, y, widths, heights, errors, steps, old, p1, p2, p3, p4, new = rows.T
    changes = -np.diff(old)
    direction = 1 if end == LARGE else -1
    motion = np.diff(np.column_stack((-x, -y, widths, heights)), axis=0)
    require((motion * direction >= 0).all(), f"{name} reversed the outline")
    edges = np.abs(np.diff(np.column_stack((x, y, widths + x, heights + y)), axis=0)).max(axis=1)
    require(peak_ratio(edges, 1) < 3, f"{name} isolated jump in the outline")
    require(max(errors) < 3, f"{name} inconsistent layout, fit error {max(errors):.2f} RMS")
    require(min(changes) > -0.02 and max(changes) < (0.36 if duration == 320 else 0.06),
            f"{name} abrupt change in blend weight")
    report.write(f"{name} {timing}, max fit error {max(errors):.3f} RMS, "
                 f"blend steps {min(changes):.4f} to {max(changes):.4f}, ")
    if live:
        # The repaint at 200 ms replaces the incoming picture at its current weight.
        i = np.argmax(np.diff(p4)) + 1
        report.write(f"live update at {times[i] * 1000:.1f} ms, incoming {p3[i - 1]:.3f} to "
                     f"{p4[i]:.3f}, {steps[i]:.2f} RGB RMS, post-motion update in one frame\n")
        require(p3[i - 1] > 0.08 and 0.15 < p4[i] < 0.99 and abs(old[i] + p4[i] - 1) < 0.02,
                f"{name} late repaint did not reach the display during the blend")
    else:
        provisional = np.max([p1, p2, p3, p4])
        steps = steps[steps > 0]
        require(len(steps) >= duration / 50, f"{name} too few changed frames")
        middle = max(steps[len(steps) // 4:3 * len(steps) // 4])
        ratio = peak_ratio(steps)
        report.write(f"peak provisional weight {provisional:.4f}, {len(steps)} changes, "
                     f"first/middle max/last RGB RMS {steps[0]:.3f}/{middle:.3f}/{steps[-1]:.3f}, "
                     f"local ratio {ratio:.2f}\n")
        require(provisional < 0.03, f"{name} exposed a provisional layout at {provisional:.3f}")
        require(old[1] > 0.98 and new[-2] > (0.90 if duration == 320 else 0.99),
                f"{name} wrong endpoint weights {old[1]:.3f} and {new[-2]:.3f}")
        require(max(steps[0], steps[-1]) <= middle and ratio < 3,
                f"{name} isolated jump in the picture, local ratio {ratio:.2f}")
    report.flush()


def stages():
    config = (ROOT / "config/default.lua").read_text()
    layouts = {(b, i): chart(b, i) for b in (SMALL, LARGE) for i in ORDER}
    with (OUT / "F7-stages.txt").open("w") as report, (OUT / "F7-stages.csv").open("w") as trace:
        trace.write("case,seconds,x,y,width,height,fit_rms,rgb_rms,old,p1,p2,p3,p4,new\n")
        for delays in (BURST, LIVE):
            with session("F7", config) as h:
                for (box, stage), image in layouts.items():
                    image.save(h.dir / f"{box.w}-{stage}.png")
                h.move(1279, 799)
                display, = (p.name for p in h.dir.glob("wayland-*") if p.is_socket())
                h.spawn("python", "-B", Path(__file__).resolve(), *map(str, delays),
                        env=h.env | {"WAYLAND_DISPLAY": display, "WAYLAND_DEBUG": "client"})
                wait(lambda: matches(h.screen(), SMALL, layouts[SMALL, 0]), "no initial cell layout")
                time.sleep(0.15)
                for duration in ((320,) if delays == LIVE else (320, 4000)):
                    if duration != 320:
                        h.reload(config.replace("k.expand_duration(320)", f"k.expand_duration({duration})"))
                    for start, end in ((SMALL, LARGE), (LARGE, SMALL)):
                        measure(h, duration, start, end, layouts, delays, report, trace)
    return "staged layouts at 320 and 4000 ms, live repaint during and after the blend"


if __name__ == "__main__":
    client(tuple(map(int, sys.argv[1:])))
