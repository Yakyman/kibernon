use std::{
    collections::HashMap,
    time::{Duration, Instant},
};

use smithay::{
    reexports::wayland_protocols::xdg::shell::server::xdg_toplevel::State,
    utils::{Logical, Physical, Serial, Size},
};

use super::{Space, View, WindowId};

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
        let t = elapsed.as_secs_f64() / self.duration.as_secs_f64();
        let eased = t * t * (3.0 - 2.0 * t);
        self.from + (self.target() - self.from) * eased
    }
}

/// A temporary view of one window. Its placement remains in the engine,
/// including while the client is committing buffers at the other size.
pub(super) struct Expansion {
    pub id: WindowId,
    pub position: f64,
    order: HashMap<WindowId, usize>,
    travel: Travel,
    pending: Option<Serial>,
}

impl View {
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

    fn request_size(&self, size: Size<i32, Logical>, destination: Destination) -> Serial {
        self.set_size(size, destination);
        self.toplevel().send_configure()
    }
}

impl Space {
    pub fn expanded(&self) -> Option<WindowId> {
        self.expansion.as_ref().map(|expansion| expansion.id)
    }

    pub fn expand(&mut self, start: Instant, duration: Duration) {
        let Some(id) = self.focus else { return };
        if self.expansion.is_some() {
            return;
        }
        let Some(view) = self.view(id) else { return };
        let size = self.camera.size.to_logical(1);
        let serial = view.request_size(size, Destination::Screen);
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
            position: 0.0,
            travel: Travel {
                start,
                duration,
                from: 0.0,
                destination: Destination::Screen,
            },
            pending: Some(serial),
        });
    }

    pub fn restore(&mut self, start: Instant, duration: Duration) -> Option<WindowId> {
        let expansion = self.expansion.as_mut()?;
        if expansion.travel.destination == Destination::Space {
            return None;
        }
        let id = expansion.id;
        let view = self.stack.iter().find(|view| view.id == id)?;
        expansion.pending = Some(view.request_size(self.engine.get(id).size, Destination::Space));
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
            expansion.pending = Some(view.request_size(size.to_logical(1), Destination::Screen));
        }
    }

    /// Sample only at redraw. Input between frames uses the last displayed
    /// position. An instant switch waits for the native buffer so it never
    /// presents a stretched copy of the previous frame.
    pub fn advance(&mut self, now: Instant) -> bool {
        let Some(expansion) = self.expansion.as_mut() else {
            return false;
        };
        if expansion.pending.is_some() && expansion.travel.duration.is_zero() {
            return false;
        }
        expansion.position = expansion.travel.position(now);
        if expansion.position != expansion.travel.target() {
            return true;
        }
        if expansion.travel.destination == Destination::Space && expansion.pending.is_none() {
            self.end_expansion();
        }
        false
    }

    pub fn expansion_commit(&mut self, id: WindowId) -> bool {
        let Some(expansion) = self.expansion.as_mut().filter(|e| e.id == id) else {
            return false;
        };
        if let Some(serial) = expansion.pending
            && let Some(view) = self.stack.iter().find(|view| view.id == id)
            && view
                .committed_serial()
                .is_some_and(|current| current >= serial)
        {
            expansion.pending = None;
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
        assert_eq!(trip.position(start + duration / 4), 0.15625);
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
