"""Build the release packages with PyInstaller.

    python packaging/build.py              both packages into dist/
    python packaging/build.py --zip        folder build only
    python packaging/build.py --exe        single-file build only
    python packaging/build.py --python X   use interpreter X, which must have PyInstaller

Without --python, PyInstaller is installed into a throwaway virtual environment
under the temp folder (created and removed here), so nothing is added to the
Python that runs this script.

Output in dist/:
    PUKEY_Goddess_SaveEditor_v<version>.zip   folder build (recommended)
    PUKEY_Goddess_SaveEditor_v<version>.exe   single-file build
    SHA256SUMS.txt

Copyright (c) 2026 DelayNooMore
SPDX-License-Identifier: CC-BY-NC-4.0
"""

import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "PUKEY_Goddess_SaveEditor"


def version():
    source = (ROOT / "save_editor.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "(.+?)"', source, re.M).group(1)


def toolchain(work):
    """A python.exe that has PyInstaller."""
    if "--python" in sys.argv:
        return Path(sys.argv[sys.argv.index("--python") + 1])
    env = work / "venv"
    print("creating a temporary build environment ...")
    venv.EnvBuilder(with_pip=True).create(env)
    python = env / "Scripts" / "python.exe"
    subprocess.run([str(python), "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
                    "-q", "pyinstaller"], check=True)
    return python


def build(python, work, mode, dist):
    subprocess.run([
        str(python), "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", f"--{mode}",
        "--name", NAME,
        "--icon", str(ROOT / "packaging" / "app.ico"),
        "--version-file", str(ROOT / "packaging" / "version_info.txt"),
        "--distpath", str(dist), "--workpath", str(work / "build"), "--specpath", str(work),
        str(ROOT / "save_editor.py"),
    ], check=True)


def zip_folder(folder, target):
    """Zip the folder build under a single top-level directory of its own name."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            archive.write(path, Path(NAME) / path.relative_to(folder))


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    want_zip = "--exe" not in sys.argv
    want_exe = "--zip" not in sys.argv
    release = f"{NAME}_v{version()}"
    if not (ROOT / "packaging" / "app.ico").is_file():
        subprocess.run([sys.executable, str(ROOT / "packaging" / "make_icon.py"),
                        str(ROOT / "packaging" / "app.ico")], check=True)
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="saveeditor_build_"))
    try:
        python = toolchain(work)
        outputs = []
        if want_zip:
            folder = work / "folder"
            build(python, work, "onedir", folder)
            outputs.append(dist / f"{release}.zip")
            zip_folder(folder / NAME, outputs[-1])
        if want_exe:
            single = work / "single"
            build(python, work, "onefile", single)
            outputs.append(dist / f"{release}.exe")
            shutil.copy2(single / f"{NAME}.exe", outputs[-1])
        # LF line endings whatever the platform, so `sha256sum -c` works everywhere.
        with open(dist / "SHA256SUMS.txt", "w", encoding="ascii", newline="\n") as f:
            f.write("".join(f"{sha256(p)} *{p.name}\n" for p in outputs))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for path in outputs:
        print(f"{path}  ({path.stat().st_size / 1024 / 1024:.1f} MB)")


if __name__ == "__main__":
    main()
