use std::{
    ffi::OsString,
    os::fd::AsFd,
    process::{Child, Command},
    sync::Arc,
    time::{Duration, Instant},
};

use kibernon::{config::Config, space::Space};
use smithay::{
    backend::{renderer::ImportMemWl, winit::WinitEvent},
    desktop::{PopupGrab, PopupManager},
    input::{Seat, SeatState, keyboard::XkbConfig},
    output::Output,
    reexports::{
        calloop::{EventLoop, Interest, Mode, PostAction, generic::Generic},
        wayland_server::{Display, DisplayHandle},
    },
    wayland::{
        compositor::CompositorState, output::OutputManagerState,
        selection::data_device::DataDeviceState, shell::kde::decoration::KdeDecorationState,
        shell::xdg::XdgShellState, shm::ShmState, socket::ListeningSocketSource,
        viewporter::ViewporterState,
    },
};

use crate::{Result, input::Input, protocol::ClientState, render::Renderer};

pub struct Server {
    pub display: DisplayHandle,
    pub seat: Seat<Self>,
    pub seat_state: SeatState<Self>,
    pub compositor: CompositorState,
    pub shell: XdgShellState,
    pub kde_decoration: KdeDecorationState,
    pub shm: ShmState,
    pub data_device: DataDeviceState,
    pub popups: PopupManager,
    pub popup_grab: Option<PopupGrab<Self>>,
    pub space: Space,
    pub input: Input,
    pub config: Config,
    pub dirty: bool,
    redraw: bool,
    pub quit: bool,
    socket: OsString,
    children: Vec<Child>,
}

impl Server {
    fn new(
        config: Config,
        display: DisplayHandle,
        renderer: &mut Renderer,
        socket: OsString,
    ) -> Result<Self> {
        let size = renderer.backend.window_size();
        let space = Space::new(&config.engine, size).ok_or("Unknown engine")?;
        let mut seats = SeatState::new();
        let mut seat = seats.new_wl_seat(&display, "nested");
        seat.add_keyboard(keymap(&config), 350, 25)?;
        seat.add_pointer();
        OutputManagerState::new_with_xdg_output::<Self>(&display);
        ViewporterState::new::<Self>(&display);
        renderer.output.create_global::<Self>(&display);
        let shm = ShmState::new::<Self>(&display, renderer.backend.renderer().shm_formats());
        let input = Input::new(size.to_f64().to_point().downscale(2.0));
        Ok(Self {
            compositor: CompositorState::new::<Self>(&display),
            shell: XdgShellState::new_with_capabilities::<Self>(&display, []),
            kde_decoration: crate::decoration::register(&display),
            data_device: DataDeviceState::new::<Self>(&display),
            display,
            seat,
            seat_state: seats,
            shm,
            popups: PopupManager::default(),
            popup_grab: None,
            space,
            input,
            config,
            socket,
            children: Vec::new(),
            dirty: true,
            redraw: false,
            quit: false,
        })
    }

    pub fn spawn(&mut self, argv: &[String]) {
        let Some((program, args)) = argv.split_first() else {
            return;
        };
        match Command::new(program)
            .args(args)
            .env("WAYLAND_DISPLAY", &self.socket)
            .env_remove("WAYLAND_SOCKET")
            .env_remove("DISPLAY")
            .spawn()
        {
            Ok(child) => self.children.push(child),
            Err(err) => eprintln!("Could not start {program}: {err}"),
        }
    }

    fn maintain(&mut self) {
        self.children
            .retain_mut(|child| matches!(child.try_wait(), Ok(None)));
        let Some(config) = self.config.poll() else {
            return;
        };
        if config.layouts != self.config.layouts {
            let keyboard = self.seat.get_keyboard().unwrap();
            if let Err(err) = keyboard.set_xkb_config(self, keymap(&config)) {
                eprintln!("Could not switch keyboard layouts: {err}");
                return;
            }
        }
        self.dirty |= config.border != self.config.border;
        self.config = config;
    }

    fn resize(
        &mut self,
        output: &Output,
        size: smithay::utils::Size<i32, smithay::utils::Physical>,
    ) {
        if !size.is_empty() {
            Renderer::resize(output, size);
            self.space.resize_output(size);
            self.dirty = true;
        }
    }
}

fn keymap(config: &Config) -> XkbConfig<'_> {
    XkbConfig {
        layout: &config.layouts,
        ..Default::default()
    }
}

pub fn run(config: Config) -> Result<()> {
    let mut event_loop = EventLoop::<Server>::try_new()?;
    let handle = event_loop.handle();
    let mut display = Display::<Server>::new()?;
    let (mut renderer, events) = Renderer::new()?;
    let listener = ListeningSocketSource::new_auto()?;
    let name = listener.socket_name().to_os_string();
    let mut server = Server::new(config, display.handle(), &mut renderer, name)?;
    handle.insert_source(listener, |stream, _, state| {
        if let Err(err) = state
            .display
            .insert_client(stream, Arc::new(ClientState::default()))
        {
            eprintln!("Client connection failed: {err}");
        }
    })?;

    // Poll a duplicate so the closure can own and safely dispatch the display.
    let fd = display.as_fd().try_clone_to_owned()?;
    handle.insert_source(
        Generic::new(fd, Interest::READ, Mode::Level),
        move |_, _, server| {
            display.dispatch_clients(server)?;
            Ok(PostAction::Continue)
        },
    )?;

    let output = renderer.output.clone();
    handle.insert_source(events, move |event, _, server| match event {
        WinitEvent::Input(event) => server.input_event(event),
        WinitEvent::Focus(false) => server.release_inputs(),
        WinitEvent::Resized { size, .. } => server.resize(&output, size),
        WinitEvent::Redraw => server.redraw = true,
        WinitEvent::CloseRequested => server.quit = true,
        _ => (),
    })?;

    eprintln!(
        "Listening on WAYLAND_DISPLAY={}",
        server.socket.to_string_lossy()
    );
    for command in server.config.autostart.clone() {
        server.spawn(&command);
    }
    let interval = Duration::from_millis(200);
    let mut maintenance = Instant::now() + interval;
    let mut retry = None;
    renderer.backend.window().request_redraw();
    while !server.quit {
        let wake = maintenance.min(retry.unwrap_or(maintenance));
        event_loop.dispatch(wake.saturating_duration_since(Instant::now()), &mut server)?;
        server.popups.cleanup();
        if server.popup_grab.as_ref().is_some_and(PopupGrab::has_ended) {
            server.end_popup_grab();
        }
        if Instant::now() >= maintenance {
            server.maintain();
            maintenance = Instant::now() + interval;
        }
        let now = Instant::now();
        let moving = server.redraw && server.space.advance(now);
        // Capture the outgoing window before flushing a size request. The
        // client may commit its replacement before the next host redraw.
        if server.dirty || server.redraw {
            renderer.prepare(&server.space)?;
        }
        if server.redraw {
            server.refresh_pointer();
            let submitted = renderer.draw(&server.space, server.config.border)?;
            // Identical rounded bounds can leave the output undamaged. No
            // buffer swap then paces redraws. Wait a refresh interval instead
            // of spinning while still dispatching input and client commits.
            retry = (moving && !submitted).then(|| now + Duration::from_millis(16));
            server.dirty = moving && submitted;
            server.redraw = false;
        }
        if server.dirty || retry.is_some_and(|due| due <= Instant::now()) {
            retry = None;
            renderer.backend.window().request_redraw();
        }
        server.display.flush_clients()?;
    }
    Ok(())
}
