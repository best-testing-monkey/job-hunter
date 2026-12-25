"""Is there room to score listings while the scraper is still running?

JOBHUNTER_PARALLEL=off never overlaps them. JOBHUNTER_PARALLEL_MIN_GB sets the
memory that must be free before a scoring batch starts.

The load average is deliberately not asked: on Android it stays around twice the
number of cores while the CPU is idle.
"""

import os
from pathlib import Path

MEMINFO = Path("/proc/meminfo")
MIN_CORES = 4
MIN_FREE_GB = 3.0


def cores() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # not on Linux
        return os.cpu_count() or 1


def free_gb() -> float | None:
    """Memory a new process can get without swapping; None if it cannot be read."""
    try:
        for line in MEMINFO.read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 ** 2
    except (OSError, ValueError, IndexError):
        pass
    return None


def fits() -> tuple[bool, str]:
    """(may a scoring batch start beside the scraper, why not)."""
    if os.environ.get("JOBHUNTER_PARALLEL", "auto").strip().lower() == "off":
        return False, "switched off by JOBHUNTER_PARALLEL"
    count = cores()
    if count < MIN_CORES:
        return False, f"only {count} CPU core(s)"
    try:
        needed = float(os.environ.get("JOBHUNTER_PARALLEL_MIN_GB") or MIN_FREE_GB)
    except ValueError:
        needed = MIN_FREE_GB
    free = free_gb()
    if free is None:
        return False, "free memory cannot be read"
    if free < needed:
        return False, f"only {free:.1f} GB memory free, {needed:g} GB needed"
    return True, ""


def matcher_env() -> dict:
    """Environment for a matcher beside the scraper: leave it two cores."""
    return {**os.environ, "OMP_NUM_THREADS": str(max(cores() - 2, 1))}
