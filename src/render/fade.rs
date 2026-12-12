//! Keep the old and live window pictures at their own resolutions. Mixing
//! premultiplied pixels before composition also works for translucent windows.

use kibernon::space::{Fade, Space, View, WindowId};
use smithay::{
    backend::{
        allocator::Fourcc,
        renderer::{
            Bind, Frame, ImportMem, Offscreen, Renderer, Texture,
            element::{
                Kind,
                surface::render_elements_from_surface_tree,
                texture::{TextureBuffer, TextureRenderElement},
            },
            gles::{
                GlesError, GlesRenderer, GlesTarget, GlesTexProgram, GlesTexture, Uniform,
                UniformName, UniformType, element::TextureShaderElement,
            },
            utils::draw_render_elements,
        },
    },
    utils::{Physical, Point, Rectangle, Serial, Transform},
};

use super::{Scene, scaled};

type Bounds = Rectangle<i32, Physical>;

type Padding = Point<i32, Physical>;

fn padded(bounds: Bounds, padding: Padding) -> Bounds {
    Bounds::new(
        bounds.loc - padding,
        bounds.size + padding.to_size().upscale(2),
    )
}

fn output_padding(before: Bounds, after: Bounds, output: Bounds) -> Padding {
    let extent = |gap: i32, pixels: i32, native: i32| {
        (f64::from(gap) * f64::from(pixels) / f64::from(native)).ceil() as i32
    };
    (
        extent(before.loc.x, output.size.w, before.size.w.min(after.size.w)),
        extent(before.loc.y, output.size.h, before.size.h.min(after.size.h)),
    )
        .into()
}

pub(super) struct Crossfade {
    program: GlesTexProgram,
    pictures: Option<Pictures>,
}

struct Pictures {
    window: WindowId,
    serial: Serial,
    revision: u64,
    texture: GlesTexture,
    before: Bounds,
    after: Bounds,
    progress: f32,
    sampling: [f32; 2],
}

impl Crossfade {
    pub fn new(
        renderer: &mut GlesRenderer,
        output: &mut GlesTarget<'_>,
    ) -> Result<Self, GlesError> {
        let program = renderer.compile_custom_texture_shader(
            include_str!("fade.frag"),
            &[
                UniformName::new("before", UniformType::_2f),
                UniformName::new("after", UniformType::_2f),
                UniformName::new("progress", UniformType::_1f),
                UniformName::new("oldFilter", UniformType::_4f),
                UniformName::new("newFilter", UniformType::_4f),
                UniformName::new("padding", UniformType::_2f),
                UniformName::new("extent", UniformType::_2f),
                UniformName::new("spread", UniformType::_4f),
            ],
        )?;
        warm_up(renderer, output, &program)?;
        Ok(Self {
            program,
            pictures: None,
        })
    }

    pub fn prepare(&mut self, renderer: &mut GlesRenderer, space: &Space) -> Result<(), GlesError> {
        let Some((view, fade, padding)) = space.fade() else {
            self.pictures = None;
            return Ok(());
        };
        if let Some(pair) = &mut self.pictures
            && pair.serial == fade.serial
        {
            if pair.revision != fade.revision {
                // A desynchronized child can replace its viewport and pixels
                // before the parent commits the new geometry. Never write
                // any part of that tree back into the outgoing picture.
                if !fade.waiting() {
                    pair.paint(renderer, view, pair.after, None)?;
                }
                pair.revision = fade.revision;
            }
            pair.progress = fade.progress as f32;
            pair.sampling = fade.sampling;
        } else {
            let mut pair = Pictures::new(renderer, view, fade, padding.to_physical(1).to_point())?;
            // Reversing in flight starts with the mixture just displayed.
            let previous = self.element(renderer, view, pair.before);
            pair.paint(renderer, view, pair.before, previous)?;
            self.pictures = Some(pair);
        }
        Ok(())
    }

