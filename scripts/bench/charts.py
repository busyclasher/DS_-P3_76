"""B-15: charts for the findings, drawn from the result CSVs.

Run: python -m scripts.bench.charts   (writes PNGs to docs/benchmarks/charts/)
PostgreSQL is always blue and MongoDB always orange. Every bar is labelled with its variant
and value, so colour is never the only way to tell series apart.
"""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from .common import CHARTS, RESULTS

WORD_FONTS = Path("/Applications/Microsoft Word.app/Contents/Resources/DFonts")
if (WORD_FONTS / "Calibri.ttf").exists():
    for f in ("Calibri.ttf", "Calibrib.ttf"):
        font_manager.fontManager.addfont(str(WORD_FONTS / f))
    plt.rcParams["font.family"] = "Calibri"
plt.rcParams.update({"font.size": 9, "axes.edgecolor": "#bdbbb5", "axes.labelcolor": "#1f1f1f",
                     "xtick.color": "#55534e", "ytick.color": "#1f1f1f"})
COLOR = {"PostgreSQL": "#2a78d6", "MongoDB": "#eb6834"}
# Application-level charts cover both databases, so they use their own validated pair.
APP_PRIMARY, APP_SECONDARY = "#4a3aa7", "#1baf7a"
INK, MUTED, GRID = "#1f1f1f", "#55534e", "#e6e5e1"
SIZE_ORDER = ["1M", "5M", "20M", "full"]


from matplotlib.ticker import FixedLocator, FuncFormatter, LogLocator, NullFormatter


def ms_label(v, _=None):
    """Plain tick labels: Calibri has no superscript digits for matplotlib's 10^n labels."""
    if v >= 1000:
        return f"{v / 1000:g} s"
    return f"{v:g} ms"


def log_ms(ax, axis="x"):
    """Label a log-scale axis in plain milliseconds and seconds."""
    target = ax.xaxis if axis == "x" else ax.yaxis
    target.set_major_locator(LogLocator(base=10))
    target.set_major_formatter(FuncFormatter(ms_label))
    target.set_minor_formatter(NullFormatter())


def log_seconds(ax):
    """Label a log-scale y axis in seconds."""
    ax.yaxis.set_major_locator(LogLocator(base=10))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g} s"))
    ax.yaxis.set_minor_formatter(NullFormatter())


def readings_axis(ax, sizes):
    """Tick the x axis at the dataset sizes, labelled in millions of readings."""
    ax.xaxis.set_major_locator(FixedLocator(sizes))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1e6:.0f}M"))
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.xaxis.set_minor_locator(FixedLocator([]))


def end_labels(ax, items, gap=1.7):
    """Write line-end labels, pushing apart any closer than `gap` times each other on a log axis."""
    placed = []
    for x, y, text in sorted(items, key=lambda i: i[1]):
        if placed and y < placed[-1] * gap:
            y = placed[-1] * gap
        placed.append(y)
        ax.text(x * 1.15, y, text, va="center", fontsize=8, color=INK)


def read(name):
    """Rows of a result CSV, or an empty list if it has not been produced."""
    path = RESULTS / f"{name}.csv"
    return list(csv.DictReader(path.open())) if path.exists() else []


def num(value):
    """The value as a float, or None when blank or not a number."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def style(ax, xlabel=None, log=False):
    """Apply the shared chart style: no top or right spine, light vertical grid, optional log x axis."""
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.grid(axis="x", color=GRID, lw=.7, zorder=0)
    ax.set_axisbelow(True)
    if log:
        ax.set_xscale("log")
        log_ms(ax, "x")       # set_xscale resets the tick labels, so apply the plain ones again
    if xlabel:
        ax.set_xlabel(xlabel)


def barh(ax, labels, values, databases, fmt="{:,.1f} ms", log=True, notes=None):
    """Horizontal bars coloured by engine with value labels; a missing value is shown as a timeout."""
    ys = range(len(labels))[::-1]
    for y, v, db in zip(ys, values, databases):
        if v is None:
            ax.text(1, y, "over the 120 s limit", va="center", fontsize=8, color=MUTED, style="italic")
            continue
        ax.barh(y, v, color=COLOR[db], height=.62, zorder=2)
        ax.text(v * (1.12 if log else 1.01), y, fmt.format(v), va="center", fontsize=8, color=INK)
    ax.set_yticks(list(ys), labels)
    ax.tick_params(axis="y", length=0)
    present = [v for v in values if v]
    if log and present:
        ax.set_xlim(min(present) / 2, max(present) * 12)
        ax.set_xscale("log")
        log_ms(ax, "x")


def legend(ax, loc="lower right"):
    """Legend with one swatch per engine."""
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=COLOR[k], label=k) for k in COLOR], frameon=False, loc=loc, fontsize=8)


def save(fig, name):
    """Save the figure as a PNG in the charts folder and close it."""
    CHARTS.mkdir(parents=True, exist_ok=True)
    fig.savefig(CHARTS / f"{name}.png", dpi=200, bbox_inches="tight", pad_inches=.05)
    plt.close(fig)


def history():
    """B-06: one car park's 30-day history against dataset size, with and without the index."""
    rows = [r for r in read("B-06-history") if r["case"] == "1 car park, 30 days"]
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    labels, sizes = [], set()
    for db in ("PostgreSQL", "MongoDB"):
        for index, line in (("yes", "-"), ("forced off", ":")):
            pts = sorted(((int(r["readings"]), num(r["p50_ms"])) for r in rows
                          if r["database"] == db and r["index"] == index and num(r["p50_ms"])), key=lambda p: p[0])
            if pts:
                ax.plot(*zip(*pts), line, color=COLOR[db], lw=2, marker="o", ms=5)
                labels.append((pts[-1][0], pts[-1][1], f"{db}, index {index}"))
                sizes.update(p[0] for p in pts)
    ax.set_xscale("log")
    ax.set_yscale("log")
    end_labels(ax, labels)
    readings_axis(ax, sorted(sizes))
    log_ms(ax, "y")
    ax.set_xlabel("Readings in the dataset (log scale)")
    ax.set_ylabel("Median time (log scale)")
    ax.grid(color=GRID, lw=.7)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.set_title("History for 1 car park over 30 days: an index keeps the time flat as data grows", fontsize=10, loc="left", color=INK)
    ax.set_xlim(right=ax.get_xlim()[1] * 6)
    save(fig, "B-06-history-scaling")


