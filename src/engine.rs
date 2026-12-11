use std::collections::HashMap;

use smithay::utils::{Logical, Size};

use crate::{camera::World, space::WindowId};

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Placement {
    pub location: World,
    pub size: Size<i32, Logical>,
}

pub trait Engine {
    fn place(&mut self, id: WindowId, center: World) -> Placement;
    fn get(&self, id: WindowId) -> Placement;
    fn update(&mut self, id: WindowId, placement: Placement);
    fn remove(&mut self, id: WindowId);
}

pub fn available(name: &str) -> bool {
    name == "floating"
}

pub fn start(name: &str) -> Option<Box<dyn Engine>> {
    available(name).then(|| Box::<Floating>::default() as Box<dyn Engine>)
}

#[derive(Default)]
struct Floating {
    places: HashMap<WindowId, Placement>,
}

impl Engine for Floating {
    fn place(&mut self, id: WindowId, center: World) -> Placement {
        let step = (self.places.len() % 6) as f64;
        let size: Size<i32, Logical> = (720, 480).into();
        let offset = World::from((36.0 * step, 32.0 * step));
        let location = center - size.to_f64().to_point().downscale(2.0) + offset;
        let placement = Placement { location, size };
        self.places.insert(id, placement);
        placement
    }

    fn get(&self, id: WindowId) -> Placement {
        self.places[&id]
    }

    fn update(&mut self, id: WindowId, placement: Placement) {
        self.places.insert(id, placement);
    }

    fn remove(&mut self, id: WindowId) {
        self.places.remove(&id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_declared_engines_can_start() {
        assert!(start("").is_none());
        assert!(start("unknown").is_none());
        assert!(start("floating").is_some());
    }

    #[test]
    fn placements_are_independent_of_stacking_and_camera_motion() {
        let mut engine = start("floating").unwrap();
        let center = (10_000_000.25, 380.5).into();
        let first = engine.place(1, center);
        let mut second = engine.place(2, center);
        assert_ne!(first.location, second.location);
        assert_eq!(first.location, (9_999_640.25, 140.5).into());
        second.size = (173, 245).into();
        second.location.x += 12.75;
        engine.update(2, second);
        assert_eq!(engine.get(1), first);
        engine.remove(1);
        engine.place(3, (0.0, 0.0).into());
        assert_eq!(engine.get(2), second);
    }
}
