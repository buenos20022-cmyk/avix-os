//! Лёгкое окно веб-приложения AVIX OS на Tauri (движок WebKitGTK).
//!
//! Один исходник собирается в две программы: Codex Mint и IMEX. Какая из них
//! получилась, определяется по `identifier` из конфигурации сборки
//! (`conf/codex-mint.json` или `conf/imex.json`).
//!
//! Что умеет окно:
//! * одно окно без вкладок и адресной строки, значок в трее, закрытие прячет окно в трей;
//! * второй запуск не открывает копию, а показывает уже запущенное окно;
//! * ссылки на чужие сайты открываются в браузере системы, всплывающие окна
//!   своего сайта и входа через Google открываются внутри (с рабочим `window.opener`);
//! * камера, микрофон и уведомления разрешены только сайту самого приложения.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder};

pub struct Site {
    pub home: &'static str,
    pub title: &'static str,
    /// Свои адреса: всё на этих доменах и их поддоменах считается приложением.
    pub hosts: &'static [&'static str],
    /// Чужие адреса, которые всё же открываются внутри всплывающим окном (вход через Google).
    pub popup_hosts: &'static [&'static str],
}

const CODEX_MINT: Site = Site {
    home: "https://app.glun.uk/",
    title: "Codex Mint",
    hosts: &["glun.uk"],
    popup_hosts: &["accounts.google.com", "google.com", "googleapis.com", "gstatic.com"],
};

const IMEX: Site = Site {
    home: "https://inspiredmax.inspired20000.uk/",
    title: "IMEX",
    hosts: &["inspiredmax.inspired20000.uk"],
    popup_hosts: &[],
};

/// Признак, что значок в трее создан: только тогда закрытие окна прячет его, а не завершает программу.
struct TrayReady;

fn site(app: &AppHandle) -> &'static Site {
    if app.config().identifier.contains("imex") {
        &IMEX
    } else {
        &CODEX_MINT
    }
}

pub fn host_in(url: &Url, hosts: &[&str]) -> bool {
    match url.host_str() {
        Some(h) => hosts
            .iter()
            .any(|d| h == *d || (h.len() > d.len() && h.ends_with(d) && h[..h.len() - d.len()].ends_with('.'))),
        None => false,
    }
}

fn open_external(url: &str) {
    let _ = std::process::Command::new("xdg-open").arg(url).spawn();
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .setup(|app| {
            let s = site(app.handle());
            let home: Url = s.home.parse().expect("адрес приложения");

            let win = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(home.clone()))
                .title(s.title)
                .inner_size(1180.0, 800.0)
                .min_inner_size(400.0, 520.0)
                .on_navigation(|url| match url.scheme() {
                    "http" | "https" | "about" | "data" | "blob" => true,
                    // mailto:, tel:, magnet: и прочее — программам системы
                    _ => {
                        open_external(url.as_str());
                        false
                    }
                })
                .on_new_window(move |url, _features| {
                    if url.scheme() == "about" || host_in(&url, s.hosts) || host_in(&url, s.popup_hosts) {
                        // окно, связанное с исходным: window.opener и postMessage работают
                        NewWindowResponse::Allow
                    } else {
                        if matches!(url.scheme(), "http" | "https" | "mailto" | "tel") {
                            open_external(url.as_str());
                        }
                        NewWindowResponse::Deny
                    }
                })
                .build()?;

            #[cfg(target_os = "linux")]
            {
                let hosts = s.hosts;
                win.with_webview(move |pw| linux::setup(pw.inner(), hosts))?;
            }
            #[cfg(not(target_os = "linux"))]
            let _ = &win;

            // значок в трее: Открыть / На главную / Выход
            let open_i = MenuItem::with_id(app, "open", "Открыть", true, None::<&str>)?;
            let home_i = MenuItem::with_id(app, "home", "На главную", true, None::<&str>)?;
            let quit_i = MenuItem::with_id(app, "quit", "Выход", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open_i, &home_i, &quit_i])?;
            let home_for_menu = home.clone();
            let mut tray = TrayIconBuilder::with_id("main")
                .menu(&menu)
                .on_menu_event(move |app, ev| match ev.id().0.as_str() {
                    "open" => show_main(app),
                    "home" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.navigate(home_for_menu.clone());
                        }
                        show_main(app);
                    }
                    "quit" => app.exit(0),
                    _ => {}
                });
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            if tray.build(app).is_ok() {
                app.manage(TrayReady);
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" && window.app_handle().try_state::<TrayReady>().is_some() {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("не удалось запустить приложение");
}

#[cfg(target_os = "linux")]
mod linux {
    use glib::prelude::*;
    use webkit2gtk::{PermissionRequestExt, WebViewExt};

    /// Включает в WebKitGTK звонки (WebRTC) и доступ к камере и микрофону,
    /// а запросы разрешений одобряет только для сайта самого приложения.
    pub fn setup(view: webkit2gtk::WebView, hosts: &'static [&'static str]) {
        if let Some(settings) = WebViewExt::settings(&view) {
            // свойства проверяются по имени: в старой WebKitGTK какого-то может не быть
            for p in ["enable-webrtc", "enable-media-stream", "enable-mediasource", "enable-media-capabilities"] {
                if settings.find_property(p).is_some() {
                    settings.set_property(p, true);
                }
            }
        }
        view.connect_permission_request(move |v, req| {
            let kind = req.type_().name();
            let media = matches!(
                kind,
                "WebKitUserMediaPermissionRequest"
                    | "WebKitNotificationPermissionRequest"
                    | "WebKitClipboardPermissionRequest"
            );
            if !media {
                return false; // остальное решает WebKitGTK как обычно
            }
            let own = v
                .uri()
                .and_then(|u| tauri::Url::parse(u.as_str()).ok())
                .map(|u| crate::host_in(&u, hosts))
                .unwrap_or(false);
            if own {
                req.allow();
            } else {
                req.deny();
            }
            true
        });
    }
}