    pub fn element(&self, renderer: &GlesRenderer, view: &View, bounds: Bounds) -> Option<Scene> {
        let pair = self.pictures.as_ref().filter(|p| p.window == view.id)?;
        let size = pair.texture.size().to_logical(1, Transform::Normal);
        let buffer =
            TextureBuffer::from_texture(renderer, pair.texture.clone(), 1, Transform::Normal, None);
        let area = padded(bounds, output_padding(pair.before, pair.after, bounds));
        let texture = TextureRenderElement::from_texture_buffer(
            area.loc.to_f64(),
            &buffer,
            None,
            Some(Rectangle::from_size(size.to_f64())),
            Some(area.size.to_logical(1)),
            Kind::Unspecified,
        );
        Some(Scene::Blend(TextureShaderElement::new(
            texture,
            self.program.clone(),
            uniforms(
                pair.before,
                pair.after,
                bounds,
                pair.progress,
                pair.sampling,
            )
            .to_vec(),
        )))
    }
}

impl Pictures {
    fn new(
        renderer: &mut GlesRenderer,
        view: &View,
        fade: &Fade,
        padding: Padding,
    ) -> Result<Self, GlesError> {
        let a = fade.before.size;
        let b = fade.after;
        let size = (a.w.max(b.w) + 2 * padding.x, a.h + b.h + 4 * padding.y).into();
        let texture = renderer.create_buffer(Fourcc::Abgr8888, size)?;
        Ok(Self {
            window: view.id,
            serial: fade.serial,
            revision: fade.revision,
            texture,
            before: Bounds::new(padding, a.to_physical(1)),
            after: Bounds::new((padding.x, a.h + 3 * padding.y).into(), b.to_physical(1)),
            progress: 0.0,
            sampling: fade.sampling,
        })
    }

    fn paint(
        &mut self,
        renderer: &mut GlesRenderer,
        view: &View,
        area: Bounds,
        previous: Option<Scene>,
    ) -> Result<(), GlesError> {
        let elements = if let Some(previous) = previous {
            vec![previous]
        } else {
            let geometry = view.window.geometry();
            let scale = area.size.to_f64() / geometry.size.to_physical(1).to_f64();
            let root = area.loc - geometry.loc.to_physical_precise_round(scale);
            let surfaces = render_elements_from_surface_tree(
                renderer,
                view.root(),
                root,
                1.0,
                1.0,
                Kind::Unspecified,
            );
            scaled(surfaces, root, scale).collect()
        };
        let size = self
            .texture
            .size()
            .to_logical(1, Transform::Normal)
            .to_physical(1);
        let mut target = renderer.bind(&mut self.texture)?;
        let mut frame = renderer.render(&mut target, size, Transform::Normal)?;
        let area = padded(area, self.before.loc);
        frame.clear([0.0; 4].into(), &[area])?;
        draw_render_elements::<GlesRenderer, _, _>(&mut frame, 1.0, &elements, &[area])?;
        let _ = frame.finish()?;
        Ok(())
    }
}

// Sample symmetrically about each pixel center. At 1:1, a smoothstep
// interpolation of alternating texels has RMS contrast sqrt(17/35) across
// all subpixel phases. Ease towards that contrast before the first stretch.
// At half scale, keep opposite texels paired as their sampling phase drifts.
fn radius(source: i32, output: i32, strength: f32) -> f32 {
    if source == output {
        0.5 * (1.0 - (17.0_f32 / 35.0).sqrt()) * strength
    } else if source == 2 * output {
        0.5 + 0.125 * strength
    } else {
        let scale = output as f32 / source as f32;
        let reduction = ((1.0 - scale) / 0.45).clamp(0.0, 1.0);
        // Complete the low-pass filter before a pair of source texels
        // ceases to line up with a single output pixel.
        0.5 * (strength * 2.0).min(1.0) * reduction.sqrt()
    }
}

// Interpolate with a cubic curve near native size. At exactly double
// size every sample also falls at one of just two phases (1/4 and 3/4).
// Ease those towards their texels before the phase starts drifting.
fn curve(source: i32, output: i32) -> f32 {
    if output == 2 * source {
        return 1.0;
    }
    (1.0 - 4.0 * (1.0 - output as f32 / source as f32).abs()).max(0.0)
}

// Beyond 2:1, extend the filter with a 1:2:1 tent on each axis. Grow
// its variance (half the squared spacing) with the area to be averaged.
// At spacing two, consecutive texel pairs just touch.
fn spread(source: i32, output: i32, strength: f32) -> f32 {
    let width = source as f32 / output.max(1) as f32;
    ((width * width - 4.0) * 0.5).clamp(0.0, 4.0).sqrt() * strength
}

