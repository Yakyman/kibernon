mod border;
mod fade;

use std::time::Instant;

use kibernon::{config::Border, space::Space};
use smithay::{
    backend::{
        renderer::{
            damage::OutputDamageTracker,
            element::{
                Kind,
                memory::MemoryRenderBufferRenderElement,
                render_elements,
                solid::SolidColorRenderElement,
                surface::{WaylandSurfaceRenderElement, render_elements_from_surface_tree},
                utils::RescaleRenderElement,
            },
            gles::{GlesRenderer, element::TextureShaderElement},
        },
        winit::{WinitEventLoop, WinitGraphicsBackend, init_from_attributes},
    },
    desktop::{PopupManager, space::SpaceElement},
    output::{Mode, Output, PhysicalProperties, Subpixel},
    reexports::winit::{dpi::LogicalSize, window::Window},
    utils::{Physical, Point, Scale, Size, Transform},
};

use crate::{Result as AppResult, sky::Sky};

render_elements! {
    Scene<=GlesRenderer>;
    Surface=RescaleRenderElement<WaylandSurfaceRenderElement<GlesRenderer>>,
    Blend=TextureShaderElement,
    Border=SolidColorRenderElement,
    Sky=MemoryRenderBufferRenderElement<GlesRenderer>,
}

fn scaled(
    surfaces: Vec<WaylandSurfaceRenderElement<GlesRenderer>>,
    root: Point<i32, Physical>,
    scale: Scale<f64>,
) -> impl Iterator<Item = Scene> {
    surfaces.into_iter().map(move |element| {
        Scene::Surface(RescaleRenderElement::from_element(element, root, scale))
    })
}

pub struct Renderer {
    pub backend: WinitGraphicsBackend<GlesRenderer>,
    pub output: Output,
    damage: OutputDamageTracker,
    sky: Sky,
    outline: border::Outline,
    fade: fade::Crossfade,
    start: Instant,
}

impl Renderer {
    pub fn new() -> AppResult<(Self, WinitEventLoop)> {
        let attrs = Window::default_attributes()
            .with_title("Kibernon")
            .with_inner_size(LogicalSize::new(1280, 800))
            .with_decorations(false);
        let (mut backend, events) = init_from_attributes(attrs)?;
        let fade = {
            let (renderer, mut target) = backend.bind()?;
            fade::Crossfade::new(renderer, &mut target)?
        };
        let output = Output::new(
            "nested".to_string(),
            PhysicalProperties {
                size: (0, 0).into(),
                subpixel: Subpixel::Unknown,
                make: "Kibernon".into(),
                model: "Nested".into(),
            },
        );
        Self::resize(&output, backend.window_size());
        let damage = OutputDamageTracker::from_output(&output);
        Ok((
            Self {
                backend,
                fade,
                output,
                damage,
                sky: Sky::default(),
                outline: border::Outline::default(),
                start: Instant::now(),
            },
            events,
        ))
    }

    pub fn resize(output: &Output, size: Size<i32, Physical>) {
        let mode = Mode {
            size,
            refresh: 60_000,
        };
        output.change_current_state(
            Some(mode),
            Some(Transform::Flipped180),
            None,
            Some((0, 0).into()),
        );
        output.set_preferred(mode);
    }

    pub fn prepare(&mut self, space: &Space) -> AppResult<()> {
        self.fade.prepare(self.backend.renderer(), space)?;
        Ok(())
    }

    /// Return whether a frame was submitted to the host.
    pub fn draw(&mut self, space: &Space, border: Border) -> AppResult<bool> {
        let camera = space.camera;
        if camera.size.is_empty() {
            return Ok(false);
        }
        let age = self.backend.buffer_age().unwrap_or(0);
        let (renderer, mut fb) = self.backend.bind()?;
        let mut elements = Vec::new();
        for view in space.stack.iter().rev() {
            let mapping = space.projection(view);
            let visible = mapping.visible(camera.size);
            let bounds = view.window.bbox_with_popups().to_f64();
            let Some(overlap) = visible.intersection(bounds) else {
                view.window.output_leave(&self.output);
                continue;
            };
            view.window.output_enter(&self.output, overlap.to_i32_up());
            // Scale the complete surface tree, including popup offsets, about
            // the snapped root. The output and the sky stay at device scale.
            let root = mapping.root.to_i32_round();
            let geometry = space.geometry(view);
            let mut bounds = geometry.to_physical_precise_round(mapping.scale);
            bounds.loc += root;
            // Front to back. The mark sits outside the window geometry,
            // above any client-drawn margins but below menus and tooltips.
            for (popup, offset) in PopupManager::popups_for_surface(view.root()) {
                let location = geometry.loc + offset - popup.geometry().loc;
                let surfaces = render_elements_from_surface_tree(
                    renderer,
                    popup.wl_surface(),
                    root + location.to_physical(1),
                    1.0,
                    1.0,
                    Kind::Unspecified,
                );
                elements.extend(scaled(surfaces, root, mapping.scale));
            }
            if space.focus == Some(view.id) && border.width > 0 {
                elements.extend(self.outline.elements(bounds, border).map(Scene::Border));
            }
            if let Some(picture) = self.fade.element(renderer, view, bounds) {
                elements.push(picture);
            } else {
                let surfaces = render_elements_from_surface_tree(
                    renderer,
                    view.root(),
                    root,
                    1.0,
                    1.0,
                    Kind::Unspecified,
                );
                elements.extend(scaled(surfaces, root, mapping.scale));
            }
        }
        let origin = (camera.origin.x, camera.origin.y);
        elements.push(Scene::Sky(self.sky.element(
            renderer,
            camera.size,
            origin,
            camera.zoom,
        )?));
        let result =
            self.damage
                .render_output(renderer, &mut fb, age, &elements, [0.0, 0.0, 0.0, 1.0])?;
        drop(fb);
        if let Some(damage) = result.damage {
            self.backend.submit(Some(damage))?;
        }
        let now = self.start.elapsed();
        for view in &space.stack {
            view.window
                .send_frame(&self.output, now, None, |_, _| Some(self.output.clone()));
        }
        Ok(result.damage.is_some())
    }
}
