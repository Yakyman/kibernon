use kibernon::config::Border;
use smithay::{
    backend::renderer::element::{
        Kind,
        solid::{SolidColorBuffer, SolidColorRenderElement},
    },
    utils::{Physical, Rectangle},
};

type Bounds = Rectangle<i32, Physical>;

fn strips(bounds: Bounds, width: i32) -> [Bounds; 4] {
    let (x, y) = (bounds.loc.x, bounds.loc.y);
    let (w, h) = (bounds.size.w, bounds.size.h);
    let side = (width, h).into();
    let cap = (w + 2 * width, width).into();
    [
        Rectangle::new((x - width, y).into(), side),
        Rectangle::new((x + w, y).into(), side),
        Rectangle::new((x - width, y - width).into(), cap),
        Rectangle::new((x - width, y + h).into(), cap),
    ]
}

// Keep stable element IDs so the damage tracker can follow the four edges.
#[derive(Default)]
pub(super) struct Outline([SolidColorBuffer; 4]);

impl Outline {
    pub fn elements(
        &mut self,
        bounds: Bounds,
        border: Border,
    ) -> impl Iterator<Item = SolidColorRenderElement> {
        let [r, g, b] = border.color.map(|byte| f32::from(byte) / 255.0);
        self.0
            .iter_mut()
            .zip(strips(bounds, border.width))
            .map(move |(buffer, strip)| {
                buffer.update((strip.size.w, strip.size.h), [r, g, b, 1.0]);
                SolidColorRenderElement::from_buffer(buffer, strip.loc, 1.0, 1.0, Kind::Unspecified)
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn border_fills_only_the_exterior_even_across_the_output_edge() {
        let window = Bounds::new((-5, 1).into(), (13, 8).into());
        let edges = strips(window, 3);
        for y in -4..14 {
            for x in -10..14 {
                let pixel = (x, y);
                let outside = !window.contains(pixel);
                let inside_frame = (-8..11).contains(&x) && (-2..12).contains(&y);
                let count = edges.iter().filter(|edge| edge.contains(pixel)).count();
                assert_eq!(count, usize::from(outside && inside_frame));
            }
        }
    }
}
