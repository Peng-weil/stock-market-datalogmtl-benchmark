
from collections import defaultdict
import csv
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import NullFormatter
import numpy as np

METHODS = ("meteor", "nemo", "souffle", "compiled")
LABELS = ("MeTeoR", "Nemo", "Soufflé interpreted", "Soufflé compiled")
COLOURS = ("#202020", "#32628a", "#8b4a36", "#707070")
STYLES = ("-", "--", "-.", ":")
MARKERS = ("o", "s", "^", "D")
QUERY_NAMES = {"full": "MeTeoR materialisation", "magic": "Magic Sets", "postgresql": "PostgreSQL"}
GROUPS = ("basic", "multihop", "deep", "cross", "drawdown", "reachability")
NAMES = {
    "basic": "Basic",
    "multihop": "MultiHop",
    "deep": "Deep",
    "cross": "Golden-cross continuation",
    "drawdown": "Drawdown recovery",
    "tree": "Temporal reachability",
    "reachability": "Temporal reachability",
}
GROUP_STYLES = {
    "basic": {"color": COLOURS[0], "linestyle": "-"},
    "multihop": {"color": COLOURS[1], "linestyle": "--"},
    "deep": {"color": COLOURS[2], "linestyle": "-."},
    "cross": {"color": COLOURS[0], "linestyle": ":"},
    "drawdown": {"color": COLOURS[1], "linestyle": (0, (5, 1))},
    "reachability": {"color": COLOURS[2], "linestyle": (0, (3, 1, 1, 1))},
}


def rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def configure():
    plt.rcParams.update(
        {
            "font.family": "STIXGeneral",
            "mathtext.fontset": "stix",
            "font.size": 9,
            "axes.labelsize": 9,
            "axes.titlesize": 9,
            "xtick.labelsize": 8.5,
            "ytick.labelsize": 8.5,
            "legend.fontsize": 8,
            "axes.linewidth": 0.65,
            "lines.linewidth": 1.2,
            "lines.markersize": 4,
            "xtick.major.width": 0.6,
            "ytick.major.width": 0.6,
            "xtick.direction": "out",
            "ytick.direction": "out",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "svg.fonttype": "none",
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "savefig.facecolor": "white",
            "axes.axisbelow": True,
            "svg.hashsalt": "stockbench-section6-20261203",
        }
    )


def finish(fig, out, name):
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    
    for axis in fig.axes:
        for line in axis.lines:
            if line.get_transform() != axis.transData:
                continue
            for values, limits in (
                (line.get_xdata(), axis.get_xlim()),
                (line.get_ydata(), axis.get_ylim()),
            ):
                finite = np.asarray(values, dtype=float)
                finite = finite[np.isfinite(finite)]
                tolerance = 1e-8 * max(1, *(abs(value) for value in limits))
                if len(finite) and (
                    finite.min() < limits[0] - tolerance or finite.max() > limits[1] + tolerance
                ):
                    raise ValueError(f"{name}: a plotted value lies outside the visible limits")
    texts = []
    for ax in fig.axes:
        texts.extend([ax.title, ax.xaxis.label, ax.yaxis.label])
        for axis in (ax.xaxis, ax.yaxis):
            lo, hi = sorted(axis.get_view_interval())
            for tick in axis.get_major_ticks() + axis.get_minor_ticks():
                if lo <= tick.get_loc() <= hi:
                    texts.extend([tick.label1, tick.label2])
    texts.extend(fig.legends)
    for item in texts:
        if not item.get_visible() or (hasattr(item, "get_text") and not item.get_text()):
            continue
        box = item.get_window_extent(renderer)
        if box.x0 < -1 or box.y0 < -1 or box.x1 > fig.bbox.x1 + 1 or box.y1 > fig.bbox.y1 + 1:
            raise ValueError(("图中文字超出画布", name, str(item)))
    for ext in ("pdf", "svg", "png"):
        metadata = (
            {"Creator": "Matplotlib", "CreationDate": None, "ModDate": None}
            if ext == "pdf"
            else ({"Date": None} if ext == "svg" else None)
        )
        fig.savefig(out / "figures" / f"{name}.{ext}", dpi=300, metadata=metadata)
    plt.close(fig)


