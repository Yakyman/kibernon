mod grab;

use std::{
    collections::{HashMap, HashSet},
    time::Instant,
};

use kibernon::{
    camera::{Screen, World},
    config::{Action, Activation, Control},
    space::WindowId,
};
use smithay::{
    backend::input::{
        AbsolutePositionEvent, Axis, ButtonState, Event, InputBackend, InputEvent, KeyState,
        KeyboardKeyEvent, Keycode, PointerAxisEvent, PointerButtonEvent,
    },
    desktop::PopupUngrabStrategy,
    input::{
        keyboard::FilterResult,
        pointer::{AxisFrame, ButtonEvent, MotionEvent},
    },
    reexports::wayland_server::protocol::wl_surface::WlSurface,
    utils::SERIAL_COUNTER,
};

use crate::server::Server;
use grab::{Anchor, Grab};

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Trigger {
    Key(Keycode),
    Button(u32),
    Wheel,
}

pub struct Input {
    pixel: Screen,
    time: u32,
    hover: Option<(WlSurface, World)>,
    buttons: HashSet<u32>,
    consumed: HashSet<Trigger>,
    grab: Option<Grab>,
    anchors: HashMap<WindowId, Anchor>,
}

impl Input {
    pub fn new(pixel: Screen) -> Self {
        Self {
            pixel,
            time: 0,
            hover: None,
            buttons: HashSet::new(),
            consumed: HashSet::new(),
            grab: None,
            anchors: HashMap::new(),
        }
    }
}

impl Server {
    pub fn input_event<I: InputBackend>(&mut self, event: InputEvent<I>) {
        match event {
            InputEvent::Keyboard { event, .. } => {
                self.input.time = event.time_msec();
                self.key(event.key_code(), event.state());
            }
            InputEvent::PointerMotionAbsolute { event, .. } => {
                self.input.time = event.time_msec();
                let pixel = Screen::from((event.x(), event.y()));
                let moved = self.input.pixel != pixel;
                self.input.pixel = pixel;
                self.update_grab();
                if moved
                    && self.config.activation == Activation::Pointer
                    && self.input.grab.is_none()
                    && !self.seat.get_pointer().unwrap().is_grabbed()
                    && let Some(hit) = self.space.hit(pixel)
                {
                    self.focus(Some(hit.id));
                }
                self.refresh_pointer();
            }
            InputEvent::PointerButton { event, .. } => {
                self.input.time = event.time_msec();
                self.button(event.button_code(), event.state());
            }
            InputEvent::PointerAxis { event, .. } => {
                self.input.time = event.time_msec();
                self.scroll::<I>(event);
            }
            _ => (),
        }
    }

    // A new surface or a movement of the scene can change the pointer target
    // under a stationary cursor. Only real motion can transfer keyboard focus.
    pub fn refresh_pointer(&mut self) {
        let pointer = self.seat.get_pointer().unwrap();
        let pixel = self.input.pixel;
        let hit = if self.input.grab.is_some() {
            None
        } else {
            self.space.hit(pixel)
        };
        let world = hit
            .as_ref()
            .map_or_else(|| self.space.camera.world(pixel), |hit| hit.point);
        let focus = hit.map(|hit| (hit.surface, hit.origin));
        if self.input.hover == focus && pointer.current_location() == world {
            return;
        }
        self.input.hover = focus.clone();
        let event = MotionEvent {
            location: world,
            time: self.input.time,
            serial: SERIAL_COUNTER.next_serial(),
        };
        pointer.motion(self, focus, &event);
        pointer.frame(self);
    }

    fn key(&mut self, code: Keycode, state: KeyState) {
        let trigger = Trigger::Key(code);
        let keyboard = self.seat.get_keyboard().unwrap();
        let actions = keyboard.input(
            self,
            code,
            state,
            SERIAL_COUNTER.next_serial(),
            self.input.time,
            |server, mods, key| {
                if state == KeyState::Released {
                    if server.input.consumed.remove(&trigger) {
                        return FilterResult::Intercept(Vec::new());
                    }
                } else if let Some(sym) = key.raw_latin_sym_or_raw_current_sym()
                    && let Some(actions) = server.config.actions(mods, Control::Key(sym))
                {
                    server.input.consumed.insert(trigger);
                    return FilterResult::Intercept(actions);
                }
                FilterResult::Forward
            },
        );
        if state == KeyState::Released {
            self.end_grab(trigger);
        } else if let Some(actions) = actions {
            self.execute(trigger, actions, 1.0);
        }
    }

