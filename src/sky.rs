//! A single opaque background surface. Client redraws reuse the uploaded texture.

mod stars;

use smithay::{
    backend::{
        allocator::Fourcc,
        renderer::{
            element::{
                Kind,
                memory::{MemoryRenderBuffer, MemoryRenderBufferRenderElement},
            },
            gles::{GlesError, GlesRenderer},
        },
    },
    utils::{Physical, Rectangle, Size, Transform},
};

#[derive(Clone, Copy, PartialEq)]
struct View {
    size: Size<i32, Physical>,
    origin: (f64, f64),
    zoom: f64,
}

#[derive(Default)]
pub struct Sky {
    view: Option<View>,
    buffer: MemoryRenderBuffer,
}

impl Sky {
    pub fn element(
        &mut self,
        renderer: &mut GlesRenderer,
        size: Size<i32, Physical>,
        origin: (f64, f64),
        zoom: f64,
    ) -> Result<MemoryRenderBufferRenderElement<GlesRenderer>, GlesError> {
        let view = View { size, origin, zoom };
        if self.view != Some(view) {
            let area = Rectangle::from_size((size.w, size.h).into());
            if self.view.is_none_or(|old| old.size != size) {
                self.buffer = MemoryRenderBuffer::new(
                    Fourcc::Xbgr8888,
                    area.size,
                    1,
                    Transform::Normal,
                    Some(vec![area]),
                );
            }
            self.buffer.render().draw(|pixels| {
                stars::paint(pixels, (size.w, size.h), origin, zoom);
                Ok::<_, GlesError>(vec![area])
            })?;
            self.view = Some(view);
        }

        MemoryRenderBufferRenderElement::from_buffer(
            renderer,
            (0.0, 0.0),
            &self.buffer,
            None,
            None,
            None,
            Kind::Unspecified,
        )
    }
}
