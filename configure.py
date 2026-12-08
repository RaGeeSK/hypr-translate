#!/usr/bin/env python3
"""Select and persist the translation target. No models are loaded here."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from languages import LANGUAGES, configured_target, config_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=list(LANGUAGES))
    parser.add_argument('--yes', action='store_true', help='Keep the saved target or use Russian without prompting')
    parser.add_argument('--save', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    target = args.target or configured_target()
    if args.save:
        path = config_path()
        settings = json.loads(path.read_text()) if path.is_file() else {}
        settings['target_language'] = target
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8', delete=False) as out:
            temporary = Path(out.name)
            json.dump(settings, out, ensure_ascii=False, indent=2)
            out.write('\n')
        temporary.replace(path)
        return
    if not args.target and not args.yes:
        if not sys.stdin.isatty():
            parser.error('No terminal input. Specify --target CODE or --yes.')
        codes = list(LANGUAGES)
        print('Translation target / Язык перевода:', file=sys.stderr)
        for number, code in enumerate(codes, 1):
            print(f'  {number:2}. {code.upper()} — {LANGUAGES[code][2].title()} / {LANGUAGES[code][0]}', file=sys.stderr)
        while True:
            print(f'Number or language code [{target}]: ', end='', file=sys.stderr, flush=True)
            answer = sys.stdin.readline()
            if not answer:
                raise SystemExit('Installation cancelled: input closed.')
            answer = answer.strip().lower()
            if not answer:
                break
            if answer.isdigit() and 1 <= int(answer) <= len(codes):
                target = codes[int(answer) - 1]
                break
            if answer in LANGUAGES:
                target = answer
                break
            print('Choose a listed language code or number.', file=sys.stderr)
    print(target)


if __name__ == '__main__':
    main()
