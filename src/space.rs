mod expansion;
mod fade;
mod projection;

pub use fade::Fade;
pub use projection::Projection;

use std::collections::HashSet;

use smithay::{
    desktop::{Window, WindowSurfaceType},
    reexports::wayland_server::protocol::wl_surface::WlSurface,
    utils::{Physical, Serial, Size},
    wayland::{
        compositor::with_states,
        shell::xdg::{ToplevelSurface, XdgToplevelSurfaceData},
    },
};

use crate::{
    camera::{Camera, Screen, World},
    engine::{self, Engine, Placement},
};

pub type WindowId = u64;

pub struct View {
    pub id: WindowId,
    pub window: Window,
}

impl View {
    pub fn toplevel(&self) -> &ToplevelSurface {
        self.window.toplevel().expect("Wayland window")
    }

    pub fn committed_serial(&self) -> Option<Serial> {
        with_states(self.root(), |states| {
            states
                .data_map
                .get::<XdgToplevelSurfaceData>()?
                .lock()
                .unwrap()
                .current_serial
        })
    }

    pub fn root(&self) -> &WlSurface {
        self.toplevel().wl_surface()
    }
}

pub struct Space {
    pub camera: Camera,
    pub focus: Option<WindowId>,
    pub stack: Vec<View>,
    engine: Box<dyn Engine>,
    expansion: Option<expansion::Expansion>,
    next_id: WindowId,
}

impl Space {
    pub fn new(name: &str, size: Size<i32, Physical>) -> Option<Self> {
        Some(Self {
            camera: Camera::new(size),
            focus: None,
            stack: Vec::new(),
            engine: engine::start(name)?,
            next_id: 1,
            expansion: None,
        })
    }

    pub fn add(&mut self, toplevel: ToplevelSurface) -> Placement {
        let id = self.next_id;
        self.next_id += 1;
        self.stack.push(View {
            id,
            window: Window::new_wayland_window(toplevel),
        });
        self.engine.place(id, self.camera.center())
    }

    pub fn remove(&mut self, id: WindowId) {
        self.removing(id);
        self.stack.retain(|v| v.id != id);
        self.engine.remove(id);
        if self.focus == Some(id) {
            self.focus = None;
        }
    }

    pub fn raise(&mut self, id: WindowId) {
        let Some(index) = self.stack.iter().position(|v| v.id == id) else {
            return;
        };
        if index + 1 == self.stack.len() {
            return;
        }
        // Lift the window with its transients, preserving the order within
        // the group even when an unrelated client was above a dialog.
        let mut raised = HashSet::from([self.stack[index].root().clone()]);
        for view in &self.stack[index + 1..] {
            if view
                .toplevel()
                .parent()
                .is_some_and(|p| raised.contains(&p))
            {
                raised.insert(view.root().clone());
            }
        }
        self.stack[index..].sort_by_key(|v| raised.contains(v.root()));
    }

    pub fn view(&self, id: WindowId) -> Option<&View> {
        self.stack.iter().find(|v| v.id == id)
    }

    pub fn find(&self, root: &WlSurface) -> Option<&View> {
        self.stack.iter().find(|v| v.root() == root)
    }

    pub fn placement(&self, id: WindowId) -> Placement {
        self.engine.get(id)
    }

    pub fn update(&mut self, id: WindowId, placement: Placement) {
        self.engine.update(id, placement);
    }
}

pub struct Hit {
    pub id: WindowId,
    pub surface: WlSurface,
    pub origin: World,
    pub point: World,
}

impl Space {
    pub fn projection(&self, view: &View) -> Projection {
        let geometry = self.geometry(view);
        let placement = self.placement(view.id);
        let mut camera = self.camera;
        if let Some(expansion) = &self.expansion {
            if expansion.id == view.id && !geometry.size.is_empty() {
                return Projection::expanding(
                    camera.size,
                    expansion.floating,
                    geometry,
                    expansion.position,
                );
            }
            // Windows above an expanded surface (including its dialogs) share
            // its 1:1 view. Keep the center and the real camera untouched.
            if camera.zoom != 1.0
                && self
                    .stack
                    .iter()
                    .rev()
                    .take_while(|v| v.id != expansion.id)
                    .any(|v| v.id == view.id)
            {
                let center = camera.size.to_f64().to_point().downscale(2.0);
                let factor = 1.0 + expansion.position * (1.0 / camera.zoom - 1.0);
                camera.zoom_at(center, factor);
            }
        }
        Projection::floating(camera, placement.location, geometry.loc.to_f64())
    }

    pub fn hit(&self, pixel: Screen) -> Option<Hit> {
        self.stack.iter().rev().find_map(|view| {
            let local = self.projection(view).local(pixel);
            let (surface, offset) = view.window.surface_under(local, WindowSurfaceType::ALL)?;
            // Smithay subtracts the surface origin from the event location.
            // Keep that origin fixed across scale changes, even for a button grab.
            let root = self.placement(view.id).location - view.window.geometry().loc.to_f64();
            Some(Hit {
                id: view.id,
                surface,
                origin: root + offset.to_f64(),
                point: root + local,
            })
        })
    }
}
