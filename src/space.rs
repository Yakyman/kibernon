mod projection;

pub use projection::Projection;

use smithay::{
    desktop::{Window, WindowSurfaceType},
    reexports::wayland_server::protocol::wl_surface::WlSurface,
    utils::{Physical, Size},
    wayland::shell::xdg::ToplevelSurface,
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

    pub fn root(&self) -> &WlSurface {
        self.toplevel().wl_surface()
    }
}

pub struct Space {
    pub camera: Camera,
    pub focus: Option<WindowId>,
    pub stack: Vec<View>,
    engine: Box<dyn Engine>,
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
        self.stack.retain(|v| v.id != id);
        self.engine.remove(id);
        if self.focus == Some(id) {
            self.focus = None;
        }
    }

    pub fn raise(&mut self, id: WindowId) {
        if let Some(index) = self.stack.iter().position(|v| v.id == id) {
            self.stack[index..].rotate_left(1);
        }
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
        let margin = view.window.geometry().loc.to_f64();
        Projection::floating(self.camera, self.placement(view.id).location, margin)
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
