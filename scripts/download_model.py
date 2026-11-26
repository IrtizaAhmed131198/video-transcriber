"""Install the pinned multilingual Base checkpoint into its local model directory."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent.parent
REPOSITORY = "Systran/faster-whisper-base"
REVISION = "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
BASE_FILES = {
    "config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
    "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    "README.md": "b922acef3616e27b1d416260b63ba7114c732f0315012006781af2da69cd1ebf",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}


def verified(path: Path, checksum: str) -> bool:
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == checksum
    except FileNotFoundError:
        return False


def ensure_base(models_dir: Path, *, offline: bool) -> None:
    destination = (ROOT / models_dir / "base").resolve()
    missing = {name: checksum for name, checksum in BASE_FILES.items() if not verified(destination / name, checksum)}
    if not missing:
        print("Multilingual Base model verified. No download needed.")
        return

    bundled = ROOT / "models" / "base"
    bundled_files = {
        name for name, checksum in missing.items()
        if destination != bundled.resolve() and verified(bundled / name, checksum)
    }
    to_download = sorted(missing.keys() - bundled_files)
    if offline and to_download:
        raise RuntimeError(f"Offline Base model is missing or invalid: {', '.join(to_download)}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".base-download-", dir=destination.parent) as temporary:
        staged = Path(temporary)
        if to_download:
            os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
            os.environ["HF_HUB_DISABLE_XET"] = "1"
            from huggingface_hub import snapshot_download

            snapshot_download(
                REPOSITORY, revision=REVISION, local_dir=staged, allow_patterns=to_download,
                endpoint="https://huggingface.co", token=False,
            )
        for name in bundled_files:
            shutil.copyfile(bundled / name, staged / name)
        for name, checksum in missing.items():
            if not verified(staged / name, checksum):
                raise RuntimeError(f"Base model checksum did not match: {name}")
        destination.mkdir(exist_ok=True)
        for name in missing:
            (staged / name).replace(destination / name)
    print("Multilingual Base model installed and verified.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-dir", type=Path, default=Path(os.environ.get("TRANSCRIBER_MODELS_DIR", ROOT / "models")))
    parser.add_argument("--offline", action="store_true", help="Verify or copy bundled files without contacting the model host")
    args = parser.parse_args()
    try:
        ensure_base(args.models_dir, offline=args.offline)
    except (OSError, RuntimeError, ImportError) as error:
        print(f"Model setup failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
