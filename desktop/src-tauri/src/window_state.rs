use tauri::{Builder, Wry};

pub(super) fn install(
    builder: Builder<Wry>,
    state: tauri_plugin_window_state::Builder,
) -> Builder<Wry> {
    // Win32 must account for the menu when the plugin restores the client
    // size. An empty menu handle affects frame calculations but draws no row.
    // Reserve one row until menus.ts replaces it with the localized menu.
    #[cfg(windows)]
    let builder = builder.menu(|app| {
        let placeholder = tauri::menu::Submenu::new(app, "", false)?;
        tauri::menu::Menu::with_items(app, &[&placeholder])
    });
    builder.plugin(state.build())
}

#[cfg(all(test, windows))]
#[test]
fn menu_replacement_keeps_restored_size() -> Result<(), Box<dyn std::error::Error>> {
    use tauri::menu::{Menu, Submenu};
    use tauri::{PhysicalSize, WebviewUrl, WebviewWindowBuilder};
    use tauri_plugin_window_state::StateFlags;

    // Use the real window-state plugin and a hidden Win32 window, without the
    // editor, its settings, or the user's WebView2 profile.
    let temp = tempfile::tempdir()?;
    let path = temp.path().join("state.json");
    std::fs::write(
        &path,
        serde_json::to_vec(&serde_json::json!({
            "main": {
                "width": 960, "height": 640, "x": 0, "y": 0, "prev_x": 0, "prev_y": 0,
                "visible": false, "decorated": true, "maximized": false, "fullscreen": false
            }
        }))?,
    )?;
    let state = tauri_plugin_window_state::Builder::default()
        .with_filename(path.to_string_lossy().into_owned())
        .with_state_flags(StateFlags::SIZE);
    let app = install(Builder::default().any_thread(), state).build(tauri::generate_context!())?;
    let window =
        WebviewWindowBuilder::new(&app, "main", WebviewUrl::External("about:blank".parse()?))
            .data_directory(temp.path().join("webview"))
            .visible(false)
            .build()?;

    let restored = PhysicalSize::new(960, 640);
    assert_eq!(window.inner_size()?, restored);
    for label in ["File", "文件"] {
        let file = Submenu::new(&app, label, true)?;
        app.set_menu(Menu::with_items(&app, &[&file])?)?;
        assert_eq!(window.inner_size()?, restored);
    }
    window.destroy()?;
    Ok(())
}
