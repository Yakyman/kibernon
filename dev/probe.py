"""A native GTK client with visible mouse targets, a menu and a scroll pane."""

import os
from pathlib import Path
import signal
import sys
import time


def record(key, value):
    path = folder / f"{mode}.{key}"
    temp = path.with_name(path.name + ".new")
    temp.write_text(str(value))
    temp.replace(path)


def terminal():
    """The terminal driver echoes the input, then delivers it here as a line."""
    def report_size(*_):
        columns, rows = os.get_terminal_size()
        record("size", f"{columns} {rows}")

    signal.signal(signal.SIGWINCH, report_size)
    report_size()
    print("Type here", flush=True)
    record("line", input())
    time.sleep(90)


def paint(cr, color):
    cr.set_source_rgb(*(v / 255 for v in color))
    cr.paint()


def panel(width, height, color, label):
    def draw(_, cr):
        paint(cr, color)
        cr.set_source_rgb(0.05, 0.08, 0.11)
        cr.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(13)
        cr.move_to(10, height / 2 + 5)
        cr.show_text(label)

    area = Gtk.DrawingArea()
    area.set_size_request(width, height)
    area.connect("draw", draw)
    return area


def controls(window, overlay):
    fixed = Gtk.Fixed()
    overlay.add_overlay(fixed)
    button = panel(72, 48, (51, 212, 141), "Click")
    button.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
    fixed.put(button, 80, 76)

    click = None

    def mark(_, cr):
        if click:
            x, y = click
            cr.set_source_rgb(1, 1, 1)
            cr.rectangle(x - 3, y - 3, 6, 6)
            cr.fill()

    button.connect("draw", mark)

    def press(widget, event):
        nonlocal click
        if event.button == 1:
            click = event.x, event.y
            widget.queue_draw()
            record("click", f"{event.x} {event.y}")
        if event.button == 3:
            menu = Gtk.Menu()
            menu.set_reserve_toggle_size(False)
            menu.attach_to_widget(widget, None)
            item = Gtk.MenuItem()
            item.add(panel(152, 52, (251, 207, 37), "Select item"))
            item.connect("activate", lambda _: record("selection", "yes"))
            menu.append(item)
            menu.show_all()
            rect = Gdk.Rectangle()
            rect.width = widget.get_allocated_width()
            rect.height = widget.get_allocated_height()
            menu.popup_at_rect(widget.get_window(), rect, Gdk.Gravity.SOUTH_WEST,
                               Gdk.Gravity.NORTH_WEST, event)
        return True

    button.connect("button-press-event", press)

    # Unlike the upper-left widget, this one falls outside the unscaled
    # surface bounds when zoomed in around its lower-right corner.
    edge = panel(56, 40, (60, 174, 251), "Edge")
    edge.set_halign(Gtk.Align.END)
    edge.set_valign(Gtk.Align.END)
    edge.set_margin_end(48)
    edge.set_margin_bottom(48)
    edge.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
    edge.connect("button-press-event",
                 lambda _, e: record("edge", f"{e.x} {e.y}"))
    overlay.add_overlay(edge)

    entry = Gtk.Entry()
    entry.set_width_chars(12)
    entry.connect("changed", lambda widget: record("entry", widget.get_text()))
    fixed.put(entry, 184, 80)

    scroll = Gtk.ScrolledWindow()
    scroll.set_overlay_scrolling(False)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.ALWAYS)
    scroll.set_size_request(264, 112)
    rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    for i in range(32):
        row = panel(220, 24, (198, 74 + i * 5, 231 - i * 6), f"Row {i + 1}")
        rows.pack_start(row, False, False, 0)
    scroll.add(rows)
    scroll.get_vadjustment().connect("value-changed", lambda a: record("offset", a.get_value()))
    fixed.put(scroll, 80, 156)
    window.set_focus(None)


def reference(widget, cr):
    """Send the same opaque image to the widget and to a lossless reference file."""
    import numpy as np

    width = widget.get_allocated_width()
    height = widget.get_allocated_height()
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    buf = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape(height, width, 4)
    y, x = np.indices((height, width))
    buf[:, :, 0] = (x * 97 + y * 19) % 256
    buf[:, :, 1] = (x ^ y) % 256
    buf[:, :, 2] = ((x + y) % 2) * 255
    buf[(x < 8) | (x >= width - 8) | (y < 8) | (y >= height - 8), :3] = [91, 65, 39]
    surface.mark_dirty()
    cr.set_source_surface(surface, 0, 0)
    cr.paint()
    surface.write_to_png(str(folder / "sent.tmp"))
    (folder / "sent.tmp").replace(folder / "sent.png")


