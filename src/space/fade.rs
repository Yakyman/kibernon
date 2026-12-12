use std::time::{Duration, Instant};

use smithay::utils::{Logical, Serial, Size};

type Dimensions = Size<i32, Logical>;

pub(super) fn smooth(elapsed: Duration, duration: Duration) -> f64 {
    if elapsed >= duration {
        return 1.0;
    }
    let t = elapsed.as_secs_f64() / duration.as_secs_f64();
    t * t * (3.0 - 2.0 * t)
}

/// A size request has its own clock. The outline can finish moving before
/// the client sends a picture that fits the requested geometry.
pub struct Fade {
    pub serial: Serial,
    pub before: Dimensions,
    pub after: Dimensions,
    pub revision: u64,
    pub progress: f64,
    arrival: Option<Instant>,
}

impl Fade {
    pub(super) fn new(serial: Serial, before: Dimensions, after: Dimensions) -> Self {
        Self {
            serial,
            before,
            after,
            revision: 0,
            progress: 0.0,
            arrival: None,
        }
    }

    pub fn waiting(&self) -> bool {
        self.arrival.is_none()
    }

    pub(super) fn commit(&mut self, serial: Option<Serial>, size: Dimensions, now: Instant) {
        self.revision += 1;
        // A client can acknowledge the configure and commit its old geometry
        // before attaching the resized buffer. Allow clients to round the size.
        if self.waiting()
            && serial.is_some_and(|current| current >= self.serial)
            && (size != self.before || size == self.after)
        {
            self.arrival = Some(now);
        }
    }

    pub(super) fn advance(&mut self, start: Instant, duration: Duration, now: Instant) -> bool {
        let Some(arrival) = self.arrival else {
            // The next client commit will wake the compositor.
            return false;
        };
        // Finish with the outline for a prompt redraw. Even a buffer received
        // at the last instant gets at least half a movement to fade in.
        let remaining = duration.saturating_sub(arrival.saturating_duration_since(start));
        let span = remaining.max(duration / 2);
        self.progress = smooth(now.saturating_duration_since(arrival), span);
        self.progress < 1.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fade_begins_at_the_resized_commit_even_after_travel() {
        let start = Instant::now();
        let duration = Duration::from_millis(320);
        let before = (720, 480).into();
        let after = (1280, 800).into();
        for delay in [0, 60, 160, 319, 600] {
            let arrival = start + Duration::from_millis(delay);
            let mut fade = Fade::new(7.into(), before, after);
            fade.commit(Some(6.into()), after, start);
            fade.commit(Some(7.into()), before, start);
            assert!(!fade.advance(start, duration, arrival));
            assert!(fade.waiting());
            fade.commit(Some(8.into()), after, arrival);
            assert!(fade.advance(start, duration, arrival));
            assert_eq!(fade.progress, 0.0);
            let end = (start + duration).max(arrival + duration / 2);
            let middle = arrival + (end - arrival) / 2;
            fade.commit(Some(8.into()), after, middle);
            assert!(fade.advance(start, duration, middle));
            assert_eq!(fade.progress, 0.5);
            assert!(!fade.advance(start, duration, end));
            assert_eq!(fade.progress, 1.0);
        }
    }

    #[test]
    fn an_instant_resize_never_blends() {
        let now = Instant::now();
        let size = (1280, 800).into();
        let mut fade = Fade::new(2.into(), size, size);
        fade.commit(Some(2.into()), size, now);
        assert!(!fade.advance(now, Duration::ZERO, now));
        assert_eq!(fade.progress, 1.0);
    }
}
