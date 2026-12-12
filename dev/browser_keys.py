"""Watch the nested Firefox window between the modifier press and the first moving edge."""

import time

import numpy as np
from PIL import ImageFilter

from continuity import outline
from host import FRAMES, OUT, require, wait
from vision import Box


FULL = Box(0, 0, 1280, 800)
# The first colored band marks the top of the page, immediately below the toolbar.
PAGE = """<!DOCTYPE html><title>Test page</title>
<style>
body { background: #c5dfef; margin: 0 }
h1 { margin: 0; color: white; background: #204b78; padding: 20px }
</style>
<h1>Firefox</h1>"""


def profile(home, earlier):
    base = home / ".local/share/kibernon"
    fresh = base / "firefox"
    require(not fresh.exists(), "nested Firefox profile already exists")
    if not earlier:
        return fresh
    # Put an unmarked profile and a link ahead of the earlier example profile.
    fresh.mkdir(parents=True)
    (fresh / "user.js").write_text("// Leave this file alone.\n")
    linked = base / "firefox-1"
    linked.mkdir()
    (linked / ".kibernon-nested").touch()
    (linked / "user.js").symlink_to(fresh / "user.js")
    old = base / "firefox-2"
    old.mkdir()
    (old / ".kibernon-nested").touch()
    (old / "user.js").write_text('user_pref("browser.tabs.inTitlebar", 0);\n')
    return old


def check_profile(directory, earlier):
    require((directory / ".kibernon-nested").is_file() and (directory / ".parentlock").is_file(),
            "Firefox did not use the expected example profile")
    if earlier:
        foreign = directory.parent / "firefox" / "user.js"
        link = directory.parent / "firefox-1" / "user.js"
        require(foreign.read_text() == "// Leave this file alone.\n" and link.is_symlink()
                and link.samefile(foreign), "nested launch changed an unrelated profile or link")


def page_top(image):
    band = np.asarray(image.crop((320, 0, 960, 160)))[:, :, 0]
    rows = np.flatnonzero((band < 96).mean(axis=1) > 0.8)
    return int(rows[0]) if rows.size else -1


def expanded(h):
    h.move(1279, 799)
    h.key("Alt_L+f")

    def still():
        image = h.screen()
        if outline(image) == FULL and image.getpixel((640, 210)) == (197, 223, 239):
            time.sleep(0.25)
            if h.screen() == image:
                return image

    return wait(still, "Firefox did not reach a stable expanded picture")


def start_return(h, initial):
    # Hold each modifier long enough for a client repaint before pressing F.
    start = time.monotonic()
    times, changes = [0], []
    held = previous = initial
    unchanged = True
    identical = 0
    for key in ("Alt_L", "Shift_L", "f"):
        if key == "f":
            held = previous
            h.x("key", "--delay", 0, "f", "keyup", "--delay", 0, "Shift_L", "Alt_L")
        else:
            h.x("keydown", "--delay", 0, key)
        deadline = time.monotonic() + (1 if key == "f" else 0.08)
        while time.monotonic() < deadline:
            image = h.screen()
            times.append(time.monotonic() - start)
            if image != previous:
                if outline(image) != FULL:
                    require(key == "f", "Firefox moved on a modifier alone")
                    return times, identical, changes, held, previous, image
                changes.append((times[-1], key, image))
                unchanged = image == initial
            identical += unchanged
            previous = image
    raise AssertionError("Firefox did not start returning")


def check_keys(h, name, area):
    still = expanded(h)
    times, exact, changes, held, last, moving = start_return(h, still)
    for label, frame in (("expanded", still), ("expanded-top", still.crop((0, 0, 1280, 150))),
                         ("held", held), ("before-motion", last), ("moving", moving)):
        frame.save(FRAMES / f"{name}-{label}.png")
    gap = max(np.diff(times))
    require(len(times) > 12 and gap < 0.05, f"{name} sparse captures, gap {gap:.3f} s")

    # The renderer eases its filter in before the first pixel of travel. It
    # can soften edges, but each channel stays between its local extremes.
    # Flat areas must be exact. Until F is pressed, so must all edges.
    low = np.asarray(still.filter(ImageFilter.MinFilter(3)))
    high = np.asarray(still.filter(ImageFilter.MaxFilter(3)))
    flat = (low == high).all(axis=2)
    top = page_top(still)
    intact = True
    with (OUT / f"{name}.txt").open("w") as report:
        report.write(f"{area} dark pixels at the right of the tab strip. "
                     f"Expanded page starts at row {top}, {flat.sum()} flat pixels. "
                     f"{exact} of {len(times) - 2} captures identical before motion, "
                     f"first moving outline at {times[-1] * 1000:.1f} ms, "
                     f"max gap {gap * 1000:.1f} ms.\n")
        report.write("ms key page_top changed_pixels changed_flat_pixels outside_range rgb_rms max_channel\n")
        for t, key, image in changes:
            pixels = np.asarray(image)
            outside = ((pixels < low) | (pixels > high)).any(axis=2).sum()
            diff = np.abs(pixels.astype(np.float32) - np.asarray(still))
            changed = (diff > 0).any(axis=2)
            uniform = (changed & flat).sum()
            rms = np.sqrt(np.mean(diff ** 2))
            y = page_top(image)
            report.write(f"{t * 1000:.1f} {key} {y} {changed.sum()} {uniform} {outside} "
                         f"{rms:.3f} {diff.max():.0f}\n")
            intact &= key == "f" and y == top and not outside and rms < 1.5 and diff.max() < 48
    # With the menu hidden the toolbar ends at row 85. Alt adds 28 rows.
    require(60 < top < 100 and intact,
            f"{name} unexpected menu or repaint before movement, page row {top}, "
            f"{exact} identical captures, first change on {changes[0][1] if changes else 'none'}")
