"""Install and verify the pinned dependencies inside the project virtual environment."""

import argparse
from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

from download_model import ROOT, ensure_base


PINS = ROOT / "requirements.txt"
PACKAGE_INDEX = "https://pypi.org/simple"


def pip(*args: str) -> None:
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")}
    environment["PIP_CONFIG_FILE"] = os.devnull
    subprocess.run(
        [sys.executable, "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check", *args],
        env=environment, check=True,
    )


def installed_versions_match() -> bool:
    for line in PINS.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            name, expected = line.split("==", 1)
            try:
                if version(name.strip()) != expected.strip():
                    return False
            except PackageNotFoundError:
                return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12) or sysconfig.get_platform() != "win-amd64" or sys.prefix == sys.base_prefix:
        parser.error("Use setup.bat to run this script in a Windows x64 CPython 3.12 virtual environment")
    try:
        if installed_versions_match():
            print("Pinned dependencies already installed. Skipping installation.", flush=True)
        else:
            wheelhouse = ROOT / "wheelhouse"
            if args.offline and not wheelhouse.is_dir():
                raise RuntimeError("Offline setup requires the wheelhouse folder from the offline bundle")
            source = ("--no-index", "--find-links", str(wheelhouse)) if args.offline else ("--index-url", PACKAGE_INDEX)
            pip("install", "--only-binary=:all:", *source, "-r", str(PINS))
        pip("check")
        pip_import_check()
        ensure_base(Path(os.environ.get("TRANSCRIBER_MODELS_DIR", ROOT / "models")), offline=args.offline)
    except (OSError, RuntimeError, subprocess.CalledProcessError, ImportError) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        return 1
    print("Setup complete. Run start.bat to open the local application.")
    return 0


def pip_import_check() -> None:
    try:
        import av
        import ctranslate2
        import onnxruntime
        from faster_whisper import WhisperModel
    except (ImportError, OSError) as error:
        raise RuntimeError("Could not load the transcription libraries. Check the Visual C++ x64 runtime.") from error
    if "int8" not in ctranslate2.get_supported_compute_types("cpu"):
        raise RuntimeError("This processor cannot run CTranslate2 CPU INT8 inference")


if __name__ == "__main__":
    raise SystemExit(main())