def dialog(parent):
    window = Gtk.Dialog(title="Sample dialog", transient_for=parent, modal=True)
    window.set_decorated(False)
    box = window.get_content_area()
    box.add(panel(240, 80, (176, 98, 224), "Dialog"))
    entry = Gtk.Entry()
    entry.connect("changed", lambda widget: record("dialog", widget.get_text()))
    box.add(entry)
    window.show_all()
    entry.grab_focus()


def board():
    window = Gtk.Window()
    window.set_decorated(False)
    if mode == "fixed":
        window.set_default_size(720, 480)
        window.set_resizable(False)
    else:
        window.set_default_size(400, 300)
    window.connect("destroy", lambda _: (record("closed", "yes"), Gtk.main_quit()))

    def state(_, event):
        if event.new_window_state & Gdk.WindowState.FULLSCREEN:
            record("fullscreen", "yes")
        return False

    window.connect("window-state-event", state)
    window.connect("size-allocate", lambda _, size: record("size", f"{size.width} {size.height}"))

    overlay = Gtk.Overlay()
    window.add(overlay)
    area = Gtk.DrawingArea()
    overlay.add(area)
    if mode == "pixels":
        area.connect("draw", reference)
    else:
        letters = []
        echo = os.environ.get("KIBERNON_TEST_KEYS")

        def draw(_, cr):
            paint(cr, (39, 65, 91) if mode in ("board", "fixed") else (206, 70, 55))
            if echo:
                cr.set_source_rgb(1, 1, 1)
                cr.set_font_size(28)
                cr.move_to(12, 36)
                cr.show_text("".join(letters))

        def key(_, event):
            if event.keyval == Gdk.KEY_F3:
                dialog(window)
            if Gdk.KEY_a <= event.keyval <= Gdk.KEY_z and not (
                event.state & Gtk.accelerator_get_default_mod_mask()
            ):
                letters.append(chr(event.keyval))
                record("keys", "".join(letters))
                if echo:
                    area.queue_draw()
            return False

        window.connect("key-press-event", key)
        area.connect("draw", draw)
        if mode == "board":
            controls(window, overlay)
    window.show_all()
    window.set_focus(None)


def load():
    """n adds a distinct toplevel. Space starts continuous repainting on all."""
    windows = []
    frames = 0
    ticks = []

    def tick(_, clock):
        nonlocal frames
        frames += 1
        if frames <= 100:
            ticks.append(time.monotonic_ns())
        for window in windows:
            window.queue_draw()
        if frames == 100:
            record("repaints", "\n".join(map(str, ticks)))
        return True

    def draw(widget, cr, index):
        paint(cr, (20 + 7 * index, 88, 176))
        cr.rectangle(32, 32, widget.get_allocated_width() - 64, widget.get_allocated_height() - 64)
        cr.clip()
        red = 50 + (frames * 5 + index) % 200 if frames else index
        paint(cr, (red, 158, 98))

    def key(widget, event):
        if event.keyval == Gdk.KEY_n:
            add()
        elif event.keyval == Gdk.KEY_space:
            widget.add_tick_callback(tick)
        return True

    def add():
        window = Gtk.Window()
        window.set_decorated(False)
        window.set_default_size(400, 300)
        window.connect("key-press-event", key)
        area = Gtk.DrawingArea()
        area.connect("draw", draw, len(windows))
        window.add(area)
        windows.append(window)
        window.show_all()
        record("count", len(windows))

    add()


if __name__ == "__main__":
    folder = Path(os.environ["KIBERNON_TEST_DIR"])
    mode = sys.argv[1]
    record("socket", os.environ["WAYLAND_DISPLAY"])
    if mode == "terminal":
        terminal()
        sys.exit()

    if mode == "load":
        # Capture only this client's Wayland protocol, independently of the host.
        with open(folder / "callbacks.log", "w") as stream:
            os.dup2(stream.fileno(), 2)
        os.environ["WAYLAND_DEBUG"] = "client"
    import cairo
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    settings = Gtk.Settings.get_default()
    settings.set_property("gtk-enable-animations", False)
    settings.set_property("gtk-cursor-blink", False)
    css = Gtk.CssProvider()
    css.load_from_data(b"menu, menuitem, window.popup, decoration {"
                       b" padding: 0; margin: 0; border: 0; box-shadow: none; }")
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 900)
    if mode == "load":
        load()
    else:
        board()
    Gtk.main()
