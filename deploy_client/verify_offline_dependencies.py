"""Resolve the complete client dependency set without network access or installs."""
import argparse
from pathlib import Path
import subprocess
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheels", type=Path, required=True)
    parser.add_argument("--requirements", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.wheels.is_dir() or not args.requirements.is_file():
        parser.error("wheel directory and requirements file must both exist")
    # Ignore the build machine's installed packages: a clean client must be able
    # to resolve every direct and transitive requirement from this wheelhouse.
    result = subprocess.run([
        sys.executable, "-m", "pip", "--disable-pip-version-check",
        "--no-cache-dir", "install", "--dry-run", "--ignore-installed",
        "--no-index", "--only-binary=:all:", "--find-links", str(args.wheels),
        "-r", str(args.requirements),
    ], check=False)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
