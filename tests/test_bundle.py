"""The packaging: a signed package reads back, and the models' list says each file's size and SHA-256."""

import hashlib
import importlib.util
import json
import tarfile
from pathlib import Path

from tests.support import Sandboxed

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bundle", ROOT / "packaging/bundle.py")
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)


class BundleTests(Sandboxed):
    def test_a_package_is_signed_and_never_overwritten(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = Ed25519PrivateKey.generate()
        pem = self.tmp / "key.pem"
        pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
        payload = self.tmp / "blu.tar"
        payload.write_bytes(b"payload")
        target = self.tmp / "blu-1.3.0.9.update"
        bundle.package(target, {"product": "Blu", "version": "1.3.0.9"}, {"blu.tar": payload}, pem)
        with tarfile.open(target) as tar:
            names = tar.getnames()
            manifest = tar.extractfile("manifest.json").read()
            signature = tar.extractfile("manifest.sig").read()
        self.assertEqual(names, ["manifest.json", "manifest.sig", "blu.tar"])
        key.public_key().verify(signature, manifest)                 # raises if it does not check
        self.assertEqual(json.loads(manifest)["version"], "1.3.0.9")
        self.assertIn(hashlib.sha256(target.read_bytes()).hexdigest(), (self.tmp / "blu-1.3.0.9.update.sha256").read_text())
        with self.assertRaises(SystemExit):
            bundle.package(target, {}, {}, pem)

    def test_the_models_list(self):
        from blu.engine.catalogue import MODELS
        volume = self.tmp / "volume"
        for model in MODELS.values():
            for name in model.files.values():
                path = volume / model.folder / name
                if name.endswith("-data"):
                    (path / "voices").mkdir(parents=True)
                    (path / "voices/x").write_bytes(b"x")
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(name.encode())
        manifest = bundle.model_files(volume, self.tmp / "out")
        self.assertEqual(set(manifest), {m.folder for m in MODELS.values()})
        entry = manifest["Qwen3.5-4B-Q4_K_M-1"]["files"]["Qwen3.5-4B-Q4_K_M.gguf"]
        self.assertEqual(entry, [len(b"Qwen3.5-4B-Q4_K_M.gguf"), hashlib.sha256(b"Qwen3.5-4B-Q4_K_M.gguf").hexdigest()])
        self.assertIn("espeak-ng-data/voices/x", manifest["piper-en_US-ljspeech-medium-1"]["files"])
        self.assertTrue((self.tmp / "out/models/MANIFEST.json").exists())


class EngineProgramsTests(Sandboxed):
    def layout(self, gpu: bool) -> Path:
        bins = self.tmp / ("gpu-bin" if gpu else "bin")
        if gpu:
            for folder, names in (("llama", ["llama-server", "libggml-cuda.so", "libggml.so.0.28.0"]),
                                  ("whisper", ["whisper-cli", "libggml-cuda.so"]), ("cuda", ["libcublasLt.so.13"])):
                (bins / folder).mkdir(parents=True)
                for name in names:
                    (bins / folder / name).write_text(name)
            (bins / "llama" / "libggml.so.0").symlink_to("libggml.so.0.28.0")
        else:
            bins.mkdir()
            for name in ("llama-server", "whisper-cli"):
                (bins / name).write_text(name)
        return bins

    def build(self, bins: Path) -> Path:
        from unittest import mock
        with mock.patch.object(bundle.subprocess, "run"):                  # no pip here
            return bundle.build_root(self.tmp / "out", bins)

    def test_the_gpu_builds_folders_go_in_whole_with_their_links(self):
        opt = self.build(self.layout(gpu=True)) / "opt/blu/bin"
        self.assertEqual(sorted(p.name for p in opt.iterdir()), ["cuda", "llama", "whisper"])
        self.assertTrue((opt / "llama/libggml.so.0").is_symlink())
        self.assertTrue((opt / "cuda/libcublasLt.so.13").is_file())

    def test_the_older_processor_only_pair_still_goes_in(self):
        opt = self.build(self.layout(gpu=False)) / "opt/blu/bin"
        self.assertEqual(sorted(p.name for p in opt.iterdir()), ["llama-server", "whisper-cli"])


class OnceTests(Sandboxed):
    def test_a_blu_build_that_is_made_already_is_refused_before_anything_is_touched(self):
        import subprocess
        import sys
        from blu import VERSION
        (self.tmp / f"blu-{VERSION}.update").write_bytes(b"made")
        (self.tmp / f"blu-{VERSION}").mkdir()
        (self.tmp / f"blu-{VERSION}" / "keep").write_text("untouched")
        done = subprocess.run([sys.executable, str(ROOT / "packaging/bundle.py"), "--out", str(self.tmp), "--bin",
                               str(self.tmp), "--models", str(self.tmp)], capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("exists already", done.stderr)
        self.assertEqual((self.tmp / f"blu-{VERSION}" / "keep").read_text(), "untouched")
