import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from string import Formatter
import tempfile
import unittest
from unittest.mock import patch

import control
from i18n import MESSAGES, translate
from reactions import REACTIONS
import settings


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'config/settings.json'
        self.patch = patch.object(settings, 'SETTINGS_PATH', self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_missing_and_invalid_preferences_use_english_default(self):
        self.assertEqual(settings.load_settings()['language'], 'en')
        self.path.parent.mkdir()
        for value in ('not json', '[]', '{"language": "fr"}', '{"language": []}'):
            self.path.write_text(value)
            self.assertEqual(settings.load_settings()['language'], 'en')

    def test_camera_settings_preserve_language_and_other_preferences(self):
        settings.update_settings(automatic=False, depth=True, language='en')
        settings.update_settings(depth=False)
        values = json.loads(self.path.read_text())
        self.assertEqual(values, {**settings.DEFAULTS, 'automatic': False, 'depth': False, 'language': 'en'})
        settings.update_settings(language='nl')
        self.assertFalse(settings.load_settings()['automatic'])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_invalid_changes_never_overwrite_preferences(self):
        settings.update_settings(language='en')
        for change in ({'language': 'fr'}, {'language': []}, {'depth': 'false'}, {'unknown': True},
                       {'output_resolution': True}, {'output_resolution': 1080}):
            with self.assertRaises(ValueError):
                settings.update_settings(**change)
        self.assertEqual(settings.load_settings()['language'], 'en')

    def test_simultaneous_camera_and_language_changes_are_merged(self):
        changes = [{'automatic': False}, {'depth': False}, {'language': 'en'}] * 10
        with ThreadPoolExecutor(max_workers=3) as executor:
            list(executor.map(lambda change: settings.update_settings(**change), changes))
        self.assertEqual(settings.load_settings(), {**settings.DEFAULTS, 'automatic': False, 'depth': False, 'language': 'en'})

    def test_preview_changes_preserve_saved_language_and_camera_controls(self):
        settings.update_settings(language='nl', automatic=False)
        settings.update_settings(preview_resolution=720, preview_fps=24)
        settings.update_settings(depth=False)
        values = settings.load_settings()
        self.assertEqual((values['preview_resolution'], values['preview_fps']), (720, 24))
        self.assertEqual(values['language'], 'nl')
        self.assertFalse(values['automatic'])
        self.assertFalse(values['depth'])

    def test_invalid_preview_values_fall_back_and_cannot_be_saved(self):
        self.path.parent.mkdir()
        self.path.write_text('{"preview_resolution": true, "preview_fps": 120}')
        self.assertEqual(settings.load_settings()['preview_resolution'], 360)
        self.assertEqual(settings.load_settings()['preview_fps'], 30)
        for change in ({'preview_resolution': 1080}, {'preview_fps': 60}, {'preview_fps': True}):
            with self.assertRaises(ValueError):
                settings.update_settings(**change)

    def test_closing_preferences_validate_and_preserve_camera_settings(self):
        settings.update_settings(language='nl', output_resolution=540, close_action='tray', tray_enabled=True)
        settings.update_settings(depth=False)
        self.assertEqual(settings.load_settings()['close_action'], 'tray')
        self.assertEqual(settings.load_settings()['output_resolution'], 540)
        for change in ({'close_action': []}, {'close_action': 'unknown'}, {'tray_enabled': 'false'}):
            with self.assertRaises(ValueError):
                settings.update_settings(**change)
        self.path.write_text('{"close_action": [], "tray_enabled": "yes"}')
        self.assertEqual(settings.load_settings()['close_action'], 'stop')
        self.assertTrue(settings.load_settings()['tray_enabled'])

    def test_startup_default_is_tray_and_only_boolean_preferences_are_accepted(self):
        self.assertTrue(settings.load_settings()['start_in_tray'])
        settings.update_settings(language='nl', start_in_tray=False)
        settings.update_settings(depth=False)
        self.assertFalse(settings.load_settings()['start_in_tray'])
        self.assertEqual(settings.load_settings()['language'], 'nl')
        for invalid in ('false', 1, None):
            with self.assertRaises(ValueError):
                settings.update_settings(start_in_tray=invalid)
        self.path.write_text('{"start_in_tray": "false"}')
        self.assertTrue(settings.load_settings()['start_in_tray'])

    def test_control_errors_use_current_language_without_restarting_camera(self):
        runtime = Path(self.folder.name) / 'runtime'
        with patch.object(control, 'RUNTIME', runtime), patch.object(control, 'SOCKET', runtime / 'control.sock'):
            server = control.Control()
            server.start()
            try:
                settings.update_settings(language='en')
                with self.assertRaisesRegex(RuntimeError, 'Unknown reaction'):
                    control.request('react', reaction='invalid')
                settings.update_settings(language='nl')
                with self.assertRaisesRegex(RuntimeError, 'Onbekende reactie'):
                    control.request('react', reaction='invalid')
                self.assertTrue(server.commands.empty())
            finally:
                server.close()


class TranslationTests(unittest.TestCase):
    def test_complete_languages_and_matching_placeholders(self):
        self.assertEqual(set(MESSAGES['nl']), set(MESSAGES['en']))
        formatter = Formatter()
        for key in MESSAGES['nl']:
            fields = lambda message: {field for _, field, _, _ in formatter.parse(message) if field}
            self.assertEqual(fields(MESSAGES['nl'][key]), fields(MESSAGES['en'][key]), key)
        for reaction in REACTIONS:
            for language in ('nl', 'en'):
                self.assertIn('reaction.' + reaction, MESSAGES[language])
                self.assertIn('gesture.' + reaction, MESSAGES[language])

    def test_chinese_messages_and_interpolation(self):
        self.assertEqual(settings.LANGUAGES['zh'], '简体中文')
        self.assertEqual(MESSAGES['zh'].keys(), MESSAGES['en'].keys())
        for key, english in MESSAGES['en'].items():
            fields = [name for _, name, _, _ in Formatter().parse(english) if name]
            translated = [name for _, name, _, _ in Formatter().parse(MESSAGES['zh'][key]) if name]
            self.assertCountEqual(fields, translated, key)
        self.assertIn('爱心', translate('zh', 'hold', reaction=translate('zh', 'reaction.heart')))

    def test_unknown_language_falls_back_to_english(self):
        self.assertEqual(translate('fr', 'camera_start'), 'Turn camera on')
        self.assertEqual(translate('en', 'external error {raw}'), 'external error {raw}')


if __name__ == '__main__':
    unittest.main()
