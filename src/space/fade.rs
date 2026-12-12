use std::time::{Duration, Instant};

use smithay::utils::{Logical, Rectangle, Serial, Size};

type Dimensions = Size<i32, Logical>;

fn fraction(elapsed: Duration, duration: Duration) -> f64 {
    if elapsed >= duration {
        return 1.0;
    }
    elapsed.as_secs_f64() / duration.as_secs_f64()
}

pub(super) fn smooth(elapsed: Duration, duration: Duration) -> f64 {
    let t = fraction(elapsed, duration);
    t * t * (3.0 - 2.0 * t)
}

// A late layout can change every pixel while the outline is at rest.
// Bring both velocity and acceleration to zero at the ends of the blend.
fn blend(elapsed: Duration, duration: Duration) -> f64 {
    let t = fraction(elapsed, duration);
    (t * t * t * (10.0 + t * (6.0 * t - 15.0))).min(1.0)
}

// Ease the reconstruction filter in and out while the window is still
// aligned to the pixel grid. Both phases share the movement's clock.
pub(super) fn inset(duration: Duration) -> Duration {
    (duration / 5).min(Duration::from_millis(64))
}

/// A size request has its own clock. The outline can finish moving before
/// the client sends a picture that fits the requested geometry.
pub struct Fade {
    pub serial: Serial,
    pub before: Rectangle<i32, Logical>,
    pub after: Dimensions,
    pub revision: u64,
    pub progress: f64,
    pub sampling: [f32; 2],
    arrival: Option<Instant>,
    repaint: Option<Instant>,
}

impl Fade {
    pub(super) fn new(serial: Serial, before: Rectangle<i32, Logical>, after: Dimensions) -> Self {
        Self {
            serial,
            before,
            after,
            revision: 0,
            progress: 0.0,
            sampling: [0.0; 2],
            arrival: None,
            repaint: None,
        }
    }

    pub(super) fn waiting(&self) -> bool {
        self.arrival.is_none()
    }

    pub(super) fn commit(
        &mut self,
        serial: Option<Serial>,
        picture: Option<Dimensions>,
        fixed: bool,
        now: Instant,
    ) {
        self.revision += 1;
        // A client can acknowledge the configure and even set the new XDG
        // geometry before attaching its picture. A fixed-size client can
        // only repaint at its original size, which must then fill the output.
        if self.waiting()
            && serial.is_some_and(|current| current >= self.serial)
            && (self.before.size == self.after
                || picture.is_some_and(|size| size != self.before.size || fixed))
        {
            self.arrival = Some(now);
        }
        if let Some(arrival) = self.arrival
            && picture.is_some()
            && self.progress == 0.0
            && now < self.reveal(arrival)
        {
            self.repaint = Some(now);
        }
    }

    fn reveal(&self, arrival: Instant) -> Instant {
        let quiet = self.repaint.unwrap_or(arrival) + Duration::from_millis(40);
        quiet.min(arrival + Duration::from_millis(140))
    }

    pub(super) fn advance(&mut self, start: Instant, duration: Duration, now: Instant) -> bool {
        if !duration.is_zero() {
            let elapsed = now.saturating_duration_since(start);
            let ramp = inset(duration) * 5 / 4 + duration / 60;
            self.sampling = [
                smooth(elapsed, ramp) as f32,
                smooth(duration.saturating_sub(elapsed), ramp) as f32,
            ];
        }
        let Some(arrival) = self.arrival else {
            // The next client commit will wake the compositor.
            return false;
        };
        // A client can paint several temporary layouts at the requested
        // size while it reflows. Collect that burst behind the old picture.
        // Bound the interval from the *first* matching buffer so a client
        // that renders continuously cannot postpone the transition.
        let reveal = self.reveal(arrival);
        if now < reveal {
            return true;
        }
        let remaining = duration.saturating_sub(reveal.saturating_duration_since(start));
        let span = remaining.max(duration / 2);
        self.progress = blend(now.saturating_duration_since(reveal), span);
        self.progress < 1.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ease_the_first_and_last_changes_of_a_late_picture() {
        let step = Duration::from_millis(16);
        let span = step * 10;
        assert_eq!(blend(Duration::ZERO, span), 0.0);
        assert!(blend(step, span) < 0.01);
        assert!(blend(span - step, span) > 0.99);
        assert_eq!(blend(span, span), 1.0);
        assert_eq!(blend(Duration::ZERO, Duration::ZERO), 1.0);
    }

    #[test]
    fn coalesce_early_layouts_and_leave_time_to_blend_even_after_travel() {
        let start = Instant::now();
        let duration = Duration::from_millis(320);
        let before = (720, 480).into();
        let after = (1280, 800).into();
        for delay in [0, 60, 160, 319, 600] {
            let arrival = start + Duration::from_millis(delay);
            let mut fade = Fade::new(7.into(), Rectangle::from_size(before), after);
            fade.commit(Some(6.into()), Some(after), false, start);
            fade.commit(Some(7.into()), Some(before), false, start);
            fade.commit(Some(7.into()), None, false, start);
            assert!(!fade.advance(start, duration, arrival));
            assert!(fade.waiting());
            fade.commit(Some(8.into()), Some(after), false, arrival);
            assert!(fade.advance(start, duration, arrival));
            assert_eq!(fade.progress, 0.0);
            for ms in [10, 30, 60, 90, 120, 130] {
                let repaint = arrival + Duration::from_millis(ms);
                fade.commit(Some(8.into()), Some(after), false, repaint);
                assert!(fade.advance(start, duration, repaint));
                assert_eq!(fade.progress, 0.0);
            }
            let reveal = arrival + Duration::from_millis(140);
            let end = (start + duration).max(reveal + duration / 2);
            let middle = reveal + (end - reveal) / 2;
            fade.commit(Some(8.into()), Some(after), false, middle);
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
        let mut fade = Fade::new(2.into(), Rectangle::from_size(size), size);
        fade.commit(Some(2.into()), None, false, now);
        for ms in [0, 16, 35] {
            assert!(fade.advance(now, Duration::ZERO, now + Duration::from_millis(ms)));
            assert_eq!(fade.progress, 0.0);
        }
        assert!(!fade.advance(now, Duration::ZERO, now + Duration::from_millis(40)));
        assert_eq!(fade.progress, 1.0);
    }

    #[test]
    fn sampling_changes_gradually_even_without_a_reply() {
        let start = Instant::now();
        let duration = Duration::from_millis(320);
        let before = Rectangle::from_size((720, 480).into());
        let mut fade = Fade::new(4.into(), before, (1280, 800).into());
        for step in 0..=20 {
            fade.advance(start, duration, start + duration * step / 20);
            let [outgoing, incoming] = fade.sampling;
            if step == 0 {
                assert_eq!(outgoing, 0.0);
            } else if step <= 4 {
                assert!(outgoing > 0.0 && outgoing < 1.0);
            } else if step == 20 {
                assert_eq!(incoming, 0.0);
            } else if step >= 16 {
                assert!(incoming > 0.0 && incoming < 1.0);
            }
        }
        assert!(fade.waiting());
    }

    #[test]
    fn fixed_size_still_waits_for_a_picture() {
        let now = Instant::now();
        let size = (720, 480).into();
        let mut fade = Fade::new(2.into(), Rectangle::from_size(size), (1280, 800).into());
        fade.commit(Some(2.into()), None, true, now);
        assert!(fade.waiting());
        fade.commit(Some(2.into()), Some(size), true, now);
        assert!(!fade.waiting());
    }
}
