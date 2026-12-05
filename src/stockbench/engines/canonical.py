
import hashlib
import json


def argstr(args):
    return json.dumps(args, ensure_ascii=False, separators=(",", ":"))


def canonical(dataset):
    
    result = set()
    for predicate, entities in dataset.items():
        for terms, intervals in entities.items():
            args = argstr(tuple(x.name for x in terms))
            spans = []
            for v in intervals:
                a, b = int(v.left_value), int(v.right_value)
                lo, ro = bool(v.left_open), bool(v.right_open)
                if a != v.left_value or b != v.right_value or a > b or (a == b and (lo or ro)):
                    raise ValueError((predicate, args, v))
                spans.append((a, lo, b, ro))
            merged = []
            for a, lo, b, ro in sorted(spans):
                if merged and (
                    a < merged[-1][2] or (a == merged[-1][2] and not (lo and merged[-1][3]))
                ):
                    olda, oldlo, oldb, oldro = merged[-1]
                    if b > oldb:
                        merged[-1] = (olda, oldlo, b, ro)
                    elif b == oldb:
                        merged[-1] = (olda, oldlo, b, oldro and ro)
                else:
                    merged.append((a, lo, b, ro))
            result.update((predicate, args, a, b, lo, ro) for a, lo, b, ro in merged)
    return result


def digest(keys):
    packed = json.dumps(sorted(keys), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(packed).hexdigest()
