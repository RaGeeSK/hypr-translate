mod geometry;
use anyhow::{Context, Result};
use gtk::{gdk, gio, glib, prelude::*};
use serde_json::Value;
use std::{
    cell::RefCell,
    fs::File,
    io::{BufRead, BufReader, Write},
    os::{fd::AsRawFd, unix::process::CommandExt},
    path::PathBuf,
    process::{Child, Command, Stdio},
    rc::Rc,
    sync::{
        Arc, Mutex,
        atomic::{AtomicU64, Ordering},
    },
};

struct Worker {
    child: Mutex<Option<Child>>,
    generation: AtomicU64,
}
impl Worker {
    fn cancel(&self) {
        self.generation.fetch_add(1, Ordering::SeqCst);
        if let Some(mut child) = self.child.lock().unwrap().take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}
impl Drop for Worker {
    fn drop(&mut self) {
        self.cancel();
    }
}

fn data_dir() -> PathBuf {
    std::env::var_os("SCREEN_TRANSLATOR_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            std::env::var_os("XDG_DATA_HOME")
                .map(PathBuf::from)
                .unwrap_or_else(|| {
                    PathBuf::from(std::env::var_os("HOME").unwrap()).join(".local/share")
                })
                .join("screen-translator")
        })
}

fn run_worker(
    worker: Arc<Worker>,
    data: PathBuf,
    bytes: Vec<u8>,
    text: bool,
    language: &'static str,
    tx: async_channel::Sender<(u64, Value)>,
) {
    worker.cancel();
    let generation = worker.generation.load(Ordering::SeqCst);
    std::thread::spawn(move || {
        let task = || -> Result<()> {
            let mut cmd = Command::new(data.join("venv/bin/python"));
            cmd.arg(data.join("worker.py"))
                .args(["--language", language]);
            if text {
                cmd.arg("--text");
            }
            // Do not leave an OCR/model process behind if the GUI is terminated.
            unsafe {
                cmd.pre_exec(|| {
                    if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM) != 0 {
                        return Err(std::io::Error::last_os_error());
                    }
                    Ok(())
                });
            }
            cmd.env("SCREEN_TRANSLATOR_DATA", &data)
                .env("PYTHONUNBUFFERED", "1")
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::null());
            let mut slot = worker.child.lock().unwrap();
            if worker.generation.load(Ordering::SeqCst) != generation {
                return Ok(());
            }
            let mut child = cmd.spawn().context("worker start")?;
            let mut stdin = child.stdin.take().unwrap();
            let stdout = child.stdout.take().unwrap();
            *slot = Some(child);
            drop(slot);
            // Input is written before reading. The helper consumes all input before output.
            stdin.write_all(&bytes)?;
            drop(stdin);
            let mut received = false;
            for line in BufReader::new(stdout).lines() {
                let event: Value = serde_json::from_str(&line?)?;
                received = true;
                if worker.generation.load(Ordering::SeqCst) != generation {
                    return Ok(());
                }
                let _ = tx.send_blocking((generation, event));
            }
            let mut slot = worker.child.lock().unwrap();
            if worker.generation.load(Ordering::SeqCst) == generation
                && let Some(mut child) = slot.take()
            {
                let status = child.wait()?;
                anyhow::ensure!(received && status.success(), "worker failed");
            }
            Ok(())
        };
        if task().is_err() && worker.generation.load(Ordering::SeqCst) == generation {
            let _ = tx.send_blocking((generation, serde_json::json!({"error":"Не удалось запустить локальный обработчик. Проверь setup.sh."})));
        }
    });
}

fn main() -> Result<()> {
    if let Err(error) = run() {
        let _ = Command::new("notify-send")
            .args([
                "Перевод области",
                "Не удалось запустить перевод. Проверь grim, slurp и локальную установку.",
            ])
            .status();
        return Err(error);
    }
    Ok(())
}