def ecdf(ax, values, label, style):
    x = np.sort(np.asarray(values, dtype=float))
    y = np.arange(1, len(x) + 1) / len(x)
    ax.step(x, y, where="post", label=label, **style)
    ax.set_ylim(0, 1.025)
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1])


def query_cumulative(data, output):
    fig, axes = plt.subplots(1, 2, figsize=(162 / 25.4, 2.8), layout="constrained")
    for column, count in enumerate((12, 192)):
        for index, strategy in enumerate(QUERY_NAMES):
            selected = [
                r
                for r in rows(data / "query-cumulative.csv")
                if r["strategy"] == strategy and int(r["position"]) <= count
            ]
            x = [int(r["position"]) for r in selected]
            axes[column].plot(
                x,
                [float(r["first_median_s"]) for r in selected],
                color=COLOURS[index],
                linestyle=STYLES[index],
                marker=MARKERS[index],
                markevery=max(1, count // 8),
                label=QUERY_NAMES[strategy],
            )
            axes[column].fill_between(
                x,
                [float(r["first_min_s"]) for r in selected],
                [float(r["first_max_s"]) for r in selected],
                color=COLOURS[index],
                alpha=0.10,
                linewidth=0,
            )
        axes[column].set(
            xlabel="Queries answered",
            ylabel="Cumulative time (s)",
            title=f"({chr(97 + column)}) First {count} queries",
            xlim=(1, count),
            ylim=(0, None),
        )
        axes[column].set_xticks([1, 4, 8, 12] if count == 12 else [1, 48, 96, 144, 192])
        axes[column].grid(axis="y", color=".88", linewidth=0.4)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncol=3, frameon=False)
    finish(fig, output, "query-cumulative")


def materialisation(data, output, recursive=False):
    values = {(r["case"], r["method"]): r for r in rows(data / "materialisation.csv")}
    fig, axes = plt.subplots(
        2,
        3,
        figsize=(162 / 25.4, (80 if recursive else 100) / 25.4),
        sharex="col",
        sharey=False if recursive else "row",
    )
    fig.subplots_adjust(
        left=0.095,
        right=0.985,
        bottom=0.24 if recursive else 0.21,
        top=0.90 if recursive else 0.92,
        wspace=0.36 if recursive else 0.21,
        hspace=0.22 if recursive else 0.19,
    )
    columns = ("cross", "drawdown", "tree") if recursive else ("1Y", "3Y", "5Y")
    for column, name in enumerate(columns):
        for index, method in enumerate(METHODS):
            points = (
                [values[f"recursive_{h.lower()}_28_{name}", method] for h in ("1Y", "3Y", "5Y")]
                if recursive
                else [values[f"layered_{name.lower()}_{n}_deep", method] for n in (7, 14, 28)]
            )
            x = [int(r["steps"]) for r in points] if recursive else [7, 14, 28]
            for row, field in enumerate(("seconds", "peak_pss_mib")):
                central = [float(r[field + "_median"]) for r in points]
                errors = [
                    [v - float(r[field + "_q1"]) for v, r in zip(central, points)],
                    [float(r[field + "_q3"]) - v for v, r in zip(central, points)],
                ]
                axes[row, column].errorbar(
                    x,
                    central,
                    yerr=errors,
                    color=COLOURS[index],
                    linestyle=STYLES[index],
                    marker=MARKERS[index],
                    markerfacecolor="white",
                    capsize=2,
                    label=LABELS[index],
                )
                axes[row, column].grid(axis="y", color="#d8d8d8", linewidth=0.4)
            axes[1, column].set_xticks(x)
        axes[0, column].set_title(
            NAMES[name] if recursive else name, fontsize=8.5 if recursive else 9
        )
        axes[0, column].set_yscale("log")
        axes[0, column].yaxis.set_minor_formatter(NullFormatter())
        axes[1, column].set_xlabel("Evaluation steps" if recursive else "Stocks")
    for axis in axes[1]:
        axis.set_ylim(bottom=0)
    axes[0, 0].set_ylabel("Elapsed time (s)")
    axes[1, 0].set_ylabel("Peak PSS (MiB)")
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        ncol=2,
        loc="lower center",
        bbox_to_anchor=(0.53, 0.005 if recursive else 0.015),
        frameon=False,
        columnspacing=2.0,
    )
    finish(fig, output, "recursive-horizon-costs" if recursive else "materialisation-horizon-scale")


