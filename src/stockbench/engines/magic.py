
from dataclasses import dataclass
from pathlib import Path
import subprocess
import time


@dataclass(frozen=True)
class QueryTarget:
    query_id: str
    predicate: str
    entity: str
    time_start: str
    time_end: str
    window_id: str
    arguments: tuple[str, ...]


def rewrite_program(
    dmt_path: Path, query: QueryTarget, program_lines: list[str]
) -> tuple[list[str], float, float, str]:
    query_atom = f"{query.predicate}({','.join(query.arguments)})"
    input_text = f"query:\n{query_atom}:-\nrules:\n" + "\n".join(program_lines) + "\nInput END!\n"
    started = time.perf_counter()
    process = subprocess.run(
        [str(dmt_path)],
        input=input_text,
        text=True,
        capture_output=True,
        check=True,
    )
    wall_seconds = time.perf_counter() - started
    lines = process.stdout.splitlines()
    try:
        program_start = lines.index("Magic Program: ") + 1
        time_start = lines.index("Time to get magic set:")
    except ValueError as exc:
        raise RuntimeError(f"unexpected DMT output: {process.stdout}") from exc
    rewritten = [line.strip() for line in lines[program_start:time_start] if line.strip()]
    internal_seconds = float(lines[time_start + 1].strip())
    if not rewritten:
        raise RuntimeError("DMT returned an empty magic program")
    return rewritten, wall_seconds, internal_seconds, input_text


def magic_seed(query: QueryTarget) -> str:
    binding = "b" * len(query.arguments)
    predicate = f"magic_{query.predicate}_{binding}"
    return f"{predicate}({','.join(query.arguments)})@(-inf,+inf)"