def latest_size(rows):
    """The largest dataset size present in the rows."""
    sizes = [s for s in SIZE_ORDER if any(r["size"] == s for r in rows)]
    return sizes[-1] if sizes else None


def aggregation():
    """B-07: the weekday and hour profile over 365 days for each engine and variant."""
    rows = read("B-07-aggregation")
    size = latest_size(rows)
    case = [r for r in rows if r["size"] == size and r["case"] == "20 car parks, 365 days"]
    if not case:
        return
    fig, ax = plt.subplots(figsize=(6.4, 2.6))
    labels = [f'{r["database"]}: {r["variant"]}' + ("" if r["index"] == "yes" else " (index off)") for r in case]
    barh(ax, labels, [num(r["p50_ms"]) for r in case], [r["database"] for r in case])
    style(ax, "Median time (log scale)", log=True)
    legend(ax)
    ax.set_title(f"Weekday and hour profile, 20 car parks over 365 days ({size} dataset)", fontsize=10, loc="left", color=INK)
    save(fig, "B-07-aggregation")


def precompute():
    """B-07: time to build or refresh the precomputed profiles against dataset size."""
    rows = read("B-07-precompute")
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(6.4, 3.0))
    labels = []
    series = (("postgres_matview_create_s", "PostgreSQL materialized view, full build", "PostgreSQL", "-"),
              ("postgres_refresh_concurrently_s", "PostgreSQL REFRESH CONCURRENTLY", "PostgreSQL", ":"),
              ("mongo_summary_rebuild_s", "MongoDB summaries, full rebuild (app)", "MongoDB", "-"))
    for key, label, db, line in series:
        pts = sorted((int(r["readings"]), num(r[key])) for r in rows)
        ax.plot(*zip(*pts), line, color=COLOR[db], lw=2, marker="o", ms=5)
        labels.append((pts[-1][0], pts[-1][1], label))
    ax.set_xscale("log")
    ax.set_yscale("log")
    end_labels(ax, labels)
    readings_axis(ax, sorted(int(r["readings"]) for r in rows))
    log_seconds(ax)
    ax.set_xlabel("Readings in the dataset (log scale)")
    ax.set_ylabel("Seconds (log scale)")
    ax.grid(color=GRID, lw=.7)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.set_xlim(right=ax.get_xlim()[1] * 9)
    ax.set_title("Cost of keeping the precomputed hourly averages", fontsize=10, loc="left", color=INK)
    save(fig, "B-07-precompute")


def latest():
    """B-08: latest reading for 70 car parks, each engine and variant."""
    rows = read("B-08-latest")
    size = latest_size(rows)
    case = [r for r in rows if r["size"] == size and r["index"] == "yes" and r["case"].startswith("70")]
    if not case:
        return
    fig, ax = plt.subplots(figsize=(6.4, 0.45 * len(case) + 0.6))
    barh(ax, [f'{r["database"]}: {r["variant"]}' for r in case], [num(r["p50_ms"]) for r in case], [r["database"] for r in case])
    style(ax, "Median time (log scale)", log=True)
    legend(ax)
    ax.set_title(f"Latest reading for 70 car parks ({size} dataset, indexed)", fontsize=10, loc="left", color=INK)
    save(fig, "B-08-latest")


def writes():
    """B-10: rows written per second for one live poll."""
    rows = [r for r in read("B-10-writes") if r["test"].startswith("30 batches")]
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(6.4, 2.8))
    labels = [f'{r["database"]}: {r["method"]}, index {r["index"]}' for r in rows]
    barh(ax, labels, [num(r["rows_per_second"]) for r in rows], [r["database"] for r in rows], fmt="{:,.0f} rows/s", log=False)
    style(ax, "Readings written per second (median batch of 2,000)")
    legend(ax)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.set_xlim(0, max(num(r["rows_per_second"]) for r in rows) * 1.3)
    ax.set_title("Write speed for one live poll of 2,000 readings", fontsize=10, loc="left", color=INK)
    save(fig, "B-10-writes")