def window_maintenance(data, output):
    paired = rows(data / "window-paired.csv")
    fig, axes = plt.subplots(1, 2, figsize=(162 / 25.4, 3.0), sharex=True, layout="constrained")
    for column, groups in enumerate((GROUPS[:3], GROUPS[3:])):
        for group in groups:
            ecdf(
                axes[column],
                [float(r["ratio"]) for r in paired if r["group"] == group],
                NAMES[group],
                GROUP_STYLES[group],
            )
        axes[column].set(
            xscale="log",
            xlabel="Maintenance / recomputation time",
            ylabel="Proportion of updates",
            title=("(a) Layered programs", "(b) Recursive programs")[column],
        )
        axes[column].axvline(1, color=".6", linestyle=":", linewidth=0.8, zorder=0)
        axes[column].grid(axis="y", color=".88", linewidth=0.4)
    left, labels_left = axes[0].get_legend_handles_labels()
    right, labels_right = axes[1].get_legend_handles_labels()
    handles, labels = left + right, labels_left + labels_right
    order = (0, 3, 1, 4, 2, 5)
    fig.legend(
        [handles[i] for i in order],
        [labels[i] for i in order],
        loc="outside lower center",
        ncol=3,
        frameon=False,
    )
    finish(fig, output, "window-maintenance")


def query_latency(data, output):
    measured = defaultdict(list)
    for row in rows(data / "query-responses.csv"):
        measured[row["pass"], row["strategy"], int(row["position"])].append(int(row["request_ns"]))
    if len(measured) != 2 * 3 * 192 or any(len(x) != 3 for x in measured.values()):
        raise ValueError("Expected three actual request timers per query, strategy and pass")
    fig, axes = plt.subplots(
        1, 2, figsize=(162 / 25.4, 60 / 25.4), sharex=True, layout="constrained"
    )
    for column, phase in enumerate(("first", "replay")):
        for index, strategy in enumerate(QUERY_NAMES):
            values = [
                median(measured[phase, strategy, position]) / 1e6 for position in range(1, 193)
            ]
            ecdf(
                axes[column],
                values,
                QUERY_NAMES[strategy],
                {"color": COLOURS[index], "linestyle": STYLES[index]},
            )
        axes[column].set(
            xscale="log",
            xlabel="Per-request time (ms)",
            ylabel="Proportion of queries",
            title=("(a) First pass", "(b) Same-session replay")[column],
        )
        axes[column].grid(axis="y", color=".88", linewidth=0.4)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncol=3, frameon=False)
    finish(fig, output, "query-request-latency")


def window_changes(data, output):
    points = rows(data / "window-output-points.csv")
    if len(points) != 21912:
        raise ValueError("Expected all 21,912 distinct updates")
    fig, ax = plt.subplots(figsize=(162 / 25.4, 58 / 25.4), layout="constrained")
    for group in GROUPS:
        ecdf(
            ax,
            [int(r["changes"]) for r in points if r["group"] == group],
            NAMES[group],
            GROUP_STYLES[group],
        )
    ax.set_xscale("symlog", linthresh=1, linscale=1)
    ax.set(
        xlim=(0, None), xlabel="Removed + added output intervals", ylabel="Proportion of updates"
    )
    ax.grid(axis="y", color=".88", linewidth=0.4)
    handles, labels = ax.get_legend_handles_labels()
    order = (0, 3, 1, 4, 2, 5)
    fig.legend(
        [handles[i] for i in order],
        [labels[i] for i in order],
        loc="outside lower center",
        ncol=3,
        frameon=False,
    )
    finish(fig, output, "window-output-changes")


def draw(number, assets, output):
    configure()
    data = assets / "data"
    (output / "figures").mkdir(parents=True, exist_ok=True)
    tasks = {
        3: query_cumulative,
        4: materialisation,
        5: window_maintenance,
        6: query_latency,
        7: lambda d, o: materialisation(d, o, recursive=True),
        8: window_changes,
    }
    tasks[number](data, output)
