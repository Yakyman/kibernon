//! Keep the old and live window pictures at their own resolutions. Mixing
//! premultiplied pixels before composition also works for translucent windows.

mod shader;

use kibernon::space::{Fade, Space, View, WindowId};
use smithay::{
    backend::{
        allocator::Fourcc,
        renderer::{
            Bind, Frame, Offscreen, Renderer, Texture,
            element::{
                Kind,
                surface::render_elements_from_surface_tree,
                texture::{TextureBuffer, TextureRenderElement},
            },
            gles::{
                GlesError, GlesRenderer, GlesTarget, GlesTexProgram, GlesTexture,
                element::TextureShaderElement,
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
        let program = shader::compile(renderer, output)?;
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
        let (extra, uniforms) = shader::parameters(
            pair.before,
            pair.after,
            bounds,
            pair.progress,
            pair.sampling,
        );
        let area = padded(bounds, extra);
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
            uniforms.to_vec(),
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
