//! Shows the pages of the owner's server in a window of its own, with an icon next to the clock.
//! See ADR 0020. The page gets nothing from the app: there are no commands and no capabilities.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod address;
mod notices;

use std::net::{TcpStream, ToSocketAddrs};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::SeqCst};
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;
use std::{fs, thread};

use address::origin_of;
use notices::{Found, Notice, Notices};
use serde::{Deserialize, Serialize};
use tauri::menu::{CheckMenuItem, MenuBuilder};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::NewWindowResponse;
use tauri::{
    AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_autostart::ManagerExt;
use windows::Data::Xml::Dom::XmlDocument;
use windows::Foundation::TypedEventHandler;
use windows::UI::Notifications::{
    NotificationSetting, ToastNotification, ToastNotificationManager, ToastNotifier,
};
use windows::core::HSTRING;

const HIDDEN: &str = "--hidden";
const LOCAL: bool = cfg!(debug_assertions);
/// The app's own page, `ui/index.html`.
const OWN: &str = "http://tauri.localhost";
/// The page explains its notices differently here (`features/notifications/push.ts`).
const MARK: &str = "window.cielithWindows = true";

#[derive(Clone, Deserialize, Serialize)]
#[serde(default)]
struct Saved {
    address: Option<String>,
    notices: bool,
}

impl Default for Saved {
    fn default() -> Self {
        Self {
            address: None,
            notices: true,
        }
    }
}

struct Shell {
    file: PathBuf,
    saved: Mutex<Saved>,
    /// The app's own page is on screen. The server's page can neither open it nor send its form.
    asking: AtomicBool,
    /// Changes with each address, so that waiting for the previous one stops.
    attempt: AtomicU64,
}

impl Shell {
    fn saved(&self) -> MutexGuard<'_, Saved> {
        self.saved.lock().unwrap()
    }

    fn save(&self, change: impl FnOnce(&mut Saved)) {
        let mut saved = self.saved();
        change(&mut saved);
        let text = serde_json::to_string(&*saved).unwrap();
        // If it cannot be written, this run still works and the next one asks again.
        let _ = self
            .file
            .parent()
            .map(fs::create_dir_all)
            .and_then(|_| fs::write(&self.file, text).ok());
    }
}

