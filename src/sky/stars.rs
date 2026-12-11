use std::hash::{DefaultHasher, Hash, Hasher};

// Each cell contains eight independent points. Distances in a layer are
// measured in pixels as seen at unit zoom, with the camera at the origin.
struct Layer {
    parallax: f64,
    cell: f64,
}

const LAYERS: [Layer; 6] = [
    Layer {
        parallax: 0.02,
        cell: 140.0,
    },
    Layer {
        parallax: 0.10,
        cell: 172.0,
    },
    Layer {
        parallax: 0.25,
        cell: 216.0,
    },
    Layer {
        parallax: 0.50,
        cell: 268.0,
    },
    Layer {
        parallax: 0.70,
        cell: 360.0,
    },
    Layer {
        parallax: 0.90,
        cell: 448.0,
    },
];

pub(super) fn paint(pixels: &mut [u8], size: (i32, i32), origin: (f64, f64), zoom: f64) {
    pixels.fill(0);
    for layer in LAYERS {
        layer.draw(pixels, size, origin, zoom);
    }
}

impl Layer {
    // The distance to the windows is 1/zoom. At depth d behind them the
    // projection is 1/(1/zoom + d). Normalise by its value at 1:1, parallax
    // = 1/(1 + d). Both pan and pointer-anchored zoom are slower at depth.
    fn scale(&self, zoom: f64) -> f64 {
        1.0 / (1.0 + self.parallax * (zoom.recip() - 1.0))
    }

    fn draw(&self, pixels: &mut [u8], size: (i32, i32), origin: (f64, f64), zoom: f64) {
        let scale = self.scale(zoom);
        let (left, top) = (origin.0 * self.parallax, origin.1 * self.parallax);
        // Include stars outside the viewport whose edges might be visible.
        let cells = |start: f64, length: i32| {
            let first = ((start - 6.0 / scale) / self.cell).floor() as i64;
            let last = ((start + (length as f64 + 6.0) / scale) / self.cell).floor() as i64;
            first..=last
        };
        for y in cells(top, size.1) {
            for x in cells(left, size.0) {
                // Reduce the distant world coordinates before adding subpixel detail.
                let ox = x as f64 * self.cell - left;
                let oy = y as f64 * self.cell - top;
                for index in 0..8 {
                    let mut hash = DefaultHasher::new();
                    (self.cell as u32, x, y, index).hash(&mut hash);
                    let bits = hash.finish();
                    let sample = |shift: u32| ((bits >> shift) as u16) as f64 / 65536.0;
                    // Below half scale keep the brightest stars in proportion
                    // to projected area. A short fade avoids sudden cutoffs.
                    let brightness = sample(32);
                    let light =
                        ((4.0 * scale * scale + brightness - 1.0) * 20.0 + 1.0).clamp(0.0, 1.0);
                    if light == 0.0 {
                        continue;
                    }
                    let cx = (ox + sample(0) * self.cell) * scale;
                    let cy = (oy + sample(16) * self.cell) * scale;
                    let radius = 0.76
                        + 0.52 * self.parallax
                        + (0.34 + 0.96 * self.parallax) * brightness.powi(3);
                    let radius = (0.35 + (radius - 0.35) * scale.sqrt()).clamp(0.7, 5.0);
                    disc(pixels, size, cx, cy, radius, light);
                }
            }
        }
    }
}

// One pixel of antialiasing keeps small stars visible between pixel centres.
fn disc(pixels: &mut [u8], size: (i32, i32), cx: f64, cy: f64, radius: f64, light: f64) {
    let bounds = |c: f64, limit: i32| {
        ((c - radius).floor() as i32).max(0)..((c + radius).ceil() as i32).min(limit)
    };
    for y in bounds(cy, size.1) {
        let dy = y as f64 + 0.5 - cy;
        for x in bounds(cx, size.0) {
            let dx = x as f64 + 0.5 - cx;
            let distance = (dx * dx + dy * dy).sqrt();
            let t = (radius + 0.5 - distance).clamp(0.0, 1.0);
            let value = (255.0 * light * t * t * (3.0 - 2.0 * t)).round() as u8;
            let start = (y as usize * size.0 as usize + x as usize) * 4;
            if value > pixels[start] {
                pixels[start..start + 4].fill(value);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn motion_stays_behind_the_window_plane() {
        for zoom in [0.125, 0.5, 1.0, 2.0, 8.0] {
            let mut previous = 0.0;
            for layer in LAYERS {
                let pan = layer.scale(zoom) * layer.parallax;
                assert!(previous < pan && pan < zoom);
                previous = pan;

                let pointer = 312.25;
                let anchor = 10_000_000.0;
                let project = |z: f64| {
                    let left = anchor - pointer / z;
                    ((anchor - left) * layer.parallax + 30.0) * layer.scale(z)
                };
                let growth = (project(zoom) - pointer) / (project(1.0) - pointer);
                assert!((zoom.min(1.0)..=zoom.max(1.0)).contains(&growth));
            }
        }
    }

    #[test]
    fn panning_keeps_identical_pixels_across_distant_cell_boundaries() {
        const SIZE: (i32, i32) = (640, 360);
        const ROW: usize = SIZE.0 as usize * 4;
        let mut before = vec![0; ROW * SIZE.1 as usize];
        let mut after = before.clone();
        for layer in LAYERS {
            before.fill(0);
            after.fill(0);
            layer.draw(&mut before, SIZE, (10_000_000.0, -10_000_000.0), 1.0);
            layer.draw(&mut after, SIZE, (10_000_100.0, -10_000_000.0), 1.0);
            let shift = (layer.parallax * 100.0).round() as usize * 4;
            assert!(before.contains(&255));
            let (rows, _) = before.as_chunks::<ROW>();
            let (shifted, _) = after.as_chunks::<ROW>();
            for (a, b) in rows.iter().zip(shifted) {
                assert_eq!(a[shift..], b[..b.len() - shift]);
            }
        }
    }
}
