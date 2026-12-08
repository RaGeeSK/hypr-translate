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


def _cjk_character(c):
    return ('\u3040' <= c <= '\u30ff' or '\u4e00' <= c <= '\u9fff'
            or '\uac00' <= c <= '\ud7af')


def ocr(image, language='auto', with_language=False):
    from PIL import Image, ImageOps
    import numpy as np
    import tesserocr
    image = ImageOps.grayscale(Image.open(io.BytesIO(image)).convert('RGB'))
    if mean_brightness(image) < 127:
        image = ImageOps.invert(image)
    image = ImageOps.autocontrast(image)
    # Remove empty selection margins before choosing a segmentation mode.
    ink = ImageOps.invert(image).point(lambda value: 255 if value > 60 else 0)
    bounds = ink.getbbox()
    if not bounds:
        return ('', 'unknown') if with_language else ''
    image = image.crop(bounds)
    rows = (np.asarray(image) < 195).sum(axis=1) > 0
    bands = []
    for y in np.flatnonzero(rows):
        if bands and y - bands[-1][1] <= 4:
            bands[-1][1] = int(y)
        else:
            bands.append([int(y), int(y)])
    # Detached top strokes in kanji are not separate text lines.
    gap_limit = max(4, int(max(end - start + 1 for start, end in bands) * 0.3))
    merged = []
    for start, end in bands:
        if merged and start - merged[-1][1] <= gap_limit:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    bands = merged
    line_height = float(np.median([end - start + 1 for start, end in bands]))
    # Very small fonts lose stroke detail when enlarged too aggressively.
    target_height = 40 if line_height < 20 else 48
    factor = min(4.0, max(0.5, target_height / max(1, line_height)))
    line_factor = min(4.0, max(0.5, (40 if image.height < 20 else 48) / image.height))
    line_image = ImageOps.expand(image.resize(
        (max(1, round(image.width * line_factor)), max(1, round(image.height * line_factor))),
        Image.Resampling.LANCZOS), border=20, fill=255)
    image = image.resize((max(1, round(image.width * factor)),
                          max(1, round(image.height * factor))), Image.Resampling.LANCZOS)
    image = ImageOps.expand(image, border=20, fill=255)
    mode = tesserocr.PSM.SINGLE_LINE if len(bands) == 1 else tesserocr.PSM.SINGLE_BLOCK

    def recognize(models):
        with tesserocr.PyTessBaseAPI(path=str(DATA / 'tessdata'), lang='+'.join(models), psm=mode) as api:
            layouts = [(mode, image)]
            if mode != tesserocr.PSM.SINGLE_LINE:
                layouts.append((tesserocr.PSM.SINGLE_LINE, line_image))
            if len(models) == 1 and models[0] in ('jpn', 'chi_sim', 'kor'):
                # Raw line mode bypasses Tesseract's page-level rejection of short CJK words.
                layouts.append((tesserocr.PSM.RAW_LINE, line_image))
            results = []
            for page_mode, prepared in layouts:
                api.SetPageSegMode(page_mode)
                api.SetImage(prepared)
                value = api.GetUTF8Text().strip()
                if value:
                    results.append((value, api.MeanTextConf()))
            if not results:
                api.SetPageSegMode(tesserocr.PSM.SPARSE_TEXT)
                api.SetImage(image)
                results.append((api.GetUTF8Text().strip(), api.MeanTextConf()))
            return max(results, key=lambda item: item[1])

    if language != 'auto':
        # A separate CJK dictionary avoids English winning on isolated glyphs.
        models = [LANGUAGES[language][1]]
        if language not in ('ja', 'zh', 'ko') and language != 'en':
            models.append('eng')
        text, _ = recognize(models)
        hint = language
    else:
        models = list(dict.fromkeys(entry[1] for entry in LANGUAGES.values()))
        text, confidence = recognize(models)
        hint = detect(text)
        cjk = []
        if bounds[3] - bounds[1] <= 160 or any(_cjk_character(c) for c in text) or confidence < 65:
            for code in ('ja', 'zh', 'ko'):
                candidate, score = recognize([LANGUAGES[code][1]])
                letters = [c for c in candidate if c.isalpha()]
                count = sum(_cjk_character(c) for c in letters)
                if not letters or count / len(letters) < 0.6:
                    continue
                if code == 'ko' and not any('\uac00' <= c <= '\ud7af' for c in letters):
                    continue
                if code == 'zh' and any('\u3040' <= c <= '\u30ff' for c in letters):
                    continue
                # Single-glyph confidence is often low despite a correct glyph.
                bonus = 15 if len(letters) <= 3 else 0
                cjk.append((candidate, code, score + bonus))
        if cjk:
            best_text, best_language, best_score = max(cjk, key=lambda result: result[2])
            if best_score >= confidence - (15 if any(_cjk_character(c) for c in text) else 0):
                text, hint = best_text, best_language
        if hint in LANGUAGES and hint not in ('ja', 'zh', 'ko'):
            codes = [hint]
            if hint in ('es', 'pt'):
                codes.append('pt' if hint == 'es' else 'es')
            refined = [(code, *recognize(list(dict.fromkeys([LANGUAGES[code][1], 'eng']))))
                       for code in codes]
            _, best, _ = max(refined, key=lambda result: result[2])
            if best:
                text, hint = best, detect(best)
    return (text, hint) if with_language else text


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
    model, metadata = max(candidates, key=lambda item: item[1].get('priority', 0))
    if metadata.get('tokenizer') == 'marian':
        source_tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(model / 'source.spm'))
        target_tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(model / 'target.spm'))
        encode = lambda sentence: source_tokenizer.encode(sentence, out_type=str) + ['</s>']
        decode = lambda tokens: target_tokenizer.decode(tokens).replace('▁', ' ')
    elif (model / 'sentencepiece.model').is_file():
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
        if args.text:
            text = sys.stdin.read().strip()
            recognized_language = detect(text) if args.language == 'auto' else args.language
        else:
            text, recognized_language = ocr(sys.stdin.buffer.read(), args.language, with_language=True)
        if not text:
            emit(error='Текст не найден. Выдели область с более крупными буквами.')
            return
        language = recognized_language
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
