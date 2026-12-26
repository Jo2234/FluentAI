import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RunTestsScriptTests(unittest.TestCase):
    def test_resolves_short_and_path_forms(self):
        run_tests = load("run_tests")
        for name in ("agent", "test_agent", "test_agent.py", "tests/test_agent.py"):
            self.assertEqual(run_tests.resolve(name), ROOT / "tests" / "test_agent.py")
        self.assertEqual(run_tests.resolve("renderer_sessions"), ROOT / "tests" / "test_renderer_sessions.js")

    def test_unknown_module_lists_known_names(self):
        with self.assertRaises(SystemExit) as raised:
            load("run_tests").resolve("does_not_exist")
        self.assertIn("state_v2", str(raised.exception))


class BridgeSpecCheckTests(unittest.TestCase):
    def test_reports_package_data_missing_from_datas(self):
        check = load("check_bridge_spec")
        pyproject = '[tool.setuptools.package-data]\nfluent_ai = ["curriculum/*.json"]\n'
        dirs = check.package_data_dirs(pyproject)
        self.assertEqual(dirs, ["fluent_ai/curriculum"])
        self.assertEqual(check.missing_data("datas = []\n# datas.append(curriculum)\n", dirs), ["fluent_ai/curriculum"])
        self.assertEqual(check.missing_data('datas.append((str(ROOT / "fluent_ai" / "curriculum"), "x"))\n', dirs), [])

    def test_reports_runtime_dependencies_missing_from_hand_written_list(self):
        check = load("check_bridge_spec")
        spec = 'for package in (\n    "anyio",\n    "httpx",\n):\n    add_collect_all(package)\n'
        self.assertEqual(check.missing_packages(spec, {"openai", "anyio", "httpx", "distro"}), ["distro"])
        self.assertEqual(check.missing_packages("for dist in runtime_distributions(['openai']):\n", {"distro"}), [])

    def test_current_spec_passes(self):
        self.assertEqual(load("check_bridge_spec").main(), 0)

if __name__ == "__main__":
    unittest.main()
