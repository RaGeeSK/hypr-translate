"""Supported source languages. Shared source/target language configuration."""
LANGUAGES = {
    'en': ('Английский', 'eng', 'ENGLISH'),
    'ru': ('Русский', 'rus', 'RUSSIAN'),
    'de': ('Немецкий', 'deu', 'GERMAN'),
    'fr': ('Французский', 'fra', 'FRENCH'),
    'es': ('Испанский', 'spa', 'SPANISH'),
    'it': ('Итальянский', 'ita', 'ITALIAN'),
    'pt': ('Португальский', 'por', 'PORTUGUESE'),
    'pl': ('Польский', 'pol', 'POLISH'),
    'uk': ('Украинский', 'ukr', 'UKRAINIAN'),
    'zh': ('Китайский', 'chi_sim', 'CHINESE'),
    'ja': ('Японский', 'jpn', 'JAPANESE'),
    'ko': ('Корейский', 'kor', 'KOREAN'),
}


def config_path():
    import os
    from pathlib import Path
    return Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'screen-translator/config.json'


def configured_target():
    import json
    path = config_path()
    target = json.loads(path.read_text()).get('target_language', 'ru') if path.is_file() else 'ru'
    if target not in LANGUAGES:
        raise ValueError('Unsupported target language in screen-translator/config.json')
    return target
