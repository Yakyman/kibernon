"""Compare the moving outline and the picture inside it on the host display."""

import os
import signal
import time

import numpy as np
from PIL import Image

from check import PROBE
from host import FRAMES, OUT, require, session, wait
from vision import Box


SECONDS = 20
GRID = 96, 60


def outline(image):
    # Measure both pairs of opposite edges at their midpoints. The active
    # border lies outside the content and disappears at the output edges.
    def span(line):
        pixels = np.asarray(line).reshape(-1, 3)
        cyan = np.flatnonzero((pixels == (66, 220, 255)).all(axis=1))
        low = cyan[cyan < len(pixels) // 2]
        high = cyan[cyan >= len(pixels) // 2]
        return (int(low[-1]) + 1 if low.size else 0,
                int(high[0]) if high.size else len(pixels))

    w, h = image.size
    left, right = span(image.crop((0, h // 2, w, h // 2 + 1)))
    top, bottom = span(image.crop((w // 2, 0, w // 2 + 1, h)))
    return Box(left, top, right - left, bottom - top)


def picture(image, box):
    # Register each window to the same grid. The bilinear filter averages
    # fine detail so subpixel shifts of individual glyphs have little weight.
    small = image.crop(box.crop()).resize(GRID, Image.Resampling.BILINEAR)
    return np.asarray(small, dtype=np.float32)


def rms(a, b):
    return float(np.sqrt(np.mean((a - b) ** 2)))


def native(h, kind, command):
    # Keep a handle on the actual client so we can delay its configure response
    # without stopping the compositor, the host, or the clock.
    socket = next(p.name for p in h.dir.glob("wayland-*") if p.is_socket())
    client = h.spawn(*command, env=h.env | {"WAYLAND_DISPLAY": socket})
    small, large = Box(280, 160, 720, 480), Box(0, 0, 1280, 800)
    wait(lambda: outline(h.screen()) == small, "no active floating client")
    if kind == "terminal":
        h.x("type", "--delay", 2, "one two three four five six seven eight nine ten " * 5)
    h.move(1279, 799)
    time.sleep(0.2)
    before = h.screen()
    initial = h.expect(kind + ".size")
    # Take independent native references with duration zero.
    h.mod("f")
    wait(lambda: outline(h.screen()) == large, "no expanded reference")
    time.sleep(0.2)
    after = h.screen()
    final = h.expect(kind + ".size")
    require(initial != final, f"{kind} did not resize")
    h.mod("Shift_L+f")
    wait(lambda: h.screen() == before, f"{kind} native reference did not return exactly")
    before.save(FRAMES / f"F7-{kind}-small.png")
    after.save(FRAMES / f"F7-{kind}-large.png")
    return client, (before, initial), (after, final)


def compare(name, samples, updates, reference, delivery, summary):
    require(len(updates) > 150, f"{name} only {len(updates)} changed frames")
    gap = max(np.diff(samples))
    require(len(samples) > samples[-1] * 40 and gap < 0.1, f"{name} sparse captures, gap {gap:.3f}s")
    times, edges, differences, progress = np.array(updates).T
    middle = (times > SECONDS * 0.35) & (times < SECONDS * 0.65)
    require(middle.any(), f"{name} no middle frames")

    # Compare each pair with other changed pairs on both sides, excluding
    # itself. The smallest measurable difference is one edge pixel or one
    # code value in one channel of one grid cell. Use it to avoid dividing by zero.
    steps = np.column_stack((edges, differences))
    neighbors = []
    for i in range(len(steps)):
        nearby = np.concatenate((steps[max(i - 12, 0):i], steps[i + 1:i + 13]))
        neighbors.append(np.percentile(nearby, 95, axis=0))
    resolution = (1, 1 / np.sqrt(3 * GRID[0] * GRID[1]))
    ratio = (steps / np.maximum(resolution, neighbors)).max(axis=0)
    center = steps[middle].max(axis=0)
    summary.write(f"{name}  {len(samples)} captures, {len(updates)} changed, "
                  f"max gap {gap * 1000:.1f} ms, client resized at {delivery:.3f} s, "
                  f"last change at {times[-1]:.3f} s, "
                  f"native RMS {reference:.3f}, "
                  f"first/middle max/last/peak edge px {edges[0]:g}/{center[0]:g}/"
                  f"{edges[-1]:g}/{edges.max():g}, "
                  f"RGB RMS {differences[0]:.3f}/{center[1]:.3f}/"
                  f"{differences[-1]:.3f}/{differences.max():.3f}, "
                  f"max local ratios {ratio[0]:.2f}/{ratio[1]:.2f}\n")
    summary.flush()
    require((steps[[0, -1]] <= center).all(),
            f"{name} endpoint jump, edge/RGB RMS {steps[[0, -1]].round(3).tolist()} "
            f"vs middle {center.round(3).tolist()}")
    require(edges.max() <= 2, f"{name} edge jumped {edges.max():g} px")
    require((ratio < 3).all(), f"{name} isolated jump, local edge/RGB ratios {ratio.round(2).tolist()}")
    require(np.count_nonzero((progress > 0.2) & (progress < 0.8)) >= 20,
            f"{name} new picture did not replace the old one gradually")


def record(h, client, kind, start, end, name, delay, trace, summary):
    previous, old_size = start
    target, new_size = end
    require(h.screen() == previous, f"{name} incorrect still frame before movement")
    first, last = outline(previous), outline(target)
    expanding = last.w > first.w
    old, new = picture(previous, first), picture(target, last)
    reference = rms(old, new)
    require(reference > 15, f"{name} insufficient difference between native pictures")
    previous_box, previous_pixels = first, old
    samples, updates = [0], []
    shots = {}
    released = not delay
    delivered = arrived = settled = None
    try:
        if delay:
            client.send_signal(signal.SIGSTOP)
            _, status = os.waitpid(client.pid, os.WUNTRACED)
            require(os.WIFSTOPPED(status), f"{name} client did not stop")
        begin = time.monotonic()
        h.x("key", "--delay", 0, "Super_L+f" if expanding else "Super_L+Shift_L+f")
        while True:
            image = h.screen()
            elapsed = time.monotonic() - begin
            samples.append(elapsed)
            box = outline(image)
            if arrived is None and box == last:
                arrived = elapsed
            small, large = (previous_box, box) if expanding else (box, previous_box)
            require(large.x <= small.x and large.y <= small.y and
                    large.w >= small.w and large.h >= small.h,
                    f"{name} reversed from {previous_box} to {box}")
            pixels = picture(image, box)
            edge = max(abs(a - b) for a, b in zip(previous_box.crop(), box.crop()))
            delta = rms(previous_pixels, pixels)
            # Zero at the old layout, one at the new layout.
            distance = rms(pixels, old)
            progress = distance / (distance + rms(pixels, new))
            trace.write(f"{name},{elapsed:.5f},{box.x},{box.y},{box.w},{box.h},"
                        f"{edge},{delta:.5f},{progress:.5f}\n")
            if edge or delta:
                updates.append((elapsed, edge, delta, progress))
                shots.setdefault("first", image)
                shots["last"] = previous
                if progress >= 0.5:
                    shots.setdefault("middle", image)
                previous, previous_box, previous_pixels = image, box, pixels
            if not released and elapsed >= delay:
                require(h.marker(kind + ".size") == old_size and progress < 0.05,
                        f"{name} client changed picture before release")
                if delay < SECONDS:
                    require(abs(box.w - (first.w + last.w) / 2) < 20,
                            f"{name} outline missed halfway at release")
                else:
                    require(arrived and elapsed - arrived >= 0.25,
                            f"{name} outline still moving at release")
                shots["held"] = image
                client.send_signal(signal.SIGCONT)
                released = True
            if released and delivered is None and h.marker(kind + ".size") == new_size:
                delivered = elapsed
            if elapsed >= SECONDS and image == target:
                if settled is None:
                    settled = elapsed
                if elapsed - settled >= 0.25:
                    break
            else:
                settled = None
            require(elapsed < delay + SECONDS + 2, f"{name} did not settle at the exact native frame")
    finally:
        if not released:
            client.send_signal(signal.SIGCONT)
    for label, frame in shots.items():
        frame.save(FRAMES / f"F7-{name}-{label}.png")
    trace.flush()
    require(delivered and delay <= delivered < delay + 1, f"{name} client resize at {delivered}")
    compare(name, samples, updates, reference, delivered, summary)


def continuity(config):
    clients = {
        "board": ["python", PROBE, "board"],
        "terminal": ["foot", "-f", "DejaVu Sans Mono:size=20", "-o", "cursor.blink=no",
                     "python", PROBE, "terminal"],
    }
    with (OUT / "F7-motion.csv").open("w") as trace, (OUT / "F7-motion.txt").open("w") as summary:
        trace.write("case,seconds,x,y,width,height,edge_px,rgb_rms,progress\n")
        for kind, command in clients.items():
            with session("F7", config + "k.expand_duration(0)\n") as h:
                client, small, large = native(h, kind, command)
                h.reload(config + f"k.expand_duration({SECONDS * 1000})\n")
                for timing, delay in (("early", 0), ("halfway", SECONDS / 2), ("late", SECONDS + 0.5)):
                    for action, start, end in (("expand", small, large), ("restore", large, small)):
                        name = f"{kind}-{timing}-{action}"
                        record(h, client, kind, start, end, name, delay, trace, summary)
