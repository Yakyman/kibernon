use kibernon::{
    camera::{Screen, World},
    engine::Placement,
    space::WindowId,
};
use smithay::{
    input::Seat,
    reexports::{
        wayland_protocols::xdg::shell::server::xdg_toplevel::{ResizeEdge, State},
        wayland_server::{Resource, protocol::wl_seat::WlSeat},
    },
    utils::{Logical, Serial, Size},
    wayland::{
        compositor::with_states,
        shell::xdg::{SurfaceCachedState, ToplevelSurface, XdgToplevelSurfaceData},
    },
};

use super::Trigger;
use crate::server::Server;

type Dimensions = Size<i32, Logical>;

#[derive(Clone, Copy)]
struct Edges {
    x: i32,
    y: i32,
}

impl Edges {
    fn nearest(point: World, placement: Placement) -> Self {
        let local = point - placement.location;
        Self {
            x: if local.x * 2.0 < f64::from(placement.size.w) {
                -1
            } else {
                1
            },
            y: if local.y * 2.0 < f64::from(placement.size.h) {
                -1
            } else {
                1
            },
        }
    }

    fn requested(
        self,
        size: Dimensions,
        delta: World,
        min: Dimensions,
        max: Dimensions,
    ) -> Dimensions {
        let adjust = |start: i32, sign: i32, delta: f64, min: i32, max: i32| {
            let value = (f64::from(start) + f64::from(sign) * delta).round() as i32;
            let limit = if max > 0 { max } else { i32::MAX };
            value.min(limit).max(min).max(1)
        };
        (
            adjust(size.w, self.x, delta.x, min.w, max.w),
            adjust(size.h, self.y, delta.y, min.h, max.h),
        )
            .into()
    }

    fn anchor(self, placement: &mut Placement, size: Dimensions) {
        if self.x < 0 {
            placement.location.x += f64::from(placement.size.w - size.w);
        }
        if self.y < 0 {
            placement.location.y += f64::from(placement.size.h - size.h);
        }
    }
}

impl From<ResizeEdge> for Edges {
    fn from(edge: ResizeEdge) -> Self {
        use ResizeEdge::*;
        Self {
            x: match edge {
                Left | TopLeft | BottomLeft => -1,
                Right | TopRight | BottomRight => 1,
                _ => 0,
            },
            y: match edge {
                Top | TopLeft | TopRight => -1,
                Bottom | BottomLeft | BottomRight => 1,
                _ => 0,
            },
        }
    }
}

// A client can commit a different size (e.g. a whole number of terminal
// cells), and can acknowledge the final configure after the button is up.
pub(super) struct Anchor {
    edges: Edges,
    final_serial: Option<Serial>,
}

#[derive(Clone, Copy)]
enum Operation {
    Pan {
        from: Screen,
        origin: World,
        speed: f64,
    },
    Drag {
        id: WindowId,
        offset: World,
    },
    Resize {
        id: WindowId,
        from: World,
        size: Dimensions,
        edges: Edges,
    },
}

#[derive(Clone, Copy)]
pub(super) struct Grab {
    trigger: Trigger,
    operation: Operation,
}

impl Server {
    pub(super) fn start_pan(&mut self, trigger: Trigger, speed: f64) {
        self.input.grab.get_or_insert(Grab {
            trigger,
            operation: Operation::Pan {
                from: self.input.pixel,
                origin: self.space.camera.origin,
                speed,
            },
        });
    }

    pub(super) fn start_window_grab(
        &mut self,
        trigger: Trigger,
        id: WindowId,
        resize: bool,
        edge: Option<ResizeEdge>,
    ) {
        if self.input.grab.is_some() {
            return;
        }
        self.raise_and_focus(Some(id));
        let placement = self.space.placement(id);
        let from = self.space.camera.world(self.input.pixel);
        let operation = if resize {
            let edges = edge
                .map(Edges::from)
                .unwrap_or_else(|| Edges::nearest(from, placement));
            let top = self.space.view(id).unwrap().toplevel();
            top.with_pending_state(|state| state.states.set(State::Resizing));
            top.send_pending_configure();
            self.input.anchors.insert(
                id,
                Anchor {
                    edges,
                    final_serial: None,
                },
            );
            Operation::Resize {
                id,
                from,
                size: placement.size,
                edges,
            }
        } else {
            Operation::Drag {
                id,
                offset: from - placement.location,
            }
        };
        self.input.grab = Some(Grab { trigger, operation });
    }

