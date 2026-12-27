"""Blu's build: what goes into Blu AOS's image, the Blu-alone package, and the model packages.

    python3 packaging/bundle.py --out DIR --bin DIR --models DIR [--key PEM] [--number D]

DIR/blu-1.3.0.D/root/           Blu as it sits in the image: /opt/blu (code, its Python libraries, bin/ with
                                llama-server and whisper-cli), and its units, accounts and folders under /usr/lib
DIR/blu-1.3.0.D/version.json
DIR/blu-1.3.0.D.update          the Blu-alone package (B = 3): a tar of manifest.json, manifest.sig and blu.tar
DIR/models/<folder>/...         the default models, as the image carries them for the installer, and MANIFEST.json
DIR/model-packages/<Name>-1/    each model's signed package and docs/ (HQ common/VERSIONING.md section 9)

Packages are signed with the update key of this build laptop (KEY; never in any repository). A model package has its
own package number, from 1. --bin is where llama-server and whisper-cli are: the GPU build's folders (llama/, whisper/,
cuda/: blu/engine/gpu.py) or the older processor-only pair; --models a models volume.
"""

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from blu import CHANNEL, OWNER, VERSION, lineage  # noqa: E402
from blu.engine.catalogue import MODELS  # noqa: E402

LIBS = ["numpy", "onnxruntime", "sherpa-onnx", "tokenizers"]
GPU_FOLDERS = ("llama", "whisper", "cuda")
UPSTREAM = {
    "qwen3.5-4b": "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF (base Qwen/Qwen3.5-4B)",
    "qwen3.5-2b": "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF (base Qwen/Qwen3.5-2B)",
    "whisper-turbo": "https://huggingface.co/ggerganov/whisper.cpp (ggml-large-v3-turbo-q5_0.bin; OpenAI Whisper)",
    "whisper-bn": "https://huggingface.co/SayedShaun/bengali-whisper-medium-ggml (ggml-model-q6_k.bin; from SayedShaun/bengali-whisper-medium)",
    "injection-detector": "https://huggingface.co/protectai/deberta-v3-base-prompt-injection-v2 (onnx/, 90c9989)",
    "silero-vad": "https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models (silero_vad_v5.onnx; snakers4/silero-vad)",
    "live-en": "https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models (sherpa-onnx-streaming-zipformer-en-20M-2023-02-17)",
    "voice-en": "https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models (vits-piper-en_US-ljspeech-medium; rhasspy/piper)",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sign(manifest: bytes, key: Path) -> bytes:
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    return load_pem_private_key(key.read_bytes(), password=None).sign(manifest)


def package(path: Path, manifest: dict, members: dict[str, Path], key: Path | None) -> None:
    """A signed package: manifest.json (sorted keys, as signed), manifest.sig, then the files."""
    body = json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=1).encode()
    if path.exists():
        raise SystemExit(f"{path} exists already: never overwritten")
    temp = path.with_suffix(path.suffix + ".part")
    with tarfile.open(temp, "w", format=tarfile.PAX_FORMAT) as tar:
        for name, data in (("manifest.json", body), ("manifest.sig", sign(body, key) if key else b"")):
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(data), int(time.time()), 0o644
            tar.addfile(info, io.BytesIO(data))
        for name, source in members.items():
            tar.add(source, arcname=name, recursive=False)
    temp.replace(path)
    path.with_name(path.name + ".sha256").write_text(f"{sha256(path)}  {path.name}\n")


def commit() -> str:
    done = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True).stdout.strip()
    return done.stdout.strip() + ("+" if dirty else "")


def build_root(out: Path, bins: Path) -> Path:
    root = out / "root"
    if root.exists():
        shutil.rmtree(root)
    opt = root / "opt/blu"
    shutil.copytree(ROOT / "blu", opt / "blu", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "docs", opt / "docs")
    shutil.copy2(ROOT / "README.md", opt / "README.md")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-compile", "--only-binary=:all:",
                    "--target", str(opt / "lib"), *LIBS], check=True)
    (opt / "bin").mkdir()
    if (bins / "llama" / "llama-server").is_file():
        # The GPU build (~/blu-bench/build-cuda.sh): each program in its folder with its ggml backends (every
        # processor variant and CUDA), and NVIDIA's CUDA runtime and cuBLAS (redistributable under NVIDIA's CUDA
        # licence) in cuda/, found through the programs' $ORIGIN/../cuda.
        for folder in GPU_FOLDERS:
            shutil.copytree(bins / folder, opt / "bin" / folder, symlinks=True)
    else:
        for name in ("llama-server", "whisper-cli"):
            shutil.copy2(bins / name, opt / "bin" / name)
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    for unit in (ROOT / "packaging/systemd").glob("*.service"):
        shutil.copy2(unit, units / unit.name)
    (root / "usr/lib/sysusers.d").mkdir(parents=True)
    shutil.copy2(ROOT / "packaging/sysusers.conf", root / "usr/lib/sysusers.d/blu.conf")
    (root / "usr/lib/tmpfiles.d").mkdir(parents=True)
    shutil.copy2(ROOT / "packaging/tmpfiles.conf", root / "usr/lib/tmpfiles.d/blu.conf")
    return root


