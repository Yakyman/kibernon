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
    utils::{Physical, Rectangle, Serial, Transform},
};

use super::{Scene, scaled};

type Bounds = Rectangle<i32, Physical>;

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
    reversed: bool,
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
            ],
        )?;
        warm_up(renderer, output, &program)?;
        Ok(Self {
            program,
            pictures: None,
        })
    }

    pub fn prepare(&mut self, renderer: &mut GlesRenderer, space: &Space) -> Result<(), GlesError> {
        let Some((view, fade)) = space.fade() else {
            self.pictures = None;
            return Ok(());
        };
        if let Some(pair) = &mut self.pictures
            && pair.serial == fade.serial
        {
            if pair.revision != fade.revision {
                // Keep showing live updates until the resize, then preserve
                // the last old picture and update only the new one.
                if !fade.waiting() {
                    pair.paint(renderer, view, pair.after, None)?;
                } else if !pair.reversed && view.window.geometry().size == fade.before {
                    pair.paint(renderer, view, pair.before, None)?;
                }
                pair.revision = fade.revision;
            }
            pair.progress = fade.progress as f32;
        } else {
            let mut pair = Pictures::new(renderer, view, fade)?;
            // Reversing in flight starts with the mixture just displayed.
            let previous = self.element(renderer, view, pair.before);
            pair.reversed = previous.is_some();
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
        let texture = TextureRenderElement::from_texture_buffer(
            bounds.loc.to_f64(),
            &buffer,
            None,
            Some(Rectangle::from_size(size.to_f64())),
            Some(bounds.size.to_logical(1)),
            Kind::Unspecified,
        );
        Some(Scene::Blend(TextureShaderElement::new(
            texture,
            self.program.clone(),
            uniforms(pair.before, pair.after, pair.progress).to_vec(),
        )))
    }
}

impl Pictures {
    fn new(renderer: &mut GlesRenderer, view: &View, fade: &Fade) -> Result<Self, GlesError> {
        let a = fade.before;
        let b = fade.after;
        let size = (a.w.max(b.w), a.h + b.h).into();
        let texture = renderer.create_buffer(Fourcc::Abgr8888, size)?;
        Ok(Self {
            window: view.id,
            serial: fade.serial,
            revision: fade.revision,
            texture,
            before: Bounds::from_size(a.to_physical(1)),
            after: Bounds::new((0, a.h).into(), b.to_physical(1)),
            progress: 0.0,
            reversed: false,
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
        frame.clear([0.0; 4].into(), &[area])?;
        draw_render_elements::<GlesRenderer, _, _>(&mut frame, 1.0, &elements, &[area])?;
        let _ = frame.finish()?;
        Ok(())
    }
}

fn uniforms(before: Bounds, after: Bounds, progress: f32) -> [Uniform<'static>; 3] {
    let dimensions = |area: Bounds| (area.size.w as f32, area.size.h as f32);
    [
        Uniform::new("before", dimensions(before)),
        Uniform::new("after", dimensions(after)),
        Uniform::new("progress", progress),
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
        &uniforms(sample, sample, 0.5),
    )?;
    let _ = frame.finish()?;
    Ok(())
}
