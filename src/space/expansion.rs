use std::{
    collections::HashMap,
    time::{Duration, Instant},
};

use smithay::{
    reexports::wayland_protocols::xdg::shell::server::xdg_toplevel::State,
    utils::{Logical, Physical, Rectangle, Size},
    wayland::{compositor::with_states, shell::xdg::SurfaceCachedState},
};

use super::{
    Fade, Space, View, WindowId,
    fade::{inset, smooth},
};

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Destination {
    Screen,
    Space,
}

#[derive(Clone, Copy)]
struct Travel {
    start: Instant,
    duration: Duration,
    from: f64,
    destination: Destination,
}

impl Travel {
    fn target(self) -> f64 {
        match self.destination {
            Destination::Screen => 1.0,
            Destination::Space => 0.0,
        }
    }

    fn position(self, now: Instant) -> f64 {
        let elapsed = now.saturating_duration_since(self.start);
        if elapsed >= self.duration {
            return self.target();
        }
        let edge = inset(self.duration);
        let travel = smooth(elapsed.saturating_sub(edge), self.duration - edge * 2);
        self.from + (self.target() - self.from) * travel
    }
}

/// A temporary view of one window. Its placement remains in the engine,
/// including while the client is committing buffers at the other size.
pub(super) struct Expansion {
    pub id: WindowId,
    pub position: f64,
    pub floating: Rectangle<f64, Physical>,
    order: HashMap<WindowId, usize>,
    padding: Size<i32, Logical>,
    travel: Travel,
    fade: Fade,
}

// Keep the client's pixels outside the XDG geometry on both legs. Reserve
// room on each axis for the larger of its two margins.
fn padding(
    bounds: Rectangle<i32, Logical>,
    geometry: Rectangle<i32, Logical>,
) -> Size<i32, Logical> {
    let left = geometry.loc.x - bounds.loc.x;
    let top = geometry.loc.y - bounds.loc.y;
    (
        left.max(bounds.size.w - left - geometry.size.w),
        top.max(bounds.size.h - top - geometry.size.h),
    )
        .into()
}

impl View {
    fn fixed_at(&self, size: Size<i32, Logical>) -> bool {
        with_states(self.root(), |states| {
            let mut guard = states.cached_state.get::<SurfaceCachedState>();
            let limits = guard.current();
            limits.min_size == size && limits.max_size == size
        })
    }

    fn set_size(&self, size: Size<i32, Logical>, destination: Destination) {
        self.toplevel().with_pending_state(|state| {
            state.size = Some(size);
            // A floating configure is a hint that clients may round to a
            // character grid. Maximized requires the exact geometry while
            // keeping the application's normal controls and menus.
            match destination {
                Destination::Screen => state.states.set(State::Maximized),
                Destination::Space => state.states.unset(State::Maximized),
            }
        });
    }

    fn request_size(&self, size: Size<i32, Logical>, destination: Destination) -> Fade {
        self.set_size(size, destination);
        Fade::new(
            self.toplevel().send_configure(),
            self.window.geometry(),
            size,
        )
    }
}

impl Space {
    pub fn expanded(&self) -> Option<WindowId> {
        self.expansion.as_ref().map(|expansion| expansion.id)
    }

    /// Geometry belongs to the picture on screen. Ignore a geometry-only
    /// commit until the corresponding content is available, even at duration zero.
    pub fn geometry(&self, view: &View) -> Rectangle<i32, Logical> {
        if let Some(e) = &self.expansion
            && e.id == view.id
            && e.fade.waiting()
        {
            return e.fade.before;
        }
        view.window.geometry()
    }

    pub fn fade(&self) -> Option<(&View, &Fade, Size<i32, Logical>)> {
        let expansion = self.expansion.as_ref()?;
        // Even an instant switch needs the old picture until the root
        // commits the new size. Children can already have resized.
        if expansion.fade.progress == 1.0 {
            return None;
        }
        Some((self.view(expansion.id)?, &expansion.fade, expansion.padding))
    }

    pub fn expand(&mut self, start: Instant, duration: Duration) {
        let Some(id) = self.focus else { return };
        if self.expansion.is_some() {
            return;
        }
        let Some(view) = self.view(id) else { return };
        let size = self.camera.size.to_logical(1);
        let fade = view.request_size(size, Destination::Screen);
        let floating = self.projection(view).bounds(fade.before);
        let padding = padding(view.window.bbox(), fade.before);
        let order = self
            .stack
            .iter()
            .filter(|v| !v.window.bbox().is_empty())
            .enumerate()
            .map(|(i, v)| (v.id, i))
            .collect();
        self.raise(id);
        self.expansion = Some(Expansion {
            id,
            order,
            floating,
            padding,
            position: 0.0,
            travel: Travel {
                start,
                duration,
                from: 0.0,
                destination: Destination::Screen,
            },
            fade,
        });
    }