    pub fn client_grab(
        &mut self,
        surface: &ToplevelSurface,
        seat: &WlSeat,
        serial: Serial,
        resize: Option<ResizeEdge>,
    ) {
        let Some(pointer) = Seat::<Self>::from_resource(seat).and_then(|seat| seat.get_pointer())
        else {
            return;
        };
        let Some(start) = pointer.grab_start_data() else {
            return;
        };
        let Some((focus, _)) = start.focus else {
            return;
        };
        let Some(view) = self.space.find(surface.wl_surface()) else {
            return;
        };
        if pointer.has_grab(serial)
            && focus.id().same_client_as(&surface.wl_surface().id())
            && self.input.buttons.contains(&start.button)
            && self.space.focus == Some(view.id)
        {
            self.start_window_grab(
                Trigger::Button(start.button),
                view.id,
                resize.is_some(),
                resize,
            );
        }
    }

    pub(super) fn update_grab(&mut self) {
        let Some(grab) = self.input.grab else { return };
        let pixel = self.input.pixel;
        let point = self.space.camera.world(pixel);
        match grab.operation {
            Operation::Pan {
                from,
                origin,
                speed,
            } => {
                let delta = (from - pixel).upscale(speed);
                self.space.camera.origin = origin + delta.to_logical(self.space.camera.zoom);
            }
            Operation::Drag { id, offset } => {
                let mut placement = self.space.placement(id);
                placement.location = point - offset;
                self.space.update(id, placement);
            }
            Operation::Resize {
                id,
                from,
                size,
                edges,
            } => {
                let Some(view) = self.space.view(id) else {
                    return;
                };
                let size = with_states(view.root(), |states| {
                    let mut guard = states.cached_state.get::<SurfaceCachedState>();
                    let limits = guard.current();
                    edges.requested(size, point - from, limits.min_size, limits.max_size)
                });
                view.toplevel()
                    .with_pending_state(|state| state.size = Some(size));
                view.toplevel().send_pending_configure();
            }
        }
        self.dirty = true;
    }

    pub(super) fn end_grab(&mut self, trigger: Trigger) {
        let Some(grab) = self.input.grab.filter(|g| g.trigger == trigger) else {
            return;
        };
        self.input.grab = None;
        if let Operation::Resize { id, .. } = grab.operation
            && let Some(view) = self.space.view(id)
        {
            view.toplevel()
                .with_pending_state(|state| state.states.unset(State::Resizing));
            let serial = view.toplevel().send_configure();
            if let Some(anchor) = self.input.anchors.get_mut(&id) {
                anchor.final_serial = Some(serial);
            }
        }
        self.refresh_pointer();
    }

    pub fn forget_window(&mut self, id: WindowId) {
        self.input.anchors.remove(&id);
        if let Some(Grab {
            operation: Operation::Drag { id: held, .. } | Operation::Resize { id: held, .. },
            ..
        }) = self.input.grab
            && held == id
        {
            self.input.grab = None;
        }
    }

    pub fn committed_size(&mut self, id: WindowId, size: Dimensions) {
        let mut placement = self.space.placement(id);
        if let Some(anchor) = self.input.anchors.get(&id) {
            anchor.edges.anchor(&mut placement, size);
            if let Some(end) = anchor.final_serial {
                let root = self.space.view(id).unwrap().root();
                let current = with_states(root, |states| {
                    states
                        .data_map
                        .get::<XdgToplevelSurfaceData>()
                        .unwrap()
                        .lock()
                        .unwrap()
                        .current_serial
                });
                if current.is_some_and(|serial| serial >= end) {
                    self.input.anchors.remove(&id);
                }
            }
        }
        placement.size = size;
        self.space.update(id, placement);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn opposite_corner_stays_fixed_when_the_client_rounds_its_size() {
        let mut place = Placement {
            location: (10_000_000.5, -25.25).into(),
            size: (720, 480).into(),
        };
        let edges = Edges::nearest((10_000_024.0, 0.0).into(), place);
        let size = edges.requested(
            place.size,
            (88.0, 44.0).into(),
            (1, 1).into(),
            (0, 0).into(),
        );
        assert_eq!(size, (632, 436).into());
        edges.anchor(&mut place, (630, 432).into());
        assert_eq!(place.location, (10_000_090.5, 22.75).into());
    }

    #[test]
    fn resizing_respects_client_constraints_and_fixed_edges() {
        let size = (200, 300).into();
        let min = (80, 120).into();
        let max = (500, 500).into();
        let delta = (1000.0, -800.0).into();
        assert_eq!(
            Edges::from(ResizeEdge::BottomRight).requested(size, delta, min, max),
            (500, 120).into()
        );
        assert_eq!(
            Edges::from(ResizeEdge::Left).requested(size, delta, min, max),
            (80, 300).into()
        );
    }
}
