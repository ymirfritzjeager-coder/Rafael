"""Pruebas unitarias mínimas de Rafael (sin Ollama, Whisper ni ComfyUI)."""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_module(name: str, filename: str):
    path = ROOT / filename
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestVoiceHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("RAFAEL_PORT", "8768")
        cls.voice = load_module("rafael_voice", "rafael_voice.py")

    def test_port_is_8768_with_env(self):
        self.assertEqual(self.voice.PORT, 8768)

    def test_youtube_valid(self):
        url = self.voice.validate_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn("youtube.com", url)

    def test_youtube_rejects_non_youtube(self):
        with self.assertRaises(ValueError):
            self.voice.validate_youtube_url("https://example.com/watch?v=x")

    def test_remove_prefix_overlap(self):
        cleaned = self.voice.remove_prefix_overlap(
            "hola mundo de prueba",
            "mundo de prueba y más texto",
        )
        self.assertTrue(cleaned.startswith("y más") or "más" in cleaned)


class TestImagegenFamilies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img = load_module("rafael_imagegen", "rafael_imagegen.py")

    def test_detect_sd15(self):
        self.assertEqual(self.img.detect_family("v1-5-pruned.safetensors"), "sd15")

    def test_detect_sdxl(self):
        self.assertEqual(self.img.detect_family("sd_xl_base_1.0.safetensors"), "sdxl")

    def test_detect_flux(self):
        self.assertEqual(self.img.detect_family("flux1-schnell.safetensors"), "flux_schnell")
        self.assertEqual(self.img.detect_family("flux1-dev.safetensors"), "flux_dev")

    def test_families_have_sizes(self):
        for key, fam in self.img.FAMILIES.items():
            self.assertTrue(fam["sizes"], msg=key)
            self.assertIn("default_size", fam)


class TestMcpDefaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mcp = load_module("rafael_mcp", "rafael_mcp.py")

    def test_known_providers(self):
        expected = {"notion", "gmail", "obsidian", "perplexity", "interactive_brokers"}
        self.assertEqual(set(self.mcp.DEFAULTS.keys()), expected)


if __name__ == "__main__":
    unittest.main()
