"""Build Lambda assets without Docker.

* ``build/layer/python``: the ``mcp_gateway`` runtime package plus the
  hash-pinned dependencies from ``requirements/runtime.lock``, installed as
  binary wheels for linux/aarch64 CPython 3.13 using pip's cross-platform
  options. Nothing is compiled, so it works from any host OS/architecture.
* ``build/functions/<name>``: each server's code plus ``run.sh`` (the Web
  Adapter handler) and that server's optional ``requirements.txt``.
"""

from __future__ import annotations

import argparse
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from infra.servers import discover  # noqa: E402

PYTHON_VERSION = "3.13"
# Lambda's python3.13 runtime runs on Amazon Linux 2023 (glibc 2.34).
PLATFORMS = ["manylinux2014_aarch64", "manylinux_2_28_aarch64", "manylinux_2_34_aarch64"]
EXCLUDE = shutil.ignore_patterns("__pycache__", "*.pyc", "infra.py", "requirements.txt", "tests")


def pip_install_for_lambda(target: Path, requirements: Path) -> None:
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--quiet",
        "--disable-pip-version-check",
        "--no-compile",
        "--target",
        str(target),
        "--implementation",
        "cp",
        "--python-version",
        PYTHON_VERSION,
        "--only-binary=:all:",
        "--no-deps",
        "-r",
        str(requirements),
    ]
    for platform in PLATFORMS:
        cmd += ["--platform", platform]
    subprocess.run(cmd, check=True)


def build_layer(out: Path) -> None:
    site = out / "layer" / "python"
    shutil.rmtree(out / "layer", ignore_errors=True)
    site.mkdir(parents=True)
    pip_install_for_lambda(site, ROOT / "requirements" / "runtime.lock")
    shutil.copytree(
        ROOT / "runtime" / "mcp_gateway",
        site / "mcp_gateway",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for cache in site.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def build_functions(out: Path) -> list[str]:
    functions = out / "functions"
    shutil.rmtree(functions, ignore_errors=True)
    names = []
    for spec in discover():
        dest = functions / spec.name
        shutil.copytree(spec.path, dest, ignore=EXCLUDE)
        run_sh = dest / "run.sh"
        shutil.copy2(ROOT / "runtime" / "run.sh", run_sh)
        run_sh.chmod(run_sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        extra = spec.path / "requirements.txt"
        if extra.is_file():
            # --no-deps: list every transitive dependency, pinned (hashes recommended).
            pip_install_for_lambda(dest, extra)
        names.append(spec.name)
    return names


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "build")
    args = parser.parse_args()
    build_layer(args.out)
    names = build_functions(args.out)
    print(f"layer -> {args.out / 'layer'}; functions -> {', '.join(names)}")


if __name__ == "__main__":
    main()
