
from decimal import Decimal, localcontext
from fractions import Fraction

GUARDS = {
    "RelativeReturn": ("-0.02", "0.02"),
    "SectorReturn": ("-0.02", "0.02"),
    "WindowReturn": ("-0.05", "0", "0.03"),
    "WindowVolatility": ("0.03",),
    "MaxDrawdown": ("0.10",),
    "VolumeRatio20": ("1",),
}
MA_UP = "MA5AboveMA20"
MA_DOWN = "MA5BelowMA20"


def decimal_value(value, *, precision=32, square_root=False):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = precision
        result = Decimal(value.numerator) / Decimal(value.denominator)
        return result.sqrt() if square_root else result


def guarded_text(predicate, candidate, value, *, square_root=False):
    """Preserve display precision unless decimal round-tripping changes a threshold decision."""
    value = Fraction(value)
    targets = [Fraction(t) for t in GUARDS[predicate]]
    bounds = [t * t if square_root else t for t in targets]
    expected = [(value > t) - (value < t) for t in bounds]
    precision = 32
    while True:
        shown = Fraction(candidate)
        if [(shown > t) - (shown < t) for t in targets] == expected:
            return candidate
        candidate = str(decimal_value(value, precision=precision, square_root=square_root))
        precision *= 2
