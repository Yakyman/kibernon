//! One mapping for painting a whole surface tree and locating events inside it.

use smithay::utils::{Logical, Physical, Rectangle, Scale, Size};

use crate::camera::{Camera, Screen, World};

#[derive(Clone, Copy)]
pub struct Projection {
    pub root: Screen,
    pub scale: Scale<f64>,
}

impl Projection {
    pub(super) fn floating(camera: Camera, location: World, margin: World) -> Self {
        let root = camera.screen(location - margin);
        Self {
            root: (root.x.round(), root.y.round()).into(),
            scale: camera.zoom.into(),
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
}
