use kibernon::space::WindowId;
use smithay::{
    delegate_xdg_shell,
    desktop::{
        PopupKeyboardGrab, PopupKind, PopupPointerGrab, PopupUngrabStrategy,
        find_popup_root_surface, get_popup_toplevel_coords,
    },
    input::{Seat, pointer::Focus},
    reexports::{
        wayland_protocols::xdg::shell::server::xdg_toplevel::ResizeEdge,
        wayland_server::protocol::{wl_seat::WlSeat, wl_surface::WlSurface},
    },
    utils::{IsAlive, SERIAL_COUNTER, Serial},
    wayland::shell::xdg::{
        PopupSurface, PositionerState, ToplevelSurface, XdgShellHandler, XdgShellState,
    },
};

use crate::server::Server;

impl Server {
    pub fn raise_and_focus(&mut self, id: Option<WindowId>) {
        if let Some(id) = id {
            self.space.raise(id);
            self.dirty = true;
        }
        self.focus(id);
    }

    pub fn focus(&mut self, id: Option<WindowId>) {
        if id.is_some() && self.space.focus == id {
            return;
        }
        // A menu can hold the keyboard even after a new client has mapped.
        // Dismiss it before transferring focus to the new toplevel.
        self.end_popup_grab();
        self.space.focus = id;
        for view in &self.space.stack {
            if !view.window.bbox().is_empty() && view.window.set_activated(id == Some(view.id)) {
                view.toplevel().send_pending_configure();
            }
        }
        let surface = id
            .and_then(|id| self.space.view(id))
            .map(|view| view.root().clone());
        self.seat
            .get_keyboard()
            .unwrap()
            .set_focus(self, surface, SERIAL_COUNTER.next_serial());
        self.dirty = true;
    }

    fn focus_next(&mut self) {
        let next = self
            .space
            .stack
            .iter()
            .rev()
            .find(|view| view.window.alive() && !view.window.bbox().is_empty())
            .map(|view| view.id);
        self.focus(next);
    }

    pub fn shell_commit(&mut self, root: &WlSurface, attached: bool) {
        if let Some(view) = self.space.find(root) {
            let id = view.id;
            let previous = view.window.bbox();
            let mapped = !previous.is_empty();
            view.window.on_commit();
            if !mapped && !view.toplevel().is_initial_configure_sent() {
                view.toplevel().send_configure();
            }
            let size = view.window.geometry().size;
            if !size.is_empty() {
                // A synchronized subsurface or viewport can resize the tree
                // without a new buffer on the root surface.
                let repainted = attached || previous != view.window.bbox();
                self.committed_size(id, size, repainted);
                if !mapped {
                    self.raise_and_focus(Some(id));
                }
            } else if mapped {
                view.toplevel().reset_initial_configure_sent();
                self.space.unmap(id);
                self.forget_window(id);
                if self.space.focus == Some(id) {
                    self.focus_next();
                }
            }
        } else {
            self.popups.commit(root);
            if let Some(PopupKind::Xdg(popup)) = self.popups.find_popup(root)
                && !popup.is_initial_configure_sent()
                && let Err(err) = popup.send_configure()
            {
                eprintln!("Could not configure popup: {err}");
            }
        }
    }

    fn constrain(&self, popup: &PopupSurface, positioner: PositionerState) {
        let kind = PopupKind::Xdg(popup.clone());
        let Ok(root) = find_popup_root_surface(&kind) else {
            return;
        };
        let Some(view) = self.space.find(&root) else {
            return;
        };
        // XDG positions are relative to the parent's window geometry,
        // including every parent popup between this one and its toplevel.
        let mut visible = self.space.projection(view).visible(self.space.camera.size);
        visible.loc -= (view.window.geometry().loc + get_popup_toplevel_coords(&kind)).to_f64();
        popup.with_pending_state(|pending| {
            pending.geometry = positioner.get_unconstrained_geometry(visible.to_i32_round());
            pending.positioner = positioner;
        });
    }
}

impl XdgShellHandler for Server {
    fn xdg_shell_state(&mut self) -> &mut XdgShellState {
        &mut self.shell
    }

    fn new_toplevel(&mut self, surface: ToplevelSurface) {
        let placement = self.space.add(surface.clone());
        surface.with_pending_state(|state| state.size = Some(placement.size));
    }

    fn toplevel_destroyed(&mut self, surface: ToplevelSurface) {
        if let Some(view) = self.space.find(surface.wl_surface()) {
            let id = view.id;
            let focused = self.space.focus == Some(id);
            self.space.remove(id);
            self.forget_window(id);
            if focused {
                self.focus_next();
            }
            self.dirty = true;
        }
    }

    fn move_request(&mut self, surface: ToplevelSurface, seat: WlSeat, serial: Serial) {
        self.client_grab(&surface, &seat, serial, None);
    }

    fn resize_request(
        &mut self,
        surface: ToplevelSurface,
        seat: WlSeat,
        serial: Serial,
        edges: ResizeEdge,
    ) {
        self.client_grab(&surface, &seat, serial, Some(edges));
    }

    fn new_popup(&mut self, surface: PopupSurface, positioner: PositionerState) {
        self.constrain(&surface, positioner);
        let _ = self.popups.track_popup(PopupKind::Xdg(surface));
    }

    fn reposition_request(
        &mut self,
        surface: PopupSurface,
        positioner: PositionerState,
        token: u32,
    ) {
        self.constrain(&surface, positioner);
        surface.send_repositioned(token);
    }

    fn popup_destroyed(&mut self, _: PopupSurface) {
        self.dirty = true;
    }

    fn grab(&mut self, surface: PopupSurface, seat: WlSeat, serial: Serial) {
        let Some(seat) = Seat::<Self>::from_resource(&seat) else {
            return;
        };
        let popup = PopupKind::Xdg(surface.clone());
        let Ok(root) = find_popup_root_surface(&popup) else {
            return;
        };
        if self.space.find(&root).map(|view| view.id) != self.space.focus
            || self.space.focus.is_none()
        {
            surface.send_popup_done();
            return;
        }
        let Ok(mut grab) = self.popups.grab_popup(root, popup, &seat, serial) else {
            return;
        };
        let keyboard = seat.get_keyboard().unwrap();
        let pointer = seat.get_pointer().unwrap();
        let previous = grab.previous_serial().unwrap_or(serial);
        if (keyboard.is_grabbed() && !keyboard.has_grab(serial) && !keyboard.has_grab(previous))
            || (pointer.is_grabbed() && !pointer.has_grab(serial) && !pointer.has_grab(previous))
        {
            grab.ungrab(PopupUngrabStrategy::All);
            return;
        }
        keyboard.set_focus(self, grab.current_grab(), serial);
        keyboard.set_grab(self, PopupKeyboardGrab::new(&grab), serial);
        pointer.set_grab(self, PopupPointerGrab::new(&grab), serial, Focus::Keep);
        self.popup_grab = Some(grab);
    }
}

delegate_xdg_shell!(Server);
