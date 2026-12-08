import unittest
from unittest.mock import patch
import worker

class LanguageTests(unittest.TestCase):
    def setUp(self):
        target = patch.object(worker, 'configured_target', return_value='ru')
        target.start()
        self.addCleanup(target.stop)

    def test_languages(self):
        self.assertEqual(worker.detect('Hello, this is an English sentence.'), 'en')
        self.assertEqual(worker.detect('Привет, это предложение на русском языке.'), 'ru')
        self.assertEqual(worker.detect('123 -- ?'), 'unknown')

    def test_added_languages(self):
        samples = {
            'de': 'Dies ist ein deutscher Text über Computer und Programme.',
            'fr': 'Ceci est une phrase française pour vérifier la traduction.',
            'es': 'Esta es una frase en español para comprobar la traducción.',
            'it': 'Questa è una frase italiana per verificare la traduzione.',
            'pt': 'Esta é uma frase em português para verificar a tradução.',
            'pl': 'To jest polskie zdanie, które sprawdza poprawność tłumaczenia.',
            'uk': 'Це українське речення для перевірки перекладу тексту.',
            'zh': '这是一个用于测试翻译功能的中文句子。',
            'ja': 'これは翻訳機能を確認するための日本語の文章です。',
            'ko': '이것은 번역 기능을 확인하기 위한 한국어 문장입니다.',
        }
        for language, text in samples.items():
            with self.subTest(language=language):
                self.assertEqual(worker.detect(text), language)

    def test_foreign_translation_uses_english_pivot(self):
        with patch.object(worker, 'translate_step', side_effect=['Hello world.', 'Привет, мир.']) as step:
            self.assertEqual(worker.translate('Bonjour le monde.', 'fr'), 'Привет, мир.')
            self.assertEqual(step.call_args_list[0].args, ('Bonjour le monde.', 'fr', 'en'))
            self.assertEqual(step.call_args_list[1].args, ('Hello world.', 'en', 'ru'))

    def test_english_target_uses_only_source_model(self):
        with patch.object(worker, 'translate_step', return_value='Hello world.') as step:
            self.assertEqual(worker.translate('Привет, мир.', 'ru', 'en'), 'Hello world.')
            step.assert_called_once_with('Привет, мир.', 'ru', 'en')

    def test_non_english_target_uses_pivot(self):
        with patch.object(worker, 'translate_step', side_effect=['Hello world.', 'Bonjour le monde.']) as step:
            self.assertEqual(worker.translate('Привет, мир.', 'ru', 'fr'), 'Bonjour le monde.')
            self.assertEqual([call.args for call in step.call_args_list], [
                ('Привет, мир.', 'ru', 'en'), ('Hello world.', 'en', 'fr')])

    def test_target_language_is_not_translated(self):
        with patch.object(worker, 'translate_step') as step:
            self.assertEqual(worker.translate('Bonjour le monde.', 'fr', 'fr'), 'Bonjour le monde.')
            step.assert_not_called()

    def test_manual_language_repeats_ocr(self):
        import io
        with patch('sys.argv', ['worker.py', '--language', 'ja']), patch('sys.stdin', io.TextIOWrapper(io.BytesIO(b'image'))), patch.object(worker, 'ocr', return_value=('こんにちは', 'ja')) as ocr, patch.object(worker, 'translate', return_value='Здравствуйте') as translate, patch.object(worker, 'emit'):
            worker.main()
        ocr.assert_called_once_with(b'image', 'ja', with_language=True)
        translate.assert_called_once_with('こんにちは', 'ja', 'ru')

    def test_russian_does_not_load_translator(self):
        import io
        with patch('sys.argv', ['worker.py', '--text']), patch('sys.stdin', io.StringIO('Привет мир')), patch.object(worker, 'translate') as translate, patch.object(worker, 'emit') as emit:
            worker.main()
        translate.assert_not_called()
        self.assertEqual(emit.call_args.kwargs, {'translation': 'Привет мир', 'target': 'ru'})

    def test_empty_text(self):
        import io
        with patch('sys.argv', ['worker.py', '--text']), patch('sys.stdin', io.StringIO('')), patch.object(worker, 'emit') as emit:
            worker.main()
        self.assertIn('error', emit.call_args.kwargs)

    def test_ocr_portuguese_is_not_rewritten_as_spanish(self):
        import io
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype('/usr/share/fonts/TTF/DejaVuSans.ttf', 28)
        image = Image.new('RGB', (1400, 110), '#0e1116')
        ImageDraw.Draw(image).text((20, 30), 'Esta é uma frase em português para verificar a tradução.', font=font, fill='#b4b4b4')
        out = io.BytesIO()
        image.save(out, format='PNG')
        self.assertEqual(worker.detect(worker.ocr(out.getvalue())), 'pt')

    def test_short_cjk_labels_and_source_hints(self):
        import io
        from pathlib import Path
        from PIL import Image, ImageDraw, ImageFont
        font_path = Path('/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc')
        if not font_path.is_file():
            self.skipTest('Noto CJK font is required for image fixtures')
        font = ImageFont.truetype(str(font_path), 32)
        for code, text in [('ja', '設定'), ('ja', '日本語'), ('ja', '保存'), ('ja', '猫'), ('ja', '音楽'), ('ja', '学校'), ('ja', '終了'), ('zh', '这是一个翻译测试。')]:
            with self.subTest(language=code, text=text):
                image = Image.new('RGB', (max(100, int(font.getlength(text)) + 40), 85), '#0e1116')
                ImageDraw.Draw(image).text((20, 15), text, font=font, fill='#b4b4b4')
                out = io.BytesIO()
                image.save(out, format='PNG')
                recognized, language = worker.ocr(out.getvalue(), with_language=True)
                self.assertEqual(''.join(recognized.split()), text)
                if text in ('保存', '猫', '学校'):
                    # These characters are shared verbatim by Chinese and Japanese.
                    self.assertIn(language, ('ja', 'zh'))
                else:
                    self.assertEqual(language, code)
                manual, selected = worker.ocr(out.getvalue(), code, with_language=True)
                self.assertEqual(''.join(manual.split()), text)
                self.assertEqual(selected, code)

    def test_japanese_model_does_not_translate_japanese_as_english(self):
        self.assertEqual(worker.translate('日本語', 'ja', 'en').strip('.').casefold(), 'japanese')

    def test_ocr_dark_and_light(self):
        import io
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype('/usr/share/fonts/TTF/DejaVuSans.ttf', 28)
        for bg, fg in [('white', 'black'), ('#0e1116', '#b4b4b4')]:
            image = Image.new('RGB', (640, 120), bg)
            ImageDraw.Draw(image).text((20, 30), 'Hello world. This is a test.', font=font, fill=fg)
            out = io.BytesIO(); image.save(out, format='PNG')
            self.assertIn('Hello world', worker.ocr(out.getvalue()))

if __name__ == '__main__':
    unittest.main()
