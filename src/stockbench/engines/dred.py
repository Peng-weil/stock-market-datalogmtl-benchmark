
import builtins
import sys
import time
from stockbench.backend import check_backend
from stockbench.experiments.io import sha

RETAINED_FILES = {
    "DRED_mtl.py": "29d584cdf5dc560a8e1b118ac80608a8f3068367ba2aa87191e58d50c2675894",
    "count_exp.py": "c5d316d3b9265ecb318cd0b700a3f67085c2ef10b497a846634eb69367655de4",
}


def load_backends(source):
    check_backend()
    for name, expected in RETAINED_FILES.items():
        if sha(source / "code" / name) != expected:
            raise ValueError(f"DRedMTL retained source differs: {name}; see docs/DEPENDENCIES.md")
    
    sys.path.insert(0, str(source / "code"))
    if not hasattr(builtins, "profile"):
        builtins.profile = lambda function: function
    from DRED_mtl import DRED, has_cycle
    from meteor_reasoner.canonical.canonical_representation import CanonicalRepresentation
    from meteor_reasoner.canonical.utils import find_periods
    from meteor_reasoner.materialization.coalesce import coalescing_d
    from meteor_reasoner.materialization.materialize import materialize
    from meteor_reasoner.utils.loader import load_dataset, load_program

    return (
        DRED,
        has_cycle,
        CanonicalRepresentation,
        find_periods,
        coalescing_d,
        materialize,
        load_dataset,
        load_program,
    )


def full_materialisation(fact_lines, program, load_dataset, materialize, max_rounds):
    started = time.perf_counter()
    dataset = load_dataset(fact_lines)
    fixpoint = materialize(dataset, program, mode="seminaive", K=max_rounds)
    elapsed = time.perf_counter() - started
    if not fixpoint:
        raise RuntimeError("MeTeO/R full recomputation did not reach fixpoint")
    return dataset, elapsed


def incremental_update(
    old_facts,
    new_fact_lines,
    old_cr,
    state,
    DRED,
    has_cycle,
    load_dataset,
    program,
):
    new_facts = load_dataset(new_fact_lines)
    from meteor_reasoner.utils.operate_dataset import dataset_difference

    deleted = dataset_difference(old_facts, new_facts)
    inserted = dataset_difference(new_facts, old_facts)
    started = time.perf_counter()
    result = DRED(
        old_facts,
        old_cr,
        deleted,
        inserted,
        state[0],
        state[1],
        state[2],
        state[3],
        state[4],
        state[5],
        do_count=False,
        is_acyclic=not has_cycle(program),
    )
    elapsed = time.perf_counter() - started
    new_extensional, new_cr = result[0], result[1]
    new_state = (result[2], result[4], result[6], result[3], result[5], result[7])
    return new_extensional, new_cr, new_state, deleted, inserted, elapsed
