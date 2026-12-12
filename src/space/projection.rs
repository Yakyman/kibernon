//! One mapping for painting a whole surface tree and locating events inside it.

use smithay::utils::{Logical, Physical, Rectangle, Scale, Size};

use crate::camera::{Camera, Screen, World};

fn snap(point: Screen) -> Screen {
    (point.x.round(), point.y.round()).into()
}

#[derive(Clone, Copy)]
pub struct Projection {
    pub root: Screen,
    pub scale: Scale<f64>,
}

impl Projection {
    pub(super) fn floating(camera: Camera, location: World, margin: World) -> Self {
        Self {
            root: snap(camera.screen(location - margin)),
            scale: camera.zoom.into(),
        }
    }

    pub fn bounds(self, geometry: Rectangle<i32, Logical>) -> Rectangle<f64, Physical> {
        let rect = geometry.to_f64().to_physical(self.scale);
        Rectangle::new(self.root + snap(rect.loc), rect.size)
    }

    pub(super) fn expanding(
        output: Size<i32, Physical>,
        floating: Rectangle<f64, Physical>,
        geometry: Rectangle<i32, Logical>,
        position: f64,
    ) -> Self {
        // Destination bounds are independent of when the client's new buffer arrives.
        let screen = output.to_f64();
        let lerp = |start: f64, end: f64| (1.0 - position) * start + position * end;
        let scale = Scale {
            x: lerp(floating.size.w, screen.w) / f64::from(geometry.size.w),
            y: lerp(floating.size.h, screen.h) / f64::from(geometry.size.h),
        };
        // Snap the content first. Losing an odd-sized margin at fractional
        // zoom must not change the rounded position of the visible window.
        let point = floating.loc.upscale(1.0 - position);
        let margin = geometry.loc.to_f64().to_physical(scale);
        Self {
            root: snap(point) - snap(margin),
            scale,
        }
    }

    pub fn local(self, pixel: Screen) -> World {
        (pixel - self.root).to_logical(self.scale)
    }

    pub fn visible(self, size: Size<i32, Physical>) -> Rectangle<f64, Logical> {
        Rectangle::new(
            self.local(Screen::default()),
            size.to_f64().to_logical(self.scale),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn margins_and_rounding_are_shared_by_drawing_and_input() {
        let mut camera = Camera::new((1200, 800).into());
        camera.origin = (10_000_000.625, -100.25).into();
        camera.zoom = 1.25;
        let mapping = Projection::floating(camera, (10_000_032.0, 116.0).into(), (4.0, 8.0).into());
        assert_eq!(mapping.root, (34.0, 260.0).into());
        assert_eq!(mapping.local((39.0, 270.0).into()), (4.0, 8.0).into());
        assert_eq!(mapping.visible(camera.size).size, (960.0, 640.0).into());
    }

    #[test]
    fn expansion_tracks_the_same_bounds_across_a_buffer_change() {
        let mut camera = Camera::new((1013, 679).into());
        camera.origin = (-10_000_000.75, 10_000_000.25).into();
        let location = camera.origin + World::from((-35.25, 57.625));
        let original = Rectangle::new((11, 7).into(), (717, 489).into());
        let resized = Rectangle::new((4, 6).into(), camera.size.to_logical(1));
        for zoom in [0.125, 0.5, 1.0, 1.25, 2.0, 8.0] {
            camera.zoom = zoom;
            let start = Projection::floating(camera, location, original.loc.to_f64());
            let floating = start.bounds(original);
            for progress in [0.0, 0.25, 0.5, 0.75, 1.0] {
                let expected = snap(floating.loc.upscale(1.0 - progress));
                let size =
                    floating.size.upscale(1.0 - progress) + camera.size.to_f64().upscale(progress);
                for geometry in [original, resized] {
                    let map = Projection::expanding(camera.size, floating, geometry, progress);
                    assert_eq!(map.bounds(geometry).loc, expected);
                    let origin = map.root + geometry.loc.to_f64().to_physical(map.scale);
                    assert!((origin.x - expected.x).abs() <= 0.5);
                    assert!((origin.y - expected.y).abs() <= 0.5);
                    let far = map.local(origin + size.to_point()) - geometry.loc.to_f64();
                    assert!((far.x - f64::from(geometry.size.w)).abs() < 1e-9);
                    assert!((far.y - f64::from(geometry.size.h)).abs() < 1e-9);
                }
            }
            let full = Projection::expanding(camera.size, floating, resized, 1.0);
            assert_eq!(full.scale, Scale::from(1.0));
            assert_eq!(full.visible(camera.size), resized.to_f64());
        }
    }
}
