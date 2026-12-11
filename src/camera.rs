use smithay::utils::{Logical, Physical, Point, Size};

pub type World = Point<f64, Logical>;
pub type Screen = Point<f64, Physical>;

#[derive(Debug, Clone, Copy)]
pub struct Camera {
    pub origin: World,
    pub zoom: f64,
    pub size: Size<i32, Physical>,
}

impl Camera {
    pub fn new(size: Size<i32, Physical>) -> Self {
        Self {
            origin: World::default(),
            zoom: 1.0,
            size,
        }
    }

    pub fn world(&self, pixel: Screen) -> World {
        self.origin + pixel.to_logical(self.zoom)
    }

    pub fn screen(&self, point: World) -> Screen {
        // Subtract before scaling or converting to renderer coordinates.
        (point - self.origin).to_physical(self.zoom)
    }

    pub fn center(&self) -> World {
        self.world(self.size.to_f64().to_point().downscale(2.0))
    }

    pub fn zoom_at(&mut self, pixel: Screen, factor: f64) {
        let anchor = self.world(pixel);
        self.zoom = (self.zoom * factor).clamp(0.125, 8.0);
        if (self.zoom - 1.0).abs() < 1e-12 {
            self.zoom = 1.0;
        }
        self.origin = anchor - pixel.to_logical(self.zoom);
    }

    pub fn advance(&mut self, distance: Screen) {
        self.origin += distance.to_logical(self.zoom);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zoom_holds_the_pointer_anchor_even_at_the_limits() {
        let mut camera = Camera::new((1280, 800).into());
        let pixel = Screen::from((183.25, 91.75));
        camera.advance((10_000_000.625, -10_000_000.375).into());
        let anchor = camera.world(pixel);
        for factor in [0.5, 2.0, 1.25, 100.0, 0.001, 8.0] {
            camera.zoom_at(pixel, factor);
            assert!((camera.world(pixel) - anchor).x.abs() < 1e-8);
            assert!((camera.world(pixel) - anchor).y.abs() < 1e-8);
            let delta = camera.screen(anchor) - pixel;
            assert!(delta.x.abs() < 1e-7 && delta.y.abs() < 1e-7);
        }
        assert_eq!(camera.zoom, 1.0);
    }

    #[test]
    fn camera_motion_is_measured_in_screen_pixels() {
        let mut camera = Camera::new((1000, 600).into());
        camera.zoom_at((120.0, 230.0).into(), 0.5);
        let center = camera.center();
        camera.advance((88.0, -25.0).into());
        assert_eq!(camera.screen(center), (412.0, 325.0).into());
    }
}