fn uniforms(
    before: Bounds,
    after: Bounds,
    output: Bounds,
    progress: f32,
    sampling: [f32; 2],
) -> [Uniform<'static>; 8] {
    let extra = output_padding(before, after, output);
    let dimensions = |area: Bounds| (area.size.w as f32, area.size.h as f32);
    let filter = |area: Bounds, strength| {
        (
            radius(area.size.w, output.size.w, strength),
            radius(area.size.h, output.size.h, strength),
            strength * curve(area.size.w, output.size.w),
            strength * curve(area.size.h, output.size.h),
        )
    };
    [
        Uniform::new("before", dimensions(before)),
        Uniform::new("after", dimensions(after)),
        Uniform::new("progress", progress),
        Uniform::new("oldFilter", filter(before, sampling[0])),
        Uniform::new("newFilter", filter(after, sampling[1])),
        Uniform::new(
            "spread",
            (
                spread(before.size.w, output.size.w, sampling[0]),
                spread(before.size.h, output.size.h, sampling[0]),
                spread(after.size.w, output.size.w, sampling[1]),
                spread(after.size.h, output.size.h, sampling[1]),
            ),
        ),
        Uniform::new("padding", (before.loc.x as f32, before.loc.y as f32)),
        Uniform::new(
            "extent",
            (
                extra.x as f32 / output.size.w.max(1) as f32,
                extra.y as f32 / output.size.h.max(1) as f32,
            ),
        ),
    ]
}

// Some drivers compile each combination of shader and framebuffer on
// first draw. Exercise both passes before a movement starts its clock.
fn warm_up(
    renderer: &mut GlesRenderer,
    output: &mut GlesTarget<'_>,
    program: &GlesTexProgram,
) -> Result<(), GlesError> {
    let sample = Bounds::from_size((3, 3).into());
    let area = Bounds::from_size((3, 6).into());
    let size = area.size.to_logical(1).to_buffer(1, Transform::Normal);
    let source = renderer.import_memory(&[0; 3 * 6 * 4], Fourcc::Argb8888, size, false)?;
    let mut pair: GlesTexture = renderer.create_buffer(Fourcc::Abgr8888, size)?;
    {
        let mut target = renderer.bind(&mut pair)?;
        let mut frame = renderer.render(&mut target, area.size, Transform::Normal)?;
        frame.clear([0.0; 4].into(), &[area])?;
        frame.render_texture_at(
            &source,
            (0, 0).into(),
            1,
            1.0,
            Transform::Normal,
            &[area],
            &[],
            1.0,
        )?;
        let _ = frame.finish()?;
    }
    let mut frame = renderer.render(output, area.size, Transform::Flipped180)?;
    frame.render_texture_from_to(
        &pair,
        Rectangle::from_size(size.to_f64()),
        area,
        &[area],
        &[],
        Transform::Normal,
        1.0,
        Some(program),
        &uniforms(sample, sample, sample, 0.5, [1.0; 2]),
    )?;
    let _ = frame.finish()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{curve, radius, spread};

    #[test]
    fn widen_the_footprint_only_for_large_reductions() {
        assert_eq!(spread(1280, 800, 1.0), 0.0);
        assert_eq!(spread(1280, 640, 1.0), 0.0);
        assert_eq!(spread(1280, 360, 0.0), 0.0);
        assert!(spread(1280, 480, 1.0) > spread(1280, 560, 1.0));
        assert_eq!(spread(1280, 360, 1.0), 2.0);
    }

    #[test]
    fn use_cubic_interpolation_at_native_and_double_scale() {
        assert_eq!(curve(720, 720), 1.0);
        assert_eq!(curve(720, 360), 0.0);
        assert_eq!(curve(720, 1440), 1.0);
        assert_eq!(curve(720, 1080), 0.0);
        assert!((curve(720, 719) - curve(720, 721)).abs() < 1e-6);
    }

    #[test]
    fn preserve_still_samples_at_both_exact_reductions() {
        // At native size the taps coincide. At 2:1 the center is
        // halfway between texels so the taps read one texel apiece.
        assert_eq!(radius(720, 720, 0.0), 0.0);
        assert_eq!(radius(720, 360, 0.0), 0.5);
        assert_eq!(radius(720, 1440, 0.0), 0.0);
        assert!(radius(720, 720, 1.0) > radius(720, 720, 0.5));
        assert_eq!(radius(720, 361, 1.0), 0.5);
        assert_eq!(radius(1280, 360, 1.0), 0.5);
    }
}
