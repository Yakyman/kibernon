"""Check keyboard routing against real clients and stacking against host pixels."""

import subprocess

import numpy as np

from browser_motion import browser_border
from check import CONFIG, PROBE
from host import FRAMES, ROOT, require, session, wait
from vision import ALT, BOARD, Box, locate, visible


PINK = (241, 32, 173)
GREEN = (98, 244, 45)
CENTER = (640, 400)


def marked(rgb, width):
    return CONFIG + f'k.activation("pointer")\nk.border("#{bytes(rgb).hex()}", {width})\n'


def check_border(image, box, rgb, width):
    # Compare the entire screen. A mark on an inactive window, a gap in
    # any side or even one border pixel inside the client must fail.
    r, g, b = np.asarray(image).transpose(2, 0, 1)
    actual = (r == rgb[0]) & (g == rgb[1]) & (b == rgb[2])
    expected = np.zeros_like(actual)
    x, y, right, bottom = box.crop()
    expected[max(0, y-width):bottom+width, max(0, x-width):right+width] = True
    expected[y:bottom, x:right] = False
    missing = np.count_nonzero(expected & ~actual)
    extra = np.count_nonzero(actual & ~expected)
    require(not missing and not extra,
            f"{width}px border {rgb} around {box} has {missing} missing and {extra} extra pixels")


def check_unmarked(image, sky, clients, boxes):
    # Outside the clients, every pixel should be the original sky.
    for box in boxes:
        sky.paste(clients.crop(box.crop()), box.crop())
    require(sky.tobytes() == image.tobytes(), "unexpected border or changed client pixels")


def at_pixel(h, point, rgb):
    def check():
        image = h.screen()
        if image.getpixel(point) == rgb:
            return image

    return wait(check, f"expected {rgb} at {point}")


def at_box(h, color, box):
    def check():
        image = h.screen()
        if locate(image, color) == box:
            return image

    return wait(check, f"expected {color} at {box}")


def launch(h, mode, color):
    """Connect the same probes even when testing an unmodified config."""
    display, = (p.name for p in h.dir.glob("wayland-*") if p.is_socket())
    env = h.env | {"WAYLAND_DISPLAY": display, "KIBERNON_TEST_KEYS": "1"}
    h.spawn("python", PROBE, mode, env=env)
    h.expect(mode + ".socket", display)
    return visible(h, color)


def echoed(image, box):
    # The first letter is visible even in the narrow exposed strip of
    # the lower window in the overlap test.
    glyph = image.crop((*box.point(10, 8), *box.point(35, 44)))
    return bool((np.asarray(glyph).min(axis=2) > 210).any())


def pair(h, inspect_grabs=False):
    boxes = []
    for mode, color, x in (("board", BOARD, 352), ("alt", ALT, 672)):
        old = launch(h, mode, color)
        # Fit both windows fully on screen even when zoomed to 2x.
        for action, modifier, goal in (
            ("resize", "Super_L+Shift_L", Box(old.x, old.y, 256, 260)),
            ("drag", "Super_L", Box(x, 270, 256, 260)),
        ):
            h.move(*old.point(old.w - 48, old.h - 48))
            h.x("keydown", modifier, "mousedown", 1)
            h.move(*goal.point(goal.w - 48, goal.h - 48))

            image = at_box(h, color, goal)
            h.x("mouseup", 1, "keyup", modifier)
            if inspect_grabs:
                image.save(FRAMES / f"F4-{mode}-{action}.png")
                check_border(image, goal, PINK, 3)
            old = goal
        boxes.append(old)
    return boxes


def routing(name, config, pointer):
    with session(name, config) as h:
        sky = h.shot(name + "-sky") if not pointer else None
        left, right = pair(h)
        h.click(1, left.point(20, 20))
        h.key("a")
        h.expect("board.keys", "a")
        target = right.point(128, 40)
        h.move(*target)
        h.key("b")
        receiver = "alt.keys" if pointer else "board.keys"
        h.expect(receiver, "b" if pointer else "ab")
        h.move(5, 5)
        h.key("c")
        h.expect(receiver, "bc" if pointer else "abc")
        image = h.shot(name)
        left.check(locate(image, BOARD))
        right.check(locate(image, ALT))
        if sky is not None:
            check_unmarked(image, sky, image, (left, right))
        require(echoed(image, left) and echoed(image, right) == pointer,
                "visible letters disagree with the receiving clients")
        h.click(1, target)
        h.key("d")
        h.expect("alt.keys", "bcd" if pointer else "d")
        h.expect("board.keys", "a" if pointer else "abc")

        if pointer:
            # Move the left window under the stationary pointer using
            # only the camera keys. A real motion should then activate it.
            for _ in range(3):
                h.mod("Left")
            frame = at_box(h, BOARD, left.shift(300, 0))
            require(frame.getpixel((target[0] - 12, target[1])) == BOARD,
                    "camera did not bring the left client under the pointer")
            frame.save(FRAMES / "F2-stationary.png")
            h.key("e")
            h.expect("alt.keys", "bcde")
            h.move(target[0] + 4, target[1])
            h.key("f")
            h.expect("board.keys", "af")
        else:
            require(echoed(h.shot(name + "-clicked"), right), "clicked client did not show text")


