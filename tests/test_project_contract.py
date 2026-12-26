import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fluent_ai.openai_provider import OpenAIProvider, _safe_error


class ProjectContractTests(unittest.TestCase):
    def test_required_demo_files_exist(self):
        root = Path(__file__).resolve().parents[1]
        for relative in [
            ".env.example",
            "desktop/electron/main.js",
            "desktop/electron/preload.js",
            "desktop/electron/renderer.html",
            "fluent_ai/desktop_bridge.py",
            "scripts/smoke_demo.py",
            ".github/workflows/smoke.yml",
        ]:
            self.assertTrue((root / relative).exists(), relative)

    def test_openai_status_is_non_secret_and_model_aware(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-secret", "OPENAI_MODEL": "demo-model"}, clear=False):
            provider = OpenAIProvider()
            with patch.object(provider, "_load_client", return_value=object()):
                status = provider.status()

        self.assertIn("OpenAI enabled: model demo-model", status)
        self.assertNotIn("sk-test-secret", status)

    def test_openai_status_does_not_import_the_sdk(self):
        code = (
            "import os, sys; os.environ['OPENAI_API_KEY'] = 'sk-test';"
            "from fluent_ai.openai_provider import OpenAIProvider;"
            "status = OpenAIProvider().status();"
            "print(status); print('openai' in sys.modules)"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=Path(__file__).resolve().parents[1])
        status, imported = result.stdout.strip().splitlines()
        self.assertIn("OpenAI enabled:", status)
        self.assertEqual(imported, "False")

    def test_openai_status_reports_missing_or_broken_sdk(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=False):
            provider = OpenAIProvider()
            with patch("fluent_ai.openai_provider.importlib.util.find_spec", return_value=None):
                self.assertEqual(provider.status(), "OpenAI disabled: OpenAI SDK import failed: ModuleNotFoundError")

            provider = OpenAIProvider()
            with patch.dict(sys.modules, {"openai": None}):
                self.assertFalse(provider.available)
            self.assertEqual(provider.status(), "OpenAI disabled: OpenAI SDK import failed: ModuleNotFoundError")

    def test_safe_error_truncates_verbose_messages(self):
        message = _safe_error(RuntimeError("x" * 200))
        self.assertLessEqual(len(message), 140)
        self.assertIn("RuntimeError", message)


if __name__ == "__main__":
    unittest.main()
