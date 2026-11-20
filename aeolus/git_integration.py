"""Git integration for AEOLUS (Worktrees and Branch-per-ticket isolation).
In Git mode:
1. Refuses to run on a dirty tree.
2. Creates branch and worktree per ticket from base branch `aeolus/dev`.
3. Commits and merges to `aeolus/dev` on successful verification.
4. Reverts via git worktree cleanup on failure or halt.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class DirtyTreeError(RuntimeError):
    """Raised when git mode is invoked on a repository with uncommitted changes."""
    pass


class GitIntegrationError(RuntimeError):
    """Raised when a git command fails."""
    pass


def run_git(args: list[str], cwd: Path | str) -> str:
    """Executes a git command and returns stdout, raising GitIntegrationError on failure."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=True
        )
        return proc.stdout.strip()
    except subprocess.CalledProcessError as e:
        raise GitIntegrationError(f"git {' '.join(args)} failed (exit {e.returncode}): {e.stderr.strip()}")
    except FileNotFoundError:
        raise GitIntegrationError("git binary not found in PATH")


def check_clean_tree(repo_root: Path | str) -> None:
    """Refuses to run if the working tree has uncommitted tracked or untracked changes."""
    root = Path(repo_root).resolve()
    status = run_git(["status", "--porcelain"], cwd=root)
    if status.strip():
        dirty_files = [line.strip() for line in status.splitlines()
                       if not line.strip().endswith(".aeolus/") and ".aeolus/" not in line]
        if dirty_files:
            raise DirtyTreeError(
                f"Git working tree at {root} is dirty:\n" +
                "\n".join(f"  {f}" for f in dirty_files[:5]) +
                "\nCommit, stash, or clean your working tree before running in git mode."
            )


def ensure_dev_branch(repo_root: Path | str, base_branch: str = "aeolus/dev") -> str:
    """Ensures that the base development branch exists, creating it from current HEAD if needed."""
    root = Path(repo_root).resolve()
    branches = run_git(["branch", "--list", base_branch], cwd=root)
    if not branches.strip():
        # Create branch without switching
        run_git(["branch", base_branch], cwd=root)
    return base_branch


class GitWorktreeManager:
    """Manages an isolated git worktree and branch for a single ticket."""

    def __init__(self, repo_root: Path | str, ticket_id: str, base_branch: str = "aeolus/dev"):
        self.repo_root = Path(repo_root).resolve()
        self.ticket_id = ticket_id.replace(" ", "_")
        self.base_branch = base_branch
        self.branch_name = f"aeolus/ticket/{self.ticket_id}"
        self.worktree_dir = self.repo_root / ".aeolus" / "worktrees" / self.ticket_id

    def create(self) -> Path:
        """Creates branch and worktree."""
        ensure_dev_branch(self.repo_root, self.base_branch)

        # Cleanup any stale previous worktree or branch for this ticket
        self.cleanup(remove_branch=True)

        self.worktree_dir.parent.mkdir(parents=True, exist_ok=True)
        run_git([
            "worktree", "add", "-b", self.branch_name,
            str(self.worktree_dir), self.base_branch
        ], cwd=self.repo_root)

        return self.worktree_dir

    def commit_and_merge(self, message: str) -> None:
        """Commits changes in worktree, merges branch into aeolus/dev, and removes worktree."""
        if not self.worktree_dir.exists():
            return

        # Stage and commit in worktree
        run_git(["add", "-A"], cwd=self.worktree_dir)
        # Check if there are changes to commit
        diff = run_git(["diff", "--cached", "--name-only"], cwd=self.worktree_dir)
        if diff:
            run_git(["commit", "-m", message], cwd=self.worktree_dir)

        # Remove worktree before merge
        self.cleanup(remove_branch=False)

        # Merge ticket branch into base_branch
        current_branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=self.repo_root)
        try:
            if current_branch != self.base_branch:
                run_git(["checkout", self.base_branch], cwd=self.repo_root)
            run_git(["merge", "--no-ff", "-m", f"Merge {self.branch_name} into {self.base_branch}", self.branch_name], cwd=self.repo_root)
            run_git(["branch", "-D", self.branch_name], cwd=self.repo_root)
        finally:
            # Switch back to original branch
            if current_branch and current_branch != self.base_branch:
                run_git(["checkout", current_branch], cwd=self.repo_root)

    def cleanup(self, remove_branch: bool = True) -> None:
        """Safely removes the worktree and optionally deletes the ticket branch."""
        if self.worktree_dir.exists():
            try:
                run_git(["worktree", "remove", "--force", str(self.worktree_dir)], cwd=self.repo_root)
            except Exception:
                shutil.rmtree(self.worktree_dir, ignore_errors=True)
                try:
                    run_git(["worktree", "prune"], cwd=self.repo_root)
                except Exception:
                    pass

        if remove_branch:
            try:
                run_git(["branch", "-D", self.branch_name], cwd=self.repo_root)
            except Exception:
                pass