def f2():
    routing("F2-pointer", None, True)
    routing("F2-click", CONFIG + 'k.activation("click")\n', False)
    routing("F2-omitted", CONFIG, False)
    return "typed across two windows and sky, verified pointer, click, omitted and stationary cases"


def f3():
    config = marked(PINK, 3) + 'k.bind("F7", "drag")\nk.bind("F8", "resize")\n'
    with session("F3", config) as h:
        lower = launch(h, "board", BOARD)
        upper = launch(h, "alt", ALT)
        exposed = lower.point(12, 360)
        other = upper.point(upper.w - 12, 360)
        overlap = lower.point(208, 360)
        image = h.shot("F3-before")
        require(image.getpixel(exposed) == BOARD and image.getpixel(overlap) == ALT,
                "expected partially overlapping windows")
        h.key("a")
        h.expect("alt.keys", "a")
        h.move(*exposed)
        h.key("b")
        h.expect("board.keys", "b")

        # Wait for a frame showing both activation and the typed letter.
        def hovered():
            image = h.screen()
            if image.getpixel(lower.point(-2, 30)) == PINK and echoed(image, lower):
                return image

        image = wait(hovered, "lower client did not show the letter and border")
        image.save(FRAMES / "F3-hover.png")
        require(image.getpixel(overlap) == ALT, "pointer activation raised the lower window")
        require(image.getpixel(lower.point(lower.w + 1, 360)) == ALT,
                "lower window border covered the upper window")

        # Sample while the button or key is down, before moving the window.
        for action, point, press, release, key, rgb in (
            ("click", exposed, "mousedown", "mouseup", 1, BOARD),
            ("right", other, "mousedown", "mouseup", 3, ALT),
            ("drag", exposed, "keydown", "keyup", "F7", BOARD),
            ("resize", other, "keydown", "keyup", "F8", ALT),
        ):
            h.move(*point)
            h.x(press, key)
            image = at_pixel(h, overlap, rgb)
            h.x(release, key)
            image.save(FRAMES / f"F3-{action}.png")
    return "hover sent text without raising, mouse presses and keyboard drag and resize raised"


def f4():
    with session("F4", marked(PINK, 3)) as h:
        h.wheel(4, CENTER)
        sky = h.shot("F4-sky")
        h.wheel(5, CENTER)
        left, right = pair(h, inspect_grabs=True)

        def inspect(name, zoom, active, rgb=PINK, width=3):
            image = h.shot("F4-" + name)
            left.zoom(CENTER, zoom).check(locate(image, BOARD))
            right.zoom(CENTER, zoom).check(locate(image, ALT))
            check_border(image, active.zoom(CENTER, zoom), rgb, width)
            return image

        inspect("1x", 1, right)
        h.move(*left.point(24, 24))
        at_pixel(h, left.point(-2, 24), PINK)
        inspect("switch", 1, left)
        h.wheel(5, CENTER)
        inspect("0.5x", 0.5, left)
        h.wheel(4, CENTER)
        h.wheel(4, CENTER)
        original = inspect("2x", 2, left)
        h.reload(marked(GREEN, 3))
        inspect("color", 2, left, GREEN)
        h.reload(marked(GREEN, 7))
        inspect("width", 2, left, GREEN, 7)
        h.reload(marked(GREEN, 0))
        unmarked = inspect("disabled", 2, left, GREEN, 0)
        check_unmarked(unmarked, sky, original, (left.zoom(CENTER, 2), right.zoom(CENTER, 2)))
    return ("exact border pixels during grabs and at 0.5x, 1x, 2x, live color, 3px to 7px to off, "
            + browser_border())


def f14():
    tagged = subprocess.run(["git", "show", "v0.1.0:config/default.lua"], cwd=ROOT,
                            capture_output=True, check=True, text=True)
    routing("F14", tagged.stdout, False)
    return "unmodified v0.1.0 config accepted, typing followed clicks, no border"