def model_files(models: Path, out: Path) -> dict:
    """The default models as the image carries them (symlinks followed), with each file's size and SHA-256."""
    target = out / "models"
    manifest = {}
    for model in MODELS.values():
        source = models / model.folder
        for role, name in model.files.items():
            path = source / name
            if path.is_dir():
                shutil.copytree(path, target / model.folder / name, dirs_exist_ok=True)
                continue
            (target / model.folder).mkdir(parents=True, exist_ok=True)
            dest = target / model.folder / name
            if not dest.exists() or dest.stat().st_size != path.stat().st_size:
                shutil.copy2(path, dest)
        files = {}
        for path in sorted((target / model.folder).rglob("*")):
            if path.is_file():
                files[str(path.relative_to(target / model.folder))] = [path.stat().st_size, sha256(path)]
        manifest[model.folder] = {"model": model.id, "kind": model.kind, "licence": model.licence, "files": files}
    (target / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return manifest


def model_packages(out: Path, manifest: dict, key: Path | None, test: bool = False) -> list[Path]:
    made = []
    for folder, entry in manifest.items():
        name = folder.rsplit("-", 1)[0]
        lower = folder.lower()
        home = out / "model-packages" / folder
        target = home / f"{lower}.model"
        if target.exists():
            made.append(target)
            continue
        (home / "docs" / "tests").mkdir(parents=True, exist_ok=True)
        model = MODELS[entry["model"]]
        package(target, {"product": "Blu model", "name": name, "package": 1, "model": model.id, "kind": model.kind,
                         "licence": model.licence, "source": UPSTREAM.get(model.id, ""), "files": entry["files"]},
                {f"files/{rel}": out / "models" / folder / rel for rel in entry["files"]}, key)
        (home / "docs" / f"{lower}.model.sha256").write_text(target.with_name(target.name + ".sha256").read_text())
        target.with_name(target.name + ".sha256").unlink()
        day = time.strftime("%d %b %Y").lstrip("0")
        lines = [f"# {folder}", "", f"- Model package for Blu Engine ({model.kind}; task model `{model.id}`), package "
                 f"number 1, made {day} with Blu {VERSION}.", f"- Licence: {model.licence}.",
                 f"- Where it came from: {UPSTREAM.get(model.id, 'uncertain')}.",
                 "- Signed with the build machine's update key" + (" (its TEST key)" if test else "") +
                 " (a model key of its own is the plan's proposal, not made yet).", "", "## Files (size, SHA-256 here and "
                 "upstream: the same file, not changed)", ""]
        lines += [f"- `{rel}`: {size} bytes, `{digest}`" for rel, (size, digest) in entry["files"].items()]
        (home / "docs" / "CHANGES.md").write_text("\n".join(lines) + "\n")
        made.append(target)
    return made


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--bin", required=True, type=Path)
    parser.add_argument("--models", required=True, type=Path)
    parser.add_argument("--key", type=Path, default=Path.home() / "bluaos-build/keys/update-signing.pem")
    parser.add_argument("--test-key", action="store_true",
                        help="the key is a build machine's TEST key: the record and the package say so")
    parser.add_argument("--skip-model-packages", action="store_true")
    parser.add_argument("--models-only", action="store_true", help="only the models and their packages")
    args = parser.parse_args()
    key = args.key if args.key.exists() else None
    if args.models_only:
        manifest = model_files(args.models, args.out)
        made = model_packages(args.out, manifest, key, args.test_key)
        total = sum(size for entry in manifest.values() for size, _ in entry["files"].values())
        print(f"models {total / 1e9:.2f} GB; {len(made)} model packages")
        return
    if (args.out / f"blu-{VERSION}.update").exists():
        # A Blu build is made once: its folder is never half-made again (a second run had begun to).
        raise SystemExit(f"blu-{VERSION}.update exists already: Blu build {VERSION} is made; raise the version")
    out = args.out / f"blu-{VERSION}"
    out.mkdir(parents=True, exist_ok=True)
    record = {"version": VERSION, "channel": CHANNEL, "commit": commit(), "date": time.strftime("%Y-%m-%d", time.gmtime()),
              "owner": OWNER, **({"key": "test"} if args.test_key else {})}
    (out / "version.json").write_text(json.dumps(record) + "\n")
    root = build_root(out, args.bin)
    shutil.copy2(out / "version.json", root / "opt/blu/version.json")
    blu_tar = out / "blu.tar"
    with tarfile.open(blu_tar, "w") as tar:
        tar.add(root, arcname=".")
    package(args.out / f"blu-{VERSION}.update", {"product": "Blu", **record, "lineage": lineage(),
                                                 "files": {"blu.tar": [blu_tar.stat().st_size, sha256(blu_tar)]}},
            {"blu.tar": blu_tar}, key)
    blu_tar.unlink()
    manifest = model_files(args.models, args.out)
    if not args.skip_model_packages:
        model_packages(args.out, manifest, key, args.test_key)
    total = sum(size for entry in manifest.values() for size, _ in entry["files"].values())
    print(f"Blu {VERSION} ({record['commit']}): {args.out / f'blu-{VERSION}.update'}; models {total / 1e9:.2f} GB")


if __name__ == "__main__":
    main()
