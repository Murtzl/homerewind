"""Thin wrapper around the git command line."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

GIT_USER_NAME = "HomeRewind"
GIT_USER_EMAIL = "homerewind@local"


class GitError(RuntimeError):
    """Raised when a git command fails."""


@dataclass(frozen=True)
class Commit:
    sha: str
    date: str
    subject: str


class GitRepo:
    """A git repository whose work tree mirrors the tracked config files."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        # Ignore any system or user git config: behaviour must not depend on it.
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["LC_ALL"] = "C"
        return env

    def run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["git", "-C", str(self.path), *args],
            capture_output=True,
            text=True,
            env=self._env(),
            check=False,
        )
        if check and result.returncode != 0:
            raise GitError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result

    @property
    def exists(self) -> bool:
        return (self.path / ".git").is_dir()

    def ensure_initialized(self) -> None:
        """Create the repository if needed and (re)apply the fixed git identity."""
        self.path.mkdir(parents=True, exist_ok=True)
        if not self.exists:
            self.run("init", "--quiet", "--initial-branch=main")
        self.run("config", "user.name", GIT_USER_NAME)
        self.run("config", "user.email", GIT_USER_EMAIL)
        self.run("config", "commit.gpgsign", "false")
        self.run("config", "core.autocrlf", "false")

    def has_commits(self) -> bool:
        return (
            self.exists
            and self.run("rev-parse", "--verify", "--quiet", "HEAD", check=False).returncode == 0
        )

    def stage_all(self) -> list[str]:
        """Stage every change in the work tree and return the staged status lines."""
        self.run("add", "--all")
        status = self.run("status", "--porcelain", "--no-renames").stdout
        return [line for line in status.splitlines() if line.strip()]

    def commit(self, message: str, author: str | None = None) -> str:
        """Commit the index. ``author`` is ``"Name <email>"``; default: the repo identity."""
        args = ["commit", "--quiet", "--no-verify", "-m", message]
        if author is not None:
            args.append(f"--author={author}")
        self.run(*args)
        return self.run("rev-parse", "--short", "HEAD").stdout.strip()

    def log(self, limit: int) -> list[Commit]:
        if not self.has_commits():
            return []
        out = self.run(
            "log",
            f"--max-count={limit}",
            "--date=format:%Y-%m-%d %H:%M:%S",
            "--format=%h%x1f%ad%x1f%s",
        ).stdout
        commits = []
        for line in out.splitlines():
            sha, date, subject = line.split("\x1f", 2)
            commits.append(Commit(sha=sha, date=date, subject=subject))
        return commits

    def resolve(self, ref: str) -> str:
        """Resolve a user-supplied ref to a full commit sha, or raise GitError."""
        if not self.has_commits():
            raise GitError("no snapshots yet")
        result = self.run(
            "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}", check=False
        )
        if result.returncode != 0:
            raise GitError(f"unknown commit: {ref}")
        return result.stdout.strip()

    def show(self, sha: str) -> str:
        """Return the commit header, file stats and patch of a commit."""
        return self.run(
            "show", "--stat", "--patch", "--no-color", "--date=iso", "--format=fuller", sha
        ).stdout