fn run() -> Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().is_some_and(|s| s == "--help") {
        println!(
            "screen-translator — выделить и перевести область\n  --region 'X,Y WxH'  перевести заданную область без slurp"
        );
        return Ok(());
    }
    anyhow::ensure!(
        args.is_empty() || (args.len() == 2 && args[0] == "--region"),
        "Use --help"
    );
    let runtime =
        PathBuf::from(std::env::var_os("XDG_RUNTIME_DIR").context("Wayland runtime unavailable")?);
    let lock = File::options()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(runtime.join("screen-translator.lock"))?;
    if unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
        return Ok(());
    }
    let region = if args.len() == 2 {
        args[1].clone()
    } else {
        let output = Command::new("slurp")
            .args(["-c", "#df6464", "-s", "#df646420"])
            .output()
            .context("slurp unavailable")?;
        if !output.status.success() {
            return Ok(());
        }
        String::from_utf8(output.stdout)?.trim().to_owned()
    };
    geometry::parse(&region).context("Invalid region")?;
    // Keep screenshots in memory; no clipboard or files touched.
    let capture = Command::new("grim")
        .args(["-g", &region, "-t", "png", "-"])
        .output()
        .context("grim unavailable")?;
    anyhow::ensure!(
        capture.status.success(),
        "Не удалось захватить область экрана"
    );
    let image = Rc::new(RefCell::new(Some(capture.stdout)));
    let data = data_dir();
    let app = gtk::Application::new(
        Some("io.github.ragees.ScreenTranslator"),
        gio::ApplicationFlags::NON_UNIQUE,
    );
    app.connect_activate(move |app| {
        build_ui(app, &data, image.borrow_mut().take().unwrap_or_default());
    });
    app.run_with_args(&["screen-translator"]);
    drop(lock);
    Ok(())
}

