"""Download/verify local OCR and translation assets. Network is used ONLY here."""
import argparse
from languages import LANGUAGES, configured_target
from pathlib import Path
import hashlib
import json
import os
import shutil
import tempfile
import urllib.request
import zipfile

DATA = Path(os.environ.get('SCREEN_TRANSLATOR_DATA', Path.home() / '.local/share/screen-translator'))
CACHE = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'screen-translator-models'
ASSETS = json.loads((Path(__file__).parent / 'assets.json').read_text())['assets']


def download(url, target, digest):
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'screen-translator/1.0'})
            with urllib.request.urlopen(request, timeout=120) as response:
                shutil.copyfileobj(response, out)
            out.close()
            if hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
                raise RuntimeError('Checksum mismatch: ' + target.name)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def required_pairs(target):
    pairs = {(code, 'en') for code in LANGUAGES if code not in ('en', target)}
    if target != 'en':
        pairs.add(('en', target))
    return pairs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--target', choices=list(LANGUAGES), default=configured_target())
    args = parser.parse_args()
    pairs = required_pairs(args.target)
    available = {(asset.get('from'), asset.get('to')) for asset in ASSETS if asset['kind'] == 'translation'}
    if not pairs <= available:
        raise RuntimeError(f'Missing assets for language pairs: {pairs - available}')
    DATA.mkdir(parents=True, exist_ok=True)
    for asset in ASSETS:
        if asset['kind'] == 'ocr':
            print('OCR:', asset['language'], flush=True)
            download(asset['url'], DATA / 'tessdata' / asset['file'], asset['sha256'])
            continue
        if (asset['from'], asset['to']) not in pairs:
            continue
        model = DATA / 'packages' / asset['directory']
        if (model / 'model/model.bin').is_file():
            continue
        archive = CACHE / asset['file']
        print(f"Model: {asset['from']} → {asset['to']}", flush=True)
        download(asset['url'], archive, asset['sha256'])
        with tempfile.TemporaryDirectory(dir=DATA) as temporary:
            root = Path(temporary).resolve()
            with zipfile.ZipFile(archive) as package:
                for entry in package.infolist():
                    if not (root / entry.filename).resolve().is_relative_to(root):
                        raise RuntimeError('Unsafe archive path')
                package.extractall(root)
            if asset.get('format') == 'marian':
                import ctranslate2
                converted = root / 'converted'
                weights = next(root.glob('*.npz'))
                vocab = next(root.glob('*vocab.yml'))
                converter = ctranslate2.converters.MarianConverter(str(weights), [str(vocab), str(vocab)])
                converter.convert(str(converted / 'model'), quantization='int8')
                for name in ['source.spm', 'target.spm', 'README.md', 'LICENSE']:
                    shutil.copy2(root / name, converted / name)
                (converted / 'metadata.json').write_text(json.dumps({
                    'from_code': asset['from'], 'to_code': asset['to'],
                    'tokenizer': 'marian', 'priority': asset.get('priority', 0),
                    'source': asset['url'], 'sha256': asset['sha256'],
                }, indent=2) + '\n')
                extracted = converted
            else:
                candidates = list(root.glob('*/metadata.json'))
                if len(candidates) != 1:
                    raise RuntimeError('Missing model metadata')
                extracted = candidates[0].parent
                metadata = json.loads(candidates[0].read_text())
                if (metadata['from_code'], metadata['to_code']) != (asset['from'], asset['to']):
                    raise RuntimeError('Incorrect model language pair')
            model.parent.mkdir(exist_ok=True)
            if model.exists():
                shutil.rmtree(model)
            shutil.move(extracted, model)
    print(f'Offline resources ready: 12 source languages → {args.target.upper()}.', flush=True)


if __name__ == '__main__':
    main()