    fn button(&mut self, button: u32, state: ButtonState) {
        let trigger = Trigger::Button(button);
        let pointer = self.seat.get_pointer().unwrap();
        if state == ButtonState::Pressed {
            self.input.buttons.insert(button);
            self.refresh_pointer();
            let mods = self.seat.get_keyboard().unwrap().modifier_state();
            if let Some(actions) = self.config.actions(&mods, Control::Button(button)) {
                self.input.consumed.insert(trigger);
                self.execute(trigger, actions, 1.0);
                return;
            }
            if !pointer.is_grabbed() && self.input.grab.is_none() {
                self.raise_and_focus(self.space.hit(self.input.pixel).map(|hit| hit.id));
            }
        } else {
            self.input.buttons.remove(&button);
            self.end_grab(trigger);
            if self.input.consumed.remove(&trigger) {
                return;
            }
        }
        let event = ButtonEvent {
            button,
            state,
            time: self.input.time,
            serial: SERIAL_COUNTER.next_serial(),
        };
        pointer.button(self, &event);
        pointer.frame(self);
    }

    fn scroll<I: InputBackend>(&mut self, event: I::PointerAxisEvent) {
        self.refresh_pointer();
        let mods = self.seat.get_keyboard().unwrap().modifier_state();
        let mut frame = AxisFrame::new(event.time_msec()).source(event.source());
        let mut forward = false;
        for axis in [Axis::Vertical, Axis::Horizontal] {
            let v120 = event.amount_v120(axis);
            let amount = event
                .amount(axis)
                .unwrap_or_else(|| v120.unwrap_or_default() / 8.0);
            if amount == 0.0 {
                continue;
            }
            let control = match (axis, amount < 0.0) {
                (Axis::Vertical, true) => Control::WheelUp,
                (Axis::Vertical, false) => Control::WheelDown,
                (Axis::Horizontal, true) => Control::WheelLeft,
                (Axis::Horizontal, false) => Control::WheelRight,
            };
            if let Some(actions) = self.config.actions(&mods, control) {
                let steps = v120.map_or(1.0, |v| v.abs() / 120.0);
                self.execute(Trigger::Wheel, actions, steps);
            } else {
                forward = true;
                frame = frame.value(axis, amount);
                if let Some(v120) = v120 {
                    frame = frame.v120(axis, v120.round() as i32);
                }
            }
        }
        if forward {
            let pointer = self.seat.get_pointer().unwrap();
            pointer.axis(self, frame);
            pointer.frame(self);
        }
    }

    fn execute(&mut self, trigger: Trigger, actions: Vec<Action>, steps: f64) {
        for action in actions {
            match action {
                Action::Move(..)
                | Action::Zoom(_)
                | Action::Pan(_)
                | Action::Drag
                | Action::Resize
                    if self.space.expanded().is_some() =>
                {
                    continue;
                }
                Action::Expand => {
                    if let Some(id) = self.space.focus
                        && self.space.expanded().is_none()
                    {
                        self.finish_grab();
                        self.input.anchors.remove(&id);
                        self.space
                            .expand(Instant::now(), self.config.expand_duration);
                        self.dirty = true;
                    }
                }
                Action::Restore => {
                    if let Some(id) = self
                        .space
                        .restore(Instant::now(), self.config.expand_duration)
                    {
                        self.focus(Some(id));
                        self.dirty = true;
                    }
                }
                Action::Zoom(factor) => {
                    self.space
                        .camera
                        .zoom_at(self.input.pixel, factor.powf(steps));
                    self.dirty = true;
                }
                Action::Move(x, y) => {
                    self.space.camera.advance((x * steps, y * steps).into());
                    self.dirty = true;
                }
                Action::Pan(speed) => self.start_pan(trigger, speed),
                Action::Drag | Action::Resize => {
                    if let Some(hit) = self.space.hit(self.input.pixel) {
                        self.start_window_grab(trigger, hit.id, action == Action::Resize, None);
                    }
                }
                Action::Layout => {
                    let keyboard = self.seat.get_keyboard().unwrap();
                    keyboard.with_xkb_state(self, |mut state| state.cycle_next_layout());
                }
                Action::Spawn(argv) => self.spawn(&argv),
                Action::Close => {
                    if let Some(view) = self.space.focus.and_then(|id| self.space.view(id)) {
                        view.toplevel().send_close();
                    }
                }
                Action::Quit => self.quit = true,
            }
        }
        self.refresh_pointer();
    }

    pub fn end_popup_grab(&mut self) {
        let Some(mut popup) = self.popup_grab.take() else {
            return;
        };
        if !popup.has_ended() {
            popup.ungrab(PopupUngrabStrategy::All);
        }
        let pointer = self.seat.get_pointer().unwrap();
        if pointer.has_grab(popup.serial()) {
            // Releasing the popup pointer grab releases its keyboard grab too.
            pointer.unset_grab(self, SERIAL_COUNTER.next_serial(), self.input.time);
        }
    }

    pub fn release_inputs(&mut self) {
        for key in self.seat.get_keyboard().unwrap().pressed_keys() {
            self.key(key, KeyState::Released);
        }
        for button in self.input.buttons.clone() {
            self.button(button, ButtonState::Released);
        }
    }
}
