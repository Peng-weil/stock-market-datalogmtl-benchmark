
import argparse
import ast
import json
from pathlib import Path
import shlex
from stockbench.engines.souffle import adapt
from .io import event, save, sha
from .process import monitor


def compiler_flags(runtime):
    usr = Path(runtime)
    
    tree = ast.parse((usr / "bin/souffle-compile.py").read_text(encoding="utf-8"))
    node = next(
        n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "JSON_DATA_TEXT"
    )
    cfg = json.loads(ast.literal_eval(node.value))
    flags = []
    for field in ("definitions", "compile_options", "std_flag", "cxx_flags", "release_cxx_flags"):
        flags.extend(shlex.split(cfg[field]))
    link = []
    for arg in shlex.split(cfg["link_options"]):
        if not arg.startswith("/"):
            link.append(arg)
        else:
            packaged = usr / "lib/x86_64-linux-gnu" / Path(arg).name
            link.append(str(packaged) if packaged.exists() else arg)
    return [cfg["compiler"], *flags, "-I" + str(usr / "include")], link


def compile_program(source, folder, *, executable, runtime, campaign):
    folder.mkdir(parents=True)
    work = folder / "input"
    work.mkdir()
    adapt(source, work)
    program = work / "program.dl"
    cpp, binary = folder / "program.cpp", folder / "program"
    prefix, link = compiler_flags(runtime)
    commands = [
        ("generate", [str(executable), "-j", "1", "-g", str(cpp), str(program)]),
        ("cxx", [*prefix, "-o", str(binary), str(cpp), *link]),
    ]
    total = peak = 0.0
    phases = {}
    event(campaign, "compile_start", program_sha256=sha(program))
    for phase, command in commands:
        result = monitor(
            command,
            folder / phase,
            campaign=campaign,
            timeout=max(0.01, 300 - total),
            runtime=runtime,
        )
        phases[phase] = result
        total += result["seconds"]
        peak = max(peak, result["peak_pss_mib"])
        if result["status"] != "ok":
            save(folder / "result.json", {"status": result["status"], "phases": phases})
            raise RuntimeError(f"Soufflé {phase} failed; see {folder / phase / 'engine.log'}")
    binary.with_suffix(".sha256").write_text(sha(program) + "\n")
    result = {
        "status": "ok",
        "seconds": total,
        "peak_pss_mib": peak,
        "program_sha256": sha(program),
        "binary_sha256": sha(binary),
        "phases": phases,
    }
    save(folder / "result.json", result)
    event(campaign, "compile_end", **result)
    return binary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--souffle", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    compile_program(
        args.input.resolve(),
        out / "build",
        executable=args.souffle.resolve(),
        runtime=args.runtime.resolve(),
        campaign=out,
    )


if __name__ == "__main__":
    main()