fn build_ui(app: &gtk::Application, data: &std::path::Path, image: Vec<u8>) {
    let display = gdk::Display::default().unwrap();
    let css = gtk::CssProvider::new();
    let override_css = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(std::env::var_os("HOME").unwrap()).join(".config"))
        .join("screen-translator/style.css");
    if override_css.is_file() {
        css.load_from_path(override_css);
    } else {
        css.load_from_string(include_str!("../style.css"));
    }
    gtk::style_context_add_provider_for_display(
        &display,
        &css,
        gtk::STYLE_PROVIDER_PRIORITY_USER + 1,
    );
    let window = gtk::ApplicationWindow::builder()
        .application(app)
        .title("Перевод области")
        .default_width(640)
        .default_height(400)
        .resizable(true)
        .decorated(false)
        .build();
    let panel = gtk::Box::new(gtk::Orientation::Vertical, 10);
    panel.add_css_class("panel");
    let header = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let title = gtk::Label::new(Some("Перевод области"));
    title.add_css_class("title");
    title.set_hexpand(true);
    title.set_xalign(0.0);
    title.set_ellipsize(gtk::pango::EllipsizeMode::End);
    let close = gtk::Button::with_label("×");
    header.append(&title);
    header.append(&close);
    panel.append(&header);
    let status = gtk::Label::new(Some("Распознавание…"));
    status.set_xalign(0.0);
    status.add_css_class("status");
    status.set_wrap(true);
    panel.append(&status);
    let buffer = gtk::TextBuffer::new(None);
    let view = gtk::TextView::with_buffer(&buffer);
    view.set_editable(false);
    view.set_cursor_visible(false);
    view.set_wrap_mode(gtk::WrapMode::WordChar);
    let scroll = gtk::ScrolledWindow::builder()
        .vexpand(true)
        .hexpand(true)
        .hscrollbar_policy(gtk::PolicyType::Never)
        .child(&view)
        .build();
    panel.append(&scroll);
    let original_buffer = gtk::TextBuffer::new(None);
    let original_view = gtk::TextView::with_buffer(&original_buffer);
    original_view.set_editable(false);
    original_view.set_cursor_visible(false);
    original_view.set_wrap_mode(gtk::WrapMode::WordChar);
    let original_scroll = gtk::ScrolledWindow::builder()
        .height_request(70)
        .hscrollbar_policy(gtk::PolicyType::Never)
        .child(&original_view)
        .build();
    let original = gtk::Expander::builder()
        .label("Оригинал")
        .child(&original_scroll)
        .build();
    original.set_visible(false);
    panel.append(&original);
    let footer = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let language = gtk::DropDown::from_strings(&[
        "Авто",
        "Английский",
        "Русский",
        "Немецкий",
        "Французский",
        "Испанский",
        "Итальянский",
        "Португальский",
        "Польский",
        "Украинский",
        "Китайский",
        "Японский",
        "Корейский",
    ]);
    language.set_tooltip_text(Some("Язык оригинала · язык перевода выбран при установке"));
    let copy = gtk::Button::with_label("Копировать");
    copy.set_hexpand(true);
    copy.set_sensitive(false);
    footer.append(&language);
    footer.append(&copy);
    panel.append(&footer);
    window.set_child(Some(&panel));
    let worker = Arc::new(Worker {
        child: Mutex::new(None),
        generation: AtomicU64::new(0),
    });
    let translation = Rc::new(RefCell::new(String::new()));
    let (tx, rx) = async_channel::unbounded::<(u64, Value)>();
    {
        let close_window = window.clone();
        close.connect_clicked(move |_| close_window.close());
        let worker = worker.clone();
        window.connect_close_request(move |_| {
            worker.cancel();
            glib::Propagation::Proceed
        });
    }
    {
        let translated = translation.clone();
        copy.connect_clicked(move |_| {
            if let Some(d) = gdk::Display::default() {
                d.clipboard().set_text(&translated.borrow());
            }
        });
    }
    {
        let keys = gtk::EventControllerKey::new();
        let key_window = window.clone();
        let translation = translation.clone();
        keys.connect_key_pressed(move |_, key, _, mods| {
            if key == gdk::Key::Escape {
                key_window.close();
                return glib::Propagation::Stop;
            }
            if mods.contains(gdk::ModifierType::CONTROL_MASK)
                && matches!(key, gdk::Key::c | gdk::Key::C)
            {
                if !translation.borrow().is_empty() {
                    gdk::Display::default()
                        .unwrap()
                        .clipboard()
                        .set_text(&translation.borrow());
                }
                return glib::Propagation::Stop;
            }
            glib::Propagation::Proceed
        });
        window.add_controller(keys);
    }
    {
        let worker = worker.clone();
        let tx = tx.clone();
        let data = data.to_path_buf();
        let image = image.clone();
        let translation = translation.clone();
        let copy = copy.clone();
        let buffer = buffer.clone();
        let status = status.clone();
        language.connect_selected_notify(move |dropdown| {
            translation.borrow_mut().clear();
            copy.set_sensitive(false);
            buffer.set_text("");
            status.set_text("Перевод…");
            let lang = match dropdown.selected() {
                1 => "en",
                2 => "ru",
                3 => "de",
                4 => "fr",
                5 => "es",
                6 => "it",
                7 => "pt",
                8 => "pl",
                9 => "uk",
                10 => "zh",
                11 => "ja",
                12 => "ko",
                _ => "auto",
            };
            run_worker(
                worker.clone(),
                data.clone(),
                image.clone(),
                false,
                lang,
                tx.clone(),
            );
        });
    }
    {
        let worker = worker.clone();
        glib::MainContext::default().spawn_local(async move {
            while let Ok((generation, event)) = rx.recv().await {
                if generation != worker.generation.load(Ordering::SeqCst) {
                    continue;
                }
                if let Some(text) = event["source"].as_str() {
                    original_buffer.set_text(text);
                    original.set_visible(true);
                    language.set_sensitive(true);
                    status.set_text(if event["language"] == event["target"] {
                        "Текст на выбранном языке"
                    } else {
                        "Перевод…"
                    });
                }
                if let Some(text) = event["translation"].as_str() {
                    buffer.set_text(text);
                    *translation.borrow_mut() = text.to_owned();
                    copy.set_sensitive(true);
                    status.set_text(&format!(
                        "Локально · перевод → {}",
                        event["target"].as_str().unwrap_or("ru").to_uppercase()
                    ));
                }
                if let Some(error) = event["error"].as_str() {
                    status.set_text(error);
                }
            }
        });
    }
    window.present();
    run_worker(worker, data.to_path_buf(), image, false, "auto", tx);
}