fn main() {
    tauri::Builder::default()
        // First, so a second start only shows the window of the first.
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show(app)))
        .plugin(
            tauri_plugin_autostart::Builder::new()
                .arg(HIDDEN)
                .app_name("CIELITH")
                .build(),
        )
        .setup(|app| {
            let file = app.path().app_config_dir()?.join("app.json");
            let saved: Saved = fs::read(&file)
                .ok()
                .and_then(|text| serde_json::from_slice(&text).ok())
                .unwrap_or_default();
            let address = saved.address.clone();
            app.manage(Shell {
                file,
                saved: Mutex::new(saved),
                asking: AtomicBool::new(true),
                attempt: AtomicU64::new(0),
            });
            // Without an address there is nothing to do in the background.
            let hidden = address.is_some() && std::env::args().any(|arg| arg == HIDDEN);
            open_window(app.handle(), address.as_deref(), !hidden)?;
            add_tray(app.handle())?;
            if let Some(address) = address {
                connect(app.handle(), address);
            }
            watch(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            // It stays next to the clock, where notices still arrive.
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("the app could not start");
}

fn window(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window("main")
}

fn show(app: &AppHandle) {
    if let Some(window) = window(app) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn open_window(app: &AppHandle, address: Option<&str>, visible: bool) -> tauri::Result<()> {
    let page = match address {
        Some(address) => own_page(&[("connecting", address)]),
        None => own_page(&[]),
    };
    let page = page
        .as_str()
        .trim_start_matches(OWN)
        .trim_start_matches('/');
    let handle = app.clone();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::App(page.into()))
        .title("CIELITH")
        .inner_size(1280.0, 760.0)
        .min_inner_size(400.0, 480.0)
        .center()
        .background_color(tauri::window::Color(0x0e, 0x12, 0x1a, 0xff))
        .visible(visible)
        .zoom_hotkeys_enabled(true)
        .initialization_script(MARK)
        .on_navigation(move |url| may_open(&handle, url))
        .on_new_window(|url, _| {
            open_outside(&url);
            NewWindowResponse::Deny
        })
        .build()?;
    Ok(())
}

/// The window only shows the owner's server and the app's own page.
fn may_open(app: &AppHandle, url: &Url) -> bool {
    let shell = app.state::<Shell>();
    let origin = url.origin().ascii_serialization();
    if origin == OWN {
        if !shell.asking.load(SeqCst) {
            return false;
        }
        if url.path() == "/connect" {
            send_form(app, url);
            return false;
        }
        if !url.query_pairs().any(|(name, _)| name == "connecting") {
            shell.attempt.fetch_add(1, SeqCst);
        }
        return true;
    }
    if shell.saved().address.as_deref() == Some(&origin) {
        shell.asking.store(false, SeqCst);
        return true;
    }
    open_outside(url);
    false
}

fn open_outside(url: &Url) {
    if matches!(url.scheme(), "http" | "https" | "mailto") {
        let _ = tauri_plugin_opener::open_url(url.as_str(), None::<&str>);
    }
}

fn own_page(query: &[(&str, &str)]) -> Url {
    Url::parse_with_params(&format!("{OWN}/index.html"), query).expect("a valid address")
}

fn open_own_page(app: &AppHandle, query: &[(&str, &str)]) {
    app.state::<Shell>().asking.store(true, SeqCst);
    if let Some(window) = window(app) {
        let _ = window.navigate(own_page(query));
    }
}

fn starts_with_windows(app: &AppHandle) -> bool {
    app.autolaunch().is_enabled().unwrap_or(false)
}

fn start_with_windows(app: &AppHandle, wanted: bool) {
    if wanted != starts_with_windows(app) {
        let start = app.autolaunch();
        let _ = if wanted {
            start.enable()
        } else {
            start.disable()
        };
    }
}

fn send_form(app: &AppHandle, url: &Url) {
    let sent = |wanted: &str| {
        let mut fields = url.query_pairs();
        fields
            .find(|(name, _)| name == wanted)
            .map(|(_, value)| value.into_owned())
    };
    let typed = sent("address").unwrap_or_default();
    let start = sent("start").is_some();
    let Some(address) = origin_of(&typed, LOCAL) else {
        let app = app.clone();
        thread::spawn(move || {
            let mut query = vec![("address", typed.as_str()), ("wrong", "")];
            if start {
                query.push(("start", ""));
            }
            open_own_page(&app, &query);
        });
        return;
    };
    start_with_windows(app, start);
    let _ = app
        .state::<Items>()
        .start
        .set_checked(starts_with_windows(app));
    app.state::<Shell>()
        .save(|saved| saved.address = Some(address.clone()));
    connect(app, address);
}

/// Opens the server when it answers. At the start of Windows, the private network may not be
/// ready yet, and the browser would only show an error.
fn connect(app: &AppHandle, address: String) {
    let app = app.clone();
    let attempt = app.state::<Shell>().attempt.fetch_add(1, SeqCst) + 1;
    thread::spawn(move || {
        let current = || app.state::<Shell>().attempt.load(SeqCst) == attempt;
        let Ok(url) = Url::parse(&address) else {
            return;
        };
        if !answers(&url) {
            open_own_page(&app, &[("connecting", &address)]);
            while current() && !answers(&url) {
                thread::sleep(Duration::from_secs(3));
            }
        }
        if let (true, Some(window)) = (current(), window(&app)) {
            let _ = window.navigate(url);
        }
    });
}

fn answers(url: &Url) -> bool {
    let place = (
        url.host_str().unwrap_or(""),
        url.port_or_known_default().unwrap_or(443),
    );
    place.to_socket_addrs().is_ok_and(|mut found| {
        found.any(|address| TcpStream::connect_timeout(&address, Duration::from_secs(5)).is_ok())
    })
}

struct Items {
    notices: CheckMenuItem<tauri::Wry>,
    start: CheckMenuItem<tauri::Wry>,
}

fn label_notices(app: &AppHandle) {
    let label = if blocked(app) {
        "Notifications (off in Windows)"
    } else {
        "Notifications"
    };
    let _ = app.state::<Items>().notices.set_text(label);
}

fn add_tray(app: &AppHandle) -> tauri::Result<()> {
    let notices = app.state::<Shell>().saved().notices;
    let start = starts_with_windows(app);
    let notices =
        CheckMenuItem::with_id(app, "notices", "Notifications", true, notices, None::<&str>)?;
    let start = CheckMenuItem::with_id(
        app,
        "start",
        "Start with Windows",
        true,
        start,
        None::<&str>,
    )?;
    let menu = MenuBuilder::new(app)
        .text("open", "Open CIELITH")
        .separator()
        .items(&[&notices, &start])
        .text("address", "Change address")
        .separator()
        .text("quit", "Quit")
        .build()?;
    app.manage(Items {
        notices: notices.clone(),
        start: start.clone(),
    });
    label_notices(app);
    TrayIconBuilder::new()
        .icon(
            app.default_window_icon()
                .expect("in tauri.conf.json")
                .clone(),
        )
        .tooltip("CIELITH")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(move |app, event| match event.id().as_ref() {
            "open" => show(app),
            "notices" => {
                let wanted = notices.is_checked().unwrap_or(true);
                app.state::<Shell>().save(|saved| saved.notices = wanted);
                if wanted && blocked(app) {
                    let _ =
                        tauri_plugin_opener::open_url("ms-settings:notifications", None::<&str>);
                }
            }
            "start" => {
                start_with_windows(app, start.is_checked().unwrap_or(false));
                let _ = start.set_checked(starts_with_windows(app));
            }
            "address" => {
                let address = app.state::<Shell>().saved().address.clone();
                let mut query = vec![("address", address.as_deref().unwrap_or(""))];
                if starts_with_windows(app) {
                    query.push(("start", ""));
                }
                open_own_page(app, &query);
                show(app);
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

/// Every minute, asks the server from its own page what waits, and shows what is new.
fn watch(app: AppHandle) {
    thread::spawn(move || {
        let (send, receive) = std::sync::mpsc::channel::<String>();
        let mut notices = Notices::default();
        loop {
            thread::sleep(Duration::from_secs(50));
            label_notices(&app);
            let Some(window) = window(&app) else { continue };
            if app.state::<Shell>().asking.load(SeqCst) {
                continue;
            }
            let _ = window.eval(notices::LOOK);
            thread::sleep(Duration::from_secs(10));
            let send = send.clone();
            let _ = window.eval_with_callback(notices::TAKE, move |found| {
                let _ = send.send(found);
            });
            let Ok(found) = receive.recv_timeout(Duration::from_secs(5)) else {
                continue;
            };
            // Nothing found yet, or the server did not answer: the next minute.
            let Ok(found) = serde_json::from_str::<Found>(&found) else {
                continue;
            };
            let open = window.is_visible().unwrap_or(false);
            let new = notices.new_in(found, open);
            if app.state::<Shell>().saved().notices {
                for notice in new {
                    let _ = tell(&app, notice);
                }
            }
        }
    });
}

fn notifier(app: &AppHandle) -> windows::core::Result<ToastNotifier> {
    // Windows only shows notices of an app with a shortcut, which the installer makes.
    let sender = if LOCAL {
        r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
    } else {
        &app.config().identifier
    };
    ToastNotificationManager::CreateToastNotifierWithId(&sender.into())
}

/// The owner turned them off in the settings of Windows, for this app or for all.
fn blocked(app: &AppHandle) -> bool {
    notifier(app)
        .and_then(|notifier| notifier.Setting())
        .is_ok_and(|setting| setting != NotificationSetting::Enabled)
}

fn tell(app: &AppHandle, Notice(title, page): Notice) -> windows::core::Result<()> {
    let content = XmlDocument::new()?;
    content.LoadXml(&HSTRING::from(format!(
        "<toast><visual><binding template='ToastGeneric'><text>{title}</text></binding></visual></toast>"
    )))?;
    let toast = ToastNotification::CreateToastNotification(&content)?;
    let handle = app.clone();
    toast.Activated(&TypedEventHandler::new(move |_, _| {
        open_notice(&handle, page);
        Ok(())
    }))?;
    notifier(app)?.Show(&toast)
}

/// It only opens the app: approving needs the exact action on screen.
fn open_notice(app: &AppHandle, page: &str) {
    // An open window stays as it is: something may be half written in it.
    if let Some(window) = window(app)
        && !window.is_visible().unwrap_or(true)
        && !app.state::<Shell>().asking.load(SeqCst)
    {
        let _ = window.eval(format!(
            "history.pushState(null, '', '{page}'); dispatchEvent(new PopStateEvent('popstate'))"
        ));
    }
    show(app);
}
