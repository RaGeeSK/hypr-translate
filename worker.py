"""Local OCR and translation. One JSON event per stdout line; no text logging."""
import argparse
import io
import json
import os
from pathlib import Path
import sys

from languages import LANGUAGES, configured_target

DATA = Path(os.environ.get('SCREEN_TRANSLATOR_DATA', Path.home() / '.local/share/screen-translator'))
os.environ['OMP_NUM_THREADS'] = '4'


def emit(**event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def detect(text):
    from lingua import Language, LanguageDetectorBuilder
    if not any(c.isalpha() for c in text):
        return 'unknown'
    # Distinct scripts are reliable even for short UI labels.
    if any('\u3040' <= c <= '\u30ff' for c in text):
        return 'ja'
    if any('\uac00' <= c <= '\ud7af' for c in text):
        return 'ko'
    if any('\u4e00' <= c <= '\u9fff' for c in text):
        return 'zh'
    mapping = {getattr(Language, entry[2]): code for code, entry in LANGUAGES.items()}
    detector = LanguageDetectorBuilder.from_languages(*mapping).build()
    return mapping.get(detector.detect_language_of(text), 'unknown')


def ocr(image, language='auto'):
    from PIL import Image, ImageOps
    import tesserocr
    image = Image.open(io.BytesIO(image)).convert('RGB')
    if image.width < 1600 and image.height < 1200:
        image = image.resize((image.width * 2, image.height * 2), Image.Resampling.LANCZOS)
    image = ImageOps.grayscale(image)
    # Dark rice themes need black letters on white for reliable OCR.
    if mean_brightness(image) < 127:
        image = ImageOps.invert(image)
    selected = list(LANGUAGES) if language == 'auto' else [language]
    models = list(dict.fromkeys([LANGUAGES[code][1] for code in selected] + ['eng']))

    def recognize(models):
        with tesserocr.PyTessBaseAPI(path=str(DATA / 'tessdata'), lang='+'.join(models)) as api:
            api.SetImage(image)
            text = api.GetUTF8Text().strip()
            if not text:
                api.SetPageSegMode(tesserocr.PSM.SPARSE_TEXT)
                api.SetImage(image)
                text = api.GetUTF8Text().strip()
            confidence = api.MeanTextConf()
        return text, confidence

    text, _ = recognize(models)
    if language == 'auto' and text:
        guessed = detect(text)
        if guessed in LANGUAGES:
            # Refine OCR with the detected alphabet instead of all dictionaries.
            # Spanish dictionaries can replace Portuguese diacritics before
            # detection. Compare both OCR dictionaries for this close pair.
            candidates = [guessed]
            if guessed in ('es', 'pt'):
                candidates.append('pt' if guessed == 'es' else 'es')
            refined = [recognize(list(dict.fromkeys([LANGUAGES[code][1], 'eng'])))
                       for code in candidates]
            best, _ = max(refined, key=lambda result: result[1])
            if best:
                text = best

    return text


def mean_brightness(image):
    from PIL import ImageStat
    return ImageStat.Stat(image).mean[0]


def translate_step(text, source, target):
    import re
    import ctranslate2
    import sentencepiece
    candidates = []
    for path in sorted((DATA / 'packages').glob('*/metadata.json')):
        metadata = json.loads(path.read_text())
        if (metadata.get('from_code'), metadata.get('to_code')) == (source, target):
            candidates.append((path.parent, metadata))
    if not candidates:
        raise RuntimeError(f'Не установлена модель {source.upper()} → {target.upper()}. Запусти setup.sh.')
    model, metadata = candidates[-1]
    if (model / 'sentencepiece.model').is_file():
        tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(model / 'sentencepiece.model'))
        encode = lambda sentence: tokenizer.encode(sentence, out_type=str)
        decode = lambda tokens: tokenizer.decode(tokens).replace('▁', ' ')
    else:
        from sacremoses import MosesTokenizer, MosesDetokenizer, MosesPunctNormalizer
        from subword_nmt.apply_bpe import BPE
        with (model / 'bpe.model').open(encoding='utf-8') as codes:
            bpe = BPE(codes)
        moses = MosesTokenizer(lang=source)
        normalizer = MosesPunctNormalizer(lang=source)
        detokenizer = MosesDetokenizer(lang=target)
        encode = lambda sentence: bpe.segment_tokens(moses.tokenize(normalizer.normalize(sentence)))
        decode = lambda tokens: detokenizer.detokenize(' '.join(tokens).replace('@@ ', '').split())
    translator = ctranslate2.Translator(str(model / 'model'), device='cpu', compute_type='int8', inter_threads=1, intra_threads=4)
    translated = []
    for paragraph in re.split(r'\n\s*\n', text):
        paragraph = re.sub(r'\s+', ' ', paragraph).strip()
        if not paragraph:
            continue
        sentences = re.split(r'(?<=[.!?])\s+|(?<=[。！？])', paragraph)
        tokens = []
        for sentence in sentences:
            if not sentence:
                continue
            encoded = encode(sentence)
            tokens.extend(encoded[i:i + 192] for i in range(0, len(encoded), 192))
        prefix = metadata.get('target_prefix', '')
        results = translator.translate_batch(tokens, target_prefix=[[prefix]] * len(tokens) if prefix else None,
            beam_size=4, max_batch_size=32, batch_type='tokens', replace_unknowns=True,
            length_penalty=0.2, max_decoding_length=512)
        pieces = []
        for result in results:
            output = result.hypotheses[0]
            if prefix and output and output[0] == prefix:
                output = output[1:]
            pieces.append(decode(output).strip())
        translated.append(' '.join(pieces))
    return '\n\n'.join(translated)


def translate(text, language='en', target='ru'):
    if language == target:
        return text
    if language != 'en':
        text = translate_step(text, language, 'en')
    return text if target == 'en' else translate_step(text, 'en', target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--text', action='store_true')
    parser.add_argument('--language', choices=['auto', *LANGUAGES], default='auto')
    parser.add_argument('--target', choices=list(LANGUAGES), help='Override the saved target for this invocation')
    args = parser.parse_args()
    try:
        target = args.target or configured_target()
        text = sys.stdin.read().strip() if args.text else ocr(sys.stdin.buffer.read(), args.language)
        if not text:
            emit(error='Текст не найден. Выдели область с более крупными буквами.')
            return
        language = detect(text) if args.language == 'auto' else args.language
        emit(source=text, language=language, target=target)
        if language == 'unknown':
            emit(error='Не удалось определить язык. Выбери язык вручную.')
        else:
            emit(translation=text if language == target else translate(text, language, target), target=target)
    except Exception as error:
        # Exception strings can contain source text. Never include them in logs/UI.
        if isinstance(error, RuntimeError) and str(error).startswith('Не установлена'):
            emit(error=str(error))
        else:
            emit(error='Ошибка локального OCR или модели. Проверь установку через setup.sh.')
        sys.exit(1)


if __name__ == '__main__':
    main()
