from pathlib import Path
import unittest


RENDERER = Path(__file__).resolve().parents[1] / "desktop" / "electron" / "renderer.html"


class RendererUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = RENDERER.read_text(encoding="utf-8")

    def test_status_and_errors_render_outside_the_hidden_workspace_head(self):
        head_start = self.html.index('<div class="workspace-head">')
        head_end = self.html.index('<div class="control-dock">', head_start)
        main_end = self.html.index("</main>")
        for marker in ['id="workspaceStatus"', 'id="appError"']:
            position = self.html.index(marker)
            self.assertFalse(head_start < position < head_end, marker)
            self.assertGreater(position, main_end, marker)

    def test_reliability_matrix_renderer_hooks_exist(self):
        for marker in [
            "AbortController",
            "timeoutMs = 20000",
            "retries: options.idempotent ? 1 : 0",
            "function scheduleRealtimeRefresh",
            "state.realtimeSecretExpiresAt - Date.now() - 60000",
            "Voice session is refreshing.",
            "Voice session could not refresh. Continuing in text mode with your transcript intact.",
            "Resume interrupted lesson",
            "Summarize your interrupted call",
            "discardLessonCheckpoint",
            "discardCallCheckpoint",
            "Your reply didn't go through — try again.",
            "Your answers didn't go through — try again.",
            "Camera is blocked. Continuing voice-only.",
            "queueLessonCheckpoint",
            "queueCallCheckpoint",
        ]:
            self.assertIn(marker, self.html)

    def test_web_fallback_maps_methods_to_bridge_commands(self):
        self.assertIn("phraseAudio: (payload) => bridge(\"phrase_audio\", payload)", self.html)
        self.assertIn("endConversation: (payload) => bridge(\"conversation_end\", payload)", self.html)
        self.assertIn("onboardingStatus: (payload) => bridge(\"onboarding_status\", payload)", self.html)
        self.assertIn("submitOnboarding: (payload) => bridge(\"onboarding_submit\", payload)", self.html)
        self.assertIn("startPlacement: (payload) => bridge(\"placement_start\", payload)", self.html)
        self.assertIn("submitPlacement: (payload) => bridge(\"placement_submit\", payload)", self.html)

    def test_home_renderer_functions_and_no_initial_lesson_autostart(self):
        for function_name in [
            "loadHomeSummary",
            "renderHome",
            "runTodayAction",
            "showHome",
            "openMemoryInspector",
            "renderMemoryInspector",
            "exportMemory",
            "resetLanguageMemory",
            "deleteAllMemory",
        ]:
            self.assertIn(f"function {function_name}", self.html)
        self.assertIn('mode: "home"', self.html)
        self.assertIn('setMode("home");\n    initKeyGate().then((blocked) => {', self.html)
        self.assertIn("if (!blocked) initOnboarding();", self.html)
        self.assertIn("function initKeyGate", self.html)
        self.assertIn("Validate & Save", self.html)
        self.assertIn('await loadHomeSummary();\n      setMode("home");', self.html)
        self.assertNotIn("refreshStatus(true).then(ensureLessonStarted)", self.html)
        # home_summary already returns profile, recovery, and status logs: one bridge spawn, not two.
        self.assertNotIn("refreshStatus(true)", self.html)
        self.assertIn('const expected = `RESET ${currentLanguage()}`;', self.html)
        self.assertIn('Type DELETE ALL MEMORY to delete all memory.', self.html)

    def test_web_fallback_includes_home_memory_bridge_methods(self):
        self.assertIn("homeSummary: (payload) => bridge(\"home_summary\", payload, { idempotent: true })", self.html)
        self.assertIn("memoryInspect: (payload) => bridge(\"memory_inspect\", payload, { idempotent: true })", self.html)
        self.assertIn("const result = await bridge(\"memory_export\", payload)", self.html)
        self.assertIn("new Blob([JSON.stringify(result.data, null, 2)]", self.html)
        self.assertIn("memoryResetLanguage: (payload) => bridge(\"memory_reset_language\", payload)", self.html)
        self.assertIn("memoryDeleteAll: (payload) => bridge(\"memory_delete_all\", payload)", self.html)

    def test_preload_and_main_expose_home_memory_ipc(self):
        preload = (Path(__file__).resolve().parents[1] / "desktop" / "electron" / "preload.js").read_text(encoding="utf-8")
        main = (Path(__file__).resolve().parents[1] / "desktop" / "electron" / "main.js").read_text(encoding="utf-8")
        for marker in [
            "keyStatus: () => ipcRenderer.invoke(\"key:status\")",
            "validateKey: (payload) => ipcRenderer.invoke(\"key:validate\", payload)",
            "saveKey: (payload) => ipcRenderer.invoke(\"key:save\", payload)",
            "deleteKey: () => ipcRenderer.invoke(\"key:delete\")",
            "homeSummary: (payload) => ipcRenderer.invoke(\"home:summary\", payload)",
            "memoryInspect: (payload) => ipcRenderer.invoke(\"memory:inspect\", payload)",
            "memoryExport: (payload) => ipcRenderer.invoke(\"memory:export\", payload)",
            "memoryResetLanguage: (payload) => ipcRenderer.invoke(\"memory:reset_language\", payload)",
            "memoryDeleteAll: (payload) => ipcRenderer.invoke(\"memory:delete_all\", payload)",
            "sessionCheckpoints: (payload) => ipcRenderer.invoke(\"session:checkpoints\", payload)",
            "lessonCheckpoint: (payload) => ipcRenderer.invoke(\"lesson:checkpoint\", payload)",
            "discardLessonCheckpoint: (payload) => ipcRenderer.invoke(\"lesson:checkpoint_discard\", payload)",
            "callCheckpoint: (payload) => ipcRenderer.invoke(\"call:checkpoint\", payload)",
            "discardCallCheckpoint: (payload) => ipcRenderer.invoke(\"call:checkpoint_discard\", payload)",
            "summarizeCallCheckpoint: (payload) => ipcRenderer.invoke(\"call:checkpoint_summarize\", payload)",
            "phraseAudio: (payload) => ipcRenderer.invoke(\"phrase:audio\", payload)",
        ]:
            self.assertIn(marker, preload)
        for marker in [
            'ipcMain.handle("key:status"',
            'ipcMain.handle("key:validate"',
            'ipcMain.handle("key:save"',
            'ipcMain.handle("key:delete"',
            'ipcMain.handle("home:summary"',
            'runBridge("home_summary"',
            'ipcMain.handle("memory:inspect"',
            'runBridge("memory_inspect"',
            'ipcMain.handle("memory:export"',
            "dialog.showSaveDialog",
            "fs.writeFileSync",
            'runBridge("memory_reset_language"',
            'runBridge("memory_delete_all"',
            'ipcMain.handle("session:checkpoints"',
            'runBridge("session_checkpoints"',
            'ipcMain.handle("lesson:checkpoint"',
            'runBridge("lesson_checkpoint"',
            'ipcMain.handle("call:checkpoint"',
            'runBridge("call_checkpoint"',
            'ipcMain.handle("phrase:audio"',
            'runBridge("phrase_audio"',
        ]:
            self.assertIn(marker, main)


if __name__ == "__main__":
    unittest.main()