    pub fn restore(&mut self, start: Instant, duration: Duration) -> Option<WindowId> {
        let expansion = self.expansion.as_mut()?;
        if expansion.travel.destination == Destination::Space {
            return None;
        }
        let id = expansion.id;
        let view = self.stack.iter().find(|view| view.id == id)?;
        expansion.fade = view.request_size(self.engine.get(id).size, Destination::Space);
        expansion.travel = Travel {
            start,
            duration,
            from: expansion.position,
            destination: Destination::Space,
        };
        Some(id)
    }

    pub fn resize_output(&mut self, size: Size<i32, Physical>) {
        self.camera.size = size;
        if let Some(expansion) = self.expansion.as_mut()
            && expansion.travel.destination == Destination::Screen
            && let Some(view) = self.stack.iter().find(|view| view.id == expansion.id)
        {
            expansion.fade = view.request_size(size.to_logical(1), Destination::Screen);
        }
    }

    /// Sample only at redraw. Input between frames uses the last displayed
    /// position. An instant switch waits for the native buffer so it never
    /// presents a stretched copy of the previous frame.
    pub fn advance(&mut self, now: Instant) -> bool {
        let Some(expansion) = self.expansion.as_mut() else {
            return false;
        };
        let fading = expansion
            .fade
            .advance(expansion.travel.start, expansion.travel.duration, now);
        if expansion.travel.duration.is_zero() && expansion.fade.progress < 1.0 {
            return fading;
        }
        expansion.position = expansion.travel.position(now);
        if now < expansion.travel.start + expansion.travel.duration || fading {
            return true;
        }
        if expansion.travel.destination == Destination::Space && !expansion.fade.waiting() {
            self.end_expansion();
        }
        false
    }

    pub fn expansion_commit(&mut self, id: WindowId, repainted: bool) -> bool {
        let Some(expansion) = self.expansion.as_mut().filter(|e| e.id == id) else {
            return false;
        };
        if let Some(view) = self.stack.iter().find(|view| view.id == id) {
            let size = view.window.geometry().size;
            let fixed = expansion.fade.waiting()
                && size == expansion.fade.before.size
                && view.fixed_at(size);
            expansion.fade.commit(
                view.committed_serial(),
                repainted.then_some(size),
                fixed,
                Instant::now(),
            );
        }
        true
    }

    fn end_expansion(&mut self) {
        if let Some(expansion) = self.expansion.take() {
            // New windows keep their relative order above the restored stack.
            self.stack
                .sort_by_key(|v| expansion.order.get(&v.id).copied().unwrap_or(usize::MAX));
        }
    }

    pub fn unmap(&mut self, id: WindowId) {
        if self.expanded() == Some(id)
            && let Some(view) = self.view(id)
        {
            view.set_size(self.placement(id).size, Destination::Space);
        }
        self.removing(id);
    }

    pub(super) fn removing(&mut self, id: WindowId) {
        if self.expanded() == Some(id) {
            self.end_expansion();
        } else if let Some(expansion) = self.expansion.as_mut() {
            expansion.order.remove(&id);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keep_the_larger_client_margin_on_each_axis() {
        let bounds = Rectangle::new((-4, 0).into(), (772, 532).into());
        let content = Rectangle::new((24, 23).into(), (720, 480).into());
        assert_eq!(padding(bounds, content), (28, 29).into());
        assert_eq!(padding(content, content), Size::default());
    }

    #[test]
    fn sample_elapsed_time_even_when_frames_are_skipped() {
        let start = Instant::now();
        let duration = Duration::from_millis(320);
        let trip = Travel {
            start,
            duration,
            from: 0.0,
            destination: Destination::Screen,
        };
        assert_eq!(trip.position(start), 0.0);
        assert_eq!(trip.position(start + inset(duration)), 0.0);
        let quarter = inset(duration) + (duration - inset(duration) * 2) / 4;
        assert!((trip.position(start + quarter) - 0.15625).abs() < 1e-8);
        assert_eq!(trip.position(start + duration / 2), 0.5);
        assert_eq!(trip.position(start + duration), 1.0);
        assert_eq!(trip.position(start + duration * 7), 1.0);

        let back = Travel {
            from: 0.75,
            destination: Destination::Space,
            ..trip
        };
        assert_eq!(back.position(start), 0.75);
        assert_eq!(back.position(start + duration / 2), 0.375);
        assert_eq!(back.position(start + duration), 0.0);
        assert_eq!(
            Travel {
                duration: Duration::ZERO,
                ..trip
            }
            .position(start),
            1.0
        );
        assert_eq!(
            Travel {
                duration: Duration::ZERO,
                ..back
            }
            .position(start),
            0.0
        );
    }
}
