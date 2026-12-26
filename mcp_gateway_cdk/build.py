"""Build Lambda assets without Docker.

* ``build/layer/python``: the ``mcp_gateway`` runtime package plus the
  hash-pinned dependencies from ``requirements/runtime.txt``, installed as
  binary wheels for linux/aarch64 CPython 3.13 using pip's cross-platform
  options. Nothing is compiled, so it works from any host OS/architecture.
* ``build/functions/<name>``: each server's code plus ``run.sh`` (the Web
  Adapter handler) and that server's optional ``requirements.txt``.

``build(servers_dir, out)`` does the same for the servers of a repo that installs this package.
"""

from __future__ import annotations

import argparse
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from mcp_gateway_cdk.config import ROOT
from mcp_gateway_cdk.servers import SERVERS_DIR, discover

PYTHON_VERSION = "3.13"
# Lambda's python3.13 runtime runs on Amazon Linux 2023 (glibc 2.34).
PLATFORMS = ["manylinux2014_aarch64", "manylinux_2_28_aarch64", "manylinux_2_34_aarch64"]
EXCLUDE = shutil.ignore_patterns("__pycache__", "*.pyc", "infra.py", "requirements.txt", "tests")


# Installed as a package, these files sit inside it (see pyproject.toml); in a checkout they do not.
_PACKAGE = Path(__file__).resolve().parent
_PACKAGED = (_PACKAGE / "runtime.txt").is_file()
RUNTIME_LOCK = _PACKAGE / "runtime.txt" if _PACKAGED else ROOT / "requirements" / "runtime.txt"
RUN_SH = _PACKAGE / "run.sh" if _PACKAGED else ROOT / "runtime" / "run.sh"
RUNTIME_PACKAGE = ROOT / "mcp_gateway" if _PACKAGED else ROOT / "runtime" / "mcp_gateway"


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
    subprocess.run(cmd, check=True)  # noqa: S603


def build_layer(out: Path) -> None:
    site = out / "layer" / "python"
    shutil.rmtree(out / "layer", ignore_errors=True)
    site.mkdir(parents=True)
    pip_install_for_lambda(site, RUNTIME_LOCK)
    shutil.copytree(
        RUNTIME_PACKAGE,
        site / "mcp_gateway",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for cache in site.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def build_functions(out: Path, servers_dir: Path = SERVERS_DIR) -> list[str]:
    functions = out / "functions"
    shutil.rmtree(functions, ignore_errors=True)
    names = []
    for spec in discover(servers_dir):
        dest = functions / spec.name
        shutil.copytree(spec.path, dest, ignore=EXCLUDE)
        run_sh = dest / "run.sh"
        shutil.copy2(RUN_SH, run_sh)
        run_sh.chmod(run_sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        extra = spec.path / "requirements.txt"
        if extra.is_file():
            # --no-deps: list every transitive dependency, pinned (hashes recommended).
            pip_install_for_lambda(dest, extra)
        names.append(spec.name)
    return names


def build(servers_dir: Path = SERVERS_DIR, out: Path = ROOT / "build") -> list[str]:
    """The layer and every server's function asset, under ``out``. Returns the server names."""
    build_layer(out)
    return build_functions(out, servers_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "build")
    args = parser.parse_args()
    names = build(out=args.out)
    print(f"layer -> {args.out / 'layer'}; functions -> {', '.join(names)}")


if __name__ == "__main__":
    main()