def storage():
    """B-11 and B-12: bytes per reading in each engine."""
    rows = read("B-11-storage")
    structures = read("B-12-structures")
    size = latest_size(rows)
    s = next((r for r in rows if r["size"] == size), None)
    ts = next((r for r in structures if r["size"] == size and r["structure"].startswith("native")), None)
    if not s:
        return
    readings = int(s["readings"])
    labels = ["PostgreSQL: table and primary key", "MongoDB: collection and indexes"]
    values = [num(s["postgres_bytes_per_reading"]), num(s["mongo_bytes_per_reading"])]
    dbs = ["PostgreSQL", "MongoDB"]
    if ts:
        labels.append("MongoDB: native time-series collection")
        values.append(num(ts["mb"]) * 2**20 / readings)
        dbs.append("MongoDB")
    fig, ax = plt.subplots(figsize=(6.4, 1.9))
    barh(ax, labels, values, dbs, fmt="{:,.1f} bytes", log=False)
    style(ax, f"Bytes on disk per reading ({size} dataset)")
    legend(ax)
    ax.set_xlim(0, max(values) * 1.3)
    ax.set_title("Storage per reading, including indexes", fontsize=10, loc="left", color=INK)
    save(fig, "B-11-storage")


def timeseries():
    """B-12: every car park over one day, each engine and storage layout."""
    rows = read("B-12-timeseries")
    size = latest_size(rows)
    case = [r for r in rows if r["size"] == size and r["case"] == "all car parks, 1 day"]
    if not case:
        return
    fig, ax = plt.subplots(figsize=(6.4, 2.6))
    barh(ax, [f'{r["database"]}: {r["variant"]}' for r in case], [num(r["p50_ms"]) for r in case], [r["database"] for r in case])
    style(ax, "Median time (log scale)", log=True)
    legend(ax)
    ax.set_title(f"All car parks over one day ({size} dataset)", fontsize=10, loc="left", color=INK)
    save(fig, "B-12-timeseries")


def api_latency():
    """B-13: 95th percentile latency of search and the history chart for each window."""
    rows = read("B-13-api")
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(6.4, 2.4))
    windows = ["30", "90", "365"]
    search = [max(num(r["p95_ms"]) for r in rows if r["endpoint"] == "/api/search" and r["history_days"] == w) for w in windows]
    chart = [next(num(r["p95_ms"]) for r in rows if r["endpoint"] != "/api/search" and r["history_days"] == w) for w in windows]
    xs = range(len(windows))
    w = .36
    for i, (vals, label, color) in enumerate(((search, "Search, slowest destination", APP_PRIMARY), (chart, "History chart", APP_SECONDARY))):
        bars = ax.bar([x + (i - .5) * w for x in xs], vals, w * .95, color=color, label=label, zorder=2)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 15, f"{v:,.0f} ms", ha="center", fontsize=8, color=INK)
    ax.axhline(1000, color="#8a8984", lw=.9)
    ax.text(len(windows) - .5, 1010, "one-second target", ha="right", va="bottom", fontsize=8, color=MUTED, style="italic")
    ax.set_xticks(list(xs), [f"{w} days" for w in windows])
    ax.set_ylabel("95th percentile, ms")
    ax.set_ylim(0, max(1100, max(search + chart) * 1.25))
    ax.grid(axis="y", color=GRID, lw=.7)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    ax.set_title("End-to-end API latency by history window", fontsize=10, loc="left", color=INK)
    save(fig, "B-13-api")


def concurrency():
    """B-14: throughput and latency against concurrent users, idle and while writing."""
    rows = read("B-14-concurrency")
    if not rows:
        return
    fig, (left, right) = plt.subplots(1, 2, figsize=(6.4, 2.6))
    for mode, line in (("idle", "-"), ("while writing", ":")):
        pts = [(int(r["users"]), num(r["requests_per_second"]), num(r["p95_ms"])) for r in rows if r["mode"] == mode]
        users, rps, p95 = zip(*sorted(pts))
        left.plot(users, rps, line, color=APP_PRIMARY, lw=2, marker="o", ms=4, label=mode)
        right.plot(users, p95, line, color=APP_PRIMARY, lw=2, marker="o", ms=4, label=mode)
    for ax, title, ylabel in ((left, "Throughput", "Requests per second"), (right, "Latency", "95th percentile, ms")):
        ax.set_title(title, fontsize=10, loc="left", color=INK)
        ax.set_xlabel("Concurrent users")
        ax.set_ylabel(ylabel)
        ax.set_xticks([1, 5, 10, 20])
        ax.grid(color=GRID, lw=.7)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.set_ylim(bottom=0)
    left.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    save(fig, "B-14-concurrency")


def main():
    """Draw every chart whose results exist."""
    for chart in (history, aggregation, precompute, latest, writes, storage, timeseries, api_latency, concurrency):
        chart()
    print("charts written:", ", ".join(sorted(p.name for p in CHARTS.glob("*.png"))))


if __name__ == "__main__":
    main()
