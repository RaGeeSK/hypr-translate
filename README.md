# Hypr Translate

Offline screen-region translator for Hyprland. Rust + GTK4, OCR, automatic language detection and a configurable target language. No API keys or background service.

## Install

Requires Rust/Cargo, Python 3, `uv`, `grim`, `slurp`, `hyprctl` and GTK 4.22+ development libraries.

```sh
git clone https://github.com/RaGeeSK/hypr-translate.git
cd hypr-translate
bash setup.sh
```

Choose the translation target during setup, or use `bash setup.sh --target en`.
Rerun setup to change it. `--yes` keeps the saved target (Russian by default).
Models download during installation; OCR and translation then work offline.

Supported source and target languages: **English, Russian, German, French, Spanish, Italian, Portuguese, Polish, Ukrainian, Chinese (simplified), Japanese and Korean**.
Codes: `en ru de fr es it pt pl uk zh ja ko`.

## Use

Run `~/.local/bin/screen-translator`, select a region and read the translation.
Bind the command to a Hyprland shortcut, such as **Super+Shift+T**.

- **Esc** — cancel or close.
- **Ctrl+C** — copy the translation.
- **Language menu** — override automatic source detection and repeat OCR.

Settings: `~/.config/screen-translator/config.json`. Theme: `style.css` in the same directory.
Some language pairs translate through English, which can affect accuracy. Screenshots stay in memory and are not uploaded.

Short selections use line-aware OCR; select the source manually for ambiguous Chinese/Japanese characters. Isolated words can still have multiple meanings.

Powered by [Tesseract](https://github.com/tesseract-ocr/tesseract), [Argos Translate models](https://github.com/argosopentech/argospm-index) and [OPUS-MT Japanese–English](https://huggingface.co/Helsinki-NLP/opus-mt-ja-en) via CTranslate2. [GPL-3.0 license](LICENSE).
