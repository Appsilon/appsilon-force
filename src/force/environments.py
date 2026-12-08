from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

SPEC_NAME = "force.toml"
READY = ".force-ready"
INSTALL_TIMEOUT_SECONDS = 1800


class SkillSetupError(Exception):
    pass


@dataclass
class Environment:
    """What a skill needs installed, read from the force.toml beside its SKILL.md, and where Force keeps it."""

    skill: str
    python: str
    git: str
    ref: str
    requirements: str
    packages: list[str]
    stands_in_for: str
    sha256: str

    @property
    def path(self) -> Path:
        return cache_dir() / "envs" / f"{self.skill}-{self.sha256[:12]}"

    @property
    def ready(self) -> bool:
        return (self.path / READY).exists()

    @property
    def programs(self) -> Path:
        return self.path / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")

    def plan(self) -> list[str]:
        """What installing it will do, in plain words, so a person can agree to it first."""
        steps = []
        if self.git != "":
            steps.append(f"download {self.git}" + (f" at {self.ref}" if self.ref != "" else ""))
        steps.append(f"set up Python {self.python or 'matching this one'} in a folder of its own")
        if self.requirements != "":
            steps.append(f"install the packages listed in its {self.requirements}")
        if len(self.packages) > 0:
            steps.append(f"install {', '.join(self.packages)}")
        return steps

    def record(self) -> dict[str, Any]:
        return {"sha256": self.sha256, "path": str(self.path), "source": self.git, "ref": self.ref, "python": self.python}


def cache_dir() -> Path:
    override = os.environ.get("FORCE_CACHE_DIR", "")
    if override != "":
        return Path(override)
    return Path(os.environ.get("XDG_CACHE_HOME", "") or Path.home() / ".cache") / "force"


def read_environment(skill_name: str, skill_dir: Path) -> Environment | None:
    spec_path = skill_dir / SPEC_NAME
    if not spec_path.exists():
        return None
    raw = spec_path.read_bytes()
    try:
        spec = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise SkillSetupError(f"{spec_path} cannot be read: {error}") from error
    source = spec.get("source", {})
    return Environment(
        skill=skill_name,
        python=str(spec.get("python", "")),
        git=str(source.get("git", "")),
        ref=str(source.get("ref", "")),
        requirements=str(spec.get("requirements", "")),
        packages=[str(package) for package in spec.get("packages", [])],
        stands_in_for=str(spec.get("stands_in_for", "")),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def _uv() -> list[str]:
    found = shutil.which("uv")
    if found is not None:
        return [found]
    bundled = subprocess.run([sys.executable, "-m", "uv", "--version"], capture_output=True)
    if bundled.returncode == 0:
        return [sys.executable, "-m", "uv"]
    raise SkillSetupError("Installing a skill's tools needs uv, which was not found. Install it from https://docs.astral.sh/uv/ and try again.")


def _do(command: list[str], say: Callable[[str], None], what: str) -> None:
    say(what)
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=INSTALL_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as stalled:
        raise SkillSetupError(f"Could not {what}: it did not finish within {INSTALL_TIMEOUT_SECONDS // 60} minutes") from stalled
    if done.returncode != 0:
        raise SkillSetupError(f"Could not {what}: {(done.stderr or done.stdout).strip()[-600:]}")


def install(environment: Environment, say: Callable[[str], None]) -> Path:
    """Build the environment in its own folder. Safe to call again: a finished one is left as it is, a half-built one is redone."""
    if environment.ready:
        return environment.path
    uv = _uv()
    building = environment.path
    shutil.rmtree(building, ignore_errors=True)
    building.parent.mkdir(parents=True, exist_ok=True)
    try:
        if environment.git != "":
            if shutil.which("git") is None:
                raise SkillSetupError("Downloading a skill's tool needs git, which was not found.")
            branch = ["--branch", environment.ref] if environment.ref != "" else []
            _do(["git", "clone", "--quiet", "--depth", "1", *branch, environment.git, str(building)], say, f"download {environment.git}")
            shutil.rmtree(building / ".git", ignore_errors=True)
        else:
            building.mkdir()
        python = ["--python", environment.python] if environment.python != "" else ["--python", sys.executable]
        _do([*uv, "venv", "--quiet", *python, str(building / ".venv")], say, f"set up Python {environment.python or 'for it'}")
        programs = building / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")
        interpreter = str(programs / ("python.exe" if sys.platform == "win32" else "python"))
        if environment.requirements != "":
            requirements = building / environment.requirements
            if not requirements.exists():
                raise SkillSetupError(f"{environment.requirements} is not in the downloaded tool")
            _do([*uv, "pip", "install", "--quiet", "--python", interpreter, "-r", str(requirements)], say, f"install the packages in {environment.requirements}")
        if len(environment.packages) > 0:
            _do([*uv, "pip", "install", "--quiet", "--python", interpreter, *environment.packages], say, f"install {', '.join(environment.packages)}")
        (building / READY).write_text(environment.sha256, encoding="utf-8")
    except SkillSetupError:
        shutil.rmtree(building, ignore_errors=True)
        raise
    return building
