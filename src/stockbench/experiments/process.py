
import os
from pathlib import Path
import resource
import signal
import subprocess
import time
from stockbench.engines.souffle import environment
from .io import event


def family_pss(pid):
    stack = [pid]
    total = 0
    while stack:
        p = stack.pop()
        try:
            children = Path(f"/proc/{p}/task/{p}/children").read_text(encoding="utf-8").split()
            stack.extend(map(int, children))
            with Path(f"/proc/{p}/smaps_rollup").open() as smaps:
                for line in smaps:
                    if line.startswith("Pss:"):
                        total += int(line.split()[1])
                        break
        except (ProcessLookupError, FileNotFoundError):
            continue
    return total


def monitor(command, folder, *, campaign, timeout=1800, cpu=None, runtime=None):
    folder.mkdir(parents=True)
    cpu = min(os.sched_getaffinity(0)) if cpu is None else cpu

    def limits():
        os.sched_setaffinity(0, {cpu})
        resource.setrlimit(resource.RLIMIT_AS, (5 * 1024**3, 5 * 1024**3))

    event(campaign, "command_start", command=command, folder=str(folder), timeout_s=timeout)
    peak = samples = 0
    expired = False
    with (folder / "engine.log").open("w") as log:
        started = time.monotonic()
        child = subprocess.Popen(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=environment(runtime),
            cwd=folder,
            preexec_fn=limits,
            start_new_session=True,
        )
        while child.poll() is None:
            if time.monotonic() - started > timeout:
                
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
                expired = True
                break
            peak = max(peak, family_pss(child.pid))
            samples += 1
            try:
                child.wait(timeout=0.020)
            except subprocess.TimeoutExpired:
                pass
        seconds = time.monotonic() - started
    result = {
        "status": "timeout" if expired else "ok" if child.returncode == 0 else "execution_error",
        "exit": child.returncode,
        "seconds": seconds,
        "peak_pss_mib": peak / 1024,
        "samples": samples,
        "cpu": cpu,
        "command": command,
    }
    event(campaign, "command_end", **result)
    return result
