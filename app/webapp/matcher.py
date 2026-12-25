import glob
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import jobstore


_REPO_ROOT = Path(__file__).resolve().parents[2]
# Absolute so it still resolves when resume-matcher/ is a symlink (cwd's ".." would
# otherwise follow the symlink target's parent, not this repo).
DEFAULT_JOBS_GLOB = str(_REPO_ROOT / "scraper" / "jobs" / "*.md")


REMOTE_JOBS_GLOB = "db://jobs/*.md"


def run_embed_match(
    resume_path: str,
    jobs_glob: str | None = None,
    job_files: list[str] | None = None,
    on_progress=None,
    env: dict | None = None,
) -> list[dict]:
    """Score job_files (or everything matching jobs_glob) against one resume.
    on_progress(done, total) is called after each listing. env is the matcher's environment."""
    if jobs_glob is None:
        jobs_glob = REMOTE_JOBS_GLOB if jobstore.is_remote() else DEFAULT_JOBS_GLOB
    resume_matcher_dir = _REPO_ROOT / "resume-matcher"

    temp_fd, temp_path = tempfile.mkstemp(suffix=".jsonl", text=True)
    os.close(temp_fd)

    listing = None
    jobs_args = ["--jobs", jobs_glob]
    min_score = "0.0"
    try:
        if job_files is not None:
            # A list file: the command line would not hold thousands of paths.
            handle, listing = tempfile.mkstemp(suffix=".txt", text=True)
            with os.fdopen(handle, "w") as f:
                f.writelines(glob.escape(p) + "\n" for p in job_files)
            jobs_args = ["--jobs-file", listing]
            min_score = "-1"  # every listing gets a row, or it is scored again
        command = [
            os.path.expanduser("~/.venvs/resume-matcher/bin/python"),
            "job_matcher.py",
            "--resume",
            resume_path,
            *jobs_args,
            "--mode",
            "embed",
            "--min-strong",
            min_score,
            "--out",
            temp_path,
        ]
        # stdout=2 keeps the caller's stdout clean (the CLI prints JSON)
        if on_progress is None:
            subprocess.run(command, cwd=str(resume_matcher_dir), check=True, stdout=2, env=env)
        else:
            _run_reporting(command + ["--progress"], resume_matcher_dir, on_progress, env)

        results = []
        with open(temp_path, "r") as f:
            for line in f:
                if line.strip():
                    entry = json.loads(line)
                    results.append({
                        "job_file": entry["job_file"],
                        "score": entry["probs"]["similarity"],
                    })

        return results
    finally:
        for path in (temp_path, listing):
            if path and os.path.exists(path):
                os.remove(path)


def _run_reporting(command: list[str], cwd: Path, on_progress, env=None) -> None:
    with subprocess.Popen(
        command, cwd=str(cwd), stdout=2, stderr=subprocess.PIPE, text=True, env=env
    ) as process:
        try:
            for line in process.stderr:
                found = re.fullmatch(r"embedded (\d+)/(\d+)\n", line)
                if found:
                    on_progress(int(found[1]), int(found[2]))
                else:
                    print(line, end="", file=sys.stderr, flush=True)
        except BaseException:
            process.kill()  # or leaving the block waits for the whole batch
            raise
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)
