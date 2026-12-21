import json
import os
import subprocess
import tempfile
from pathlib import Path


_REPO_ROOT = Path(__file__).resolve().parents[2]
# Absolute so it still resolves when resume-matcher/ is a symlink (cwd's ".." would
# otherwise follow the symlink target's parent, not this repo).
DEFAULT_JOBS_GLOB = str(_REPO_ROOT / "scraper" / "jobs" / "*.md")


def run_embed_match(resume_path: str, jobs_glob: str = DEFAULT_JOBS_GLOB) -> list[dict]:
    resume_matcher_dir = _REPO_ROOT / "resume-matcher"

    temp_fd, temp_path = tempfile.mkstemp(suffix=".jsonl", text=True)
    os.close(temp_fd)

    try:
        subprocess.run(
            [
                os.path.expanduser("~/.venvs/resume-matcher/bin/python"),
                "job_matcher.py",
                "--resume",
                resume_path,
                "--jobs",
                jobs_glob,
                "--mode",
                "embed",
                "--min-strong",
                "0.0",
                "--out",
                temp_path,
            ],
            cwd=str(resume_matcher_dir),
            check=True,
        )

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
        if os.path.exists(temp_path):
            os.remove(temp_path)
