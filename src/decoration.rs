//! Negotiate undecorated client content. Kibernon has no title bar to draw.

use smithay::{
    delegate_kde_decoration, delegate_xdg_decoration,
    reexports::{
        wayland_protocols::xdg::decoration::zv1::server::zxdg_toplevel_decoration_v1::Mode,
        wayland_protocols_misc::server_decoration::server::{
            org_kde_kwin_server_decoration::{Mode as KdeMode, OrgKdeKwinServerDecoration},
            org_kde_kwin_server_decoration_manager::Mode as DefaultMode,
        },
        wayland_server::{DisplayHandle, WEnum, protocol::wl_surface::WlSurface},
    },
    wayland::shell::{
        kde::decoration::{KdeDecorationHandler, KdeDecorationState},
        xdg::{
            ToplevelSurface,
            decoration::{XdgDecorationHandler, XdgDecorationState},
        },
    },
};

use crate::server::Server;

pub fn register(display: &DisplayHandle) -> KdeDecorationState {
    XdgDecorationState::new::<Server>(display);
    KdeDecorationState::new::<Server>(display, DefaultMode::Server)
}

fn configure(window: ToplevelSurface) {
    window.with_pending_state(|state| state.decoration_mode = Some(Mode::ServerSide));
    // The first configure goes out with the initial size, after the empty commit.
    if window.is_initial_configure_sent() {
        window.send_configure();
    }
}

impl XdgDecorationHandler for Server {
    fn new_decoration(&mut self, window: ToplevelSurface) {
        configure(window);
    }

    fn request_mode(&mut self, window: ToplevelSurface, _: Mode) {
        configure(window);
    }

    fn unset_mode(&mut self, window: ToplevelSurface) {
        configure(window);
    }
}

impl KdeDecorationHandler for Server {
    fn kde_decoration_state(&self) -> &KdeDecorationState {
        &self.kde_decoration
    }

    fn new_decoration(&mut self, _: &WlSurface, decoration: &OrgKdeKwinServerDecoration) {
        decoration.mode(KdeMode::Server);
    }

    fn request_mode(&mut self, _: &WlSurface, _: &OrgKdeKwinServerDecoration, _: WEnum<KdeMode>) {
        // The mode never changes. Echoing a client's preference can start a feedback loop.
    }
}

delegate_xdg_decoration!(Server);
delegate_kde_decoration!(Server);
