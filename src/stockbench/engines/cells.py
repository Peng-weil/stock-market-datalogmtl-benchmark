
from functools import cache

from .intervals import Atom


class Compiler:
    def __init__(self):
        self.lines = []

    def emit(self, head, body):
        self.lines.append(head + " :- " + ", ".join(body) + ".")

    @staticmethod
    def generic(name, arity):
        return Atom(name, tuple(f"G{i}" for i in range(arity)))

    @cache
    def shift(self, name, arity, offset):
        
        if offset == 0:
            return name
        alias = f"NBShift_{'P' if offset > 0 else 'M'}{abs(offset)}_{name}"
        source = self.generic(name, arity)
        target = Atom(alias, source.args)
        self.emit(
            target.bind("?t"),
            [source.bind("?u"), f"?t = ?u {'-' if offset > 0 else '+'} {abs(offset)}"],
        )
        return alias

    @cache
    def span(self, name, arity, length):
        
        if length == 1:
            return name
        first = length // 2
        left = self.span(name, arity, first)
        right = self.shift(self.span(name, arity, length - first), arity, first)
        target = self.generic(f"NBSpan_{length}_{name}", arity)
        self.emit(
            target.bind("?t"),
            [Atom(left, target.args).bind("?t"), Atom(right, target.args).bind("?t")],
        )
        return target.name

    def at(self, atom, offset, length=1):
        relation = self.span(atom.name, len(atom.args), length)
        return Atom(self.shift(relation, len(atom.args), offset), atom.args).bind("?t")

    def temporal(self, cond, label):
        args = tuple(dict.fromkeys(x for atom in cond.atoms for x in atom.args))
        target = Atom("NBOp_" + label, args)
        lhs = cond.atoms[0]
        past = cond.op.endswith("minus") or cond.op == "Since"
        sign = -1 if past else 1
        distances = range(2 * cond.lo, 2 * cond.hi + 1)
        if cond.op.startswith("Box"):
            self.emit(
                target.bind("?t"), [self.at(lhs, min(sign * d for d in distances), len(distances))]
            )
        elif cond.op.startswith("Diamond"):
            for dist in distances:
                self.emit(target.bind("?t"), [self.at(lhs, sign * dist)])
        else:
            rhs = cond.atoms[1]
            for dist in distances:
                for odd in (0, 1):
                    
                    
                    low = 0 if odd else 1
                    high = dist if (odd + dist) % 2 else dist - 1
                    offset = low if sign == 1 else -high
                    self.emit(
                        target.bind("?t"),
                        [
                            ("NBGap" if odd else "NBPoint") + "(?t)",
                            self.at(lhs, offset, high - low + 1),
                            self.at(rhs, sign * dist),
                        ],
                    )
        return target.bind("?t")

    def compile(self, program):
        for i, (head, body, _) in enumerate(program):
            atoms = [
                self.temporal(c, f"{i}_{j}") if c.op else c.atoms[0].bind("?t")
                for j, c in enumerate(body)
            ]
            self.emit(head.bind("?t"), atoms)
        return "\n".join(self.lines) + "\n"
