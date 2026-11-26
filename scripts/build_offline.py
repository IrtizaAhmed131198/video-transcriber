"""Build a Windows x64 offline ZIP from public wheels and the verified local Base model."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from download_model import BASE_FILES, ROOT, verified
from setup_environment import PACKAGE_INDEX, PINS, pip


INSTALLER = "python-3.12.10-amd64.exe"
INSTALLER_SHA256 = "67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb"
TOP_LEVEL = ("README.md", "requirements.txt", "setup.bat", "start.bat", "start-transcriber.cmd", ".gitignore")


def build(installer: Path, output: Path) -> None:
    if not verified(installer, INSTALLER_SHA256):
        raise RuntimeError(f"Expected the official, signed {INSTALLER} installer (SHA-256 mismatch)")
    model = ROOT / "models" / "base"
    if any(not verified(model / name, checksum) for name, checksum in BASE_FILES.items()):
        raise RuntimeError("Install the verified Base model in models/base before building the bundle")

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".offline-build-", dir=output.parent) as staging:
        staging = Path(staging)
        wheels = staging / "wheelhouse"
        pip("download", "--only-binary=:all:", "--index-url", PACKAGE_INDEX, "--dest", str(wheels), "-r", str(PINS))
        archive_path = staging / output.name
        with ZipFile(archive_path, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            for name in TOP_LEVEL:
                archive.write(ROOT / name, name)
            for directory in ("app", "scripts", "tests"):
                for path in sorted((ROOT / directory).rglob("*")):
                    if path.is_file() and path.suffix in {".py", ".html", ".js", ".css"}:
                        archive.write(path, path.relative_to(ROOT).as_posix())
            for name in BASE_FILES:
                archive.write(model / name, f"models/base/{name}")
            for path in sorted(wheels.glob("*.whl")):
                archive.write(path, f"wheelhouse/{path.name}", compress_type=ZIP_STORED)
            archive.write(installer, f"installers/{INSTALLER}", compress_type=ZIP_STORED)
        archive_path.replace(output)

    with output.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    print(f"Offline ZIP: {output}")
    print(f"SHA-256: {checksum}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer", type=Path, required=True, help="Path to the official Python 3.12.10 x64 installer")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "VideoTranscriber-Windows-x64-offline.zip")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12) or sysconfig.get_platform() != "win-amd64":
        parser.error("Build with Windows x64 CPython 3.12")
    try:
        build(args.installer, args.output.resolve())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Offline bundle could not be built: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
