"""Generate the pixel-art hero illustration: an HDB open-air car park seen from above.

Writes app/static/pixel-scene.svg. Run from the repository root:

    python scripts/generate_pixel_scene.py

Standalone: imports nothing from the application and touches no database. Output is
deterministic (fixed seed), so running it twice gives a byte-identical file.

How it works: the scene is painted onto a 192x96 grid of colours, layer by layer. The grid is
then cut into rectangles and written as one SVG <path> per colour. Moving parts (the reversing
car) and the blinking LED digits are separate groups animated by CSS inside the SVG.
"""
from pathlib import Path
import random

W, H = 192, 96
OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "pixel-scene.svg"

# Palette
INK = "#1c2633"
ASPHALT = "#4a505c"
ASPHALT_SPECK = "#434955"
PAINT = "#f1eee4"
YELLOW = "#ffd23f"
GRASS = "#6abf4b"
GRASS_DARK = "#4f9a35"
LEAF_DARK = "#2f7a2a"
LEAF = "#3c8d2f"
LEAF_LIGHT = "#5fb04a"
KERB_WHITE = "#ffffff"
SIGN_BLUE = "#1b4f9c"
CONE = "#f26b1d"
STOPPER = "#9aa0a8"
GLASS = "#9fd8ff"
GLASS_DARK = "#2b3a4d"
HEADLIGHT = "#fff3a8"
TAIL = "#e23b3b"
LED_GREEN = "#39ff6a"

rng = random.Random(65)
grid = [[ASPHALT] * W for _ in range(H)]


# --- Painting helpers -------------------------------------------------------------------------
def fill(x, y, w, h, c):
    """Paint a rectangle of the pixel grid, clipped to the canvas."""
    for j in range(max(0, y), min(H, y + h)):
        for i in range(max(0, x), min(W, x + w)):
            grid[j][i] = c


def px(x, y, c):
    """Paint one pixel if it is on the canvas."""
    if 0 <= x < W and 0 <= y < H:
        grid[y][x] = c


def mix(c1, c2, t):
    """Blend two hex colours; t = 0 gives the first and t = 1 the second."""
    a = [int(c1[k:k + 2], 16) for k in (1, 3, 5)]
    b = [int(c2[k:k + 2], 16) for k in (1, 3, 5)]
    return "#" + "".join(f"{round(p + (q - p) * t):02x}" for p, q in zip(a, b))


def shadow(x, y):
    """Darken whatever is already painted at one pixel (drop shadows)."""
    if 0 <= x < W and 0 <= y < H:
        grid[y][x] = mix(grid[y][x], INK, 0.38)


def disc(cx, cy, r, c):
    """Paint a filled circle."""
    for dy in range(-r, r + 1):
        half = int((r * r - dy * dy) ** 0.5 + 0.4)
        fill(cx - half, cy + dy, half * 2 + 1, 1, c)


def sprite(rows, x, y, palette, flip=False, cast_shadow=True, target=None):
    """Draw ASCII art. '.' is transparent. With cast_shadow, darken the ground one pixel down-right."""
    rows = rows[::-1] if flip else rows
    paint = target.__setitem__ if target is not None else None
    if cast_shadow and target is None:
        for j, row in enumerate(rows):
            for i, ch in enumerate(row):
                if ch != ".":
                    nx, ny = x + i + 1, y + j + 1
                    inside = 0 <= j + 1 < len(rows) and 0 <= i + 1 < len(row) and rows[j + 1][i + 1] != "."
                    if not inside:
                        shadow(nx, ny)
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch != ".":
                if paint:
                    paint((x + i, y + j), palette[ch])
                else:
                    px(x + i, y + j, palette[ch])


FONT = {  # 3x5 digits and letters
    "0": ["111", "101", "101", "101", "111"], "1": ["010", "110", "010", "010", "111"],
    "2": ["111", "001", "111", "100", "111"], "3": ["111", "001", "011", "001", "111"],
    "4": ["101", "101", "111", "001", "001"], "5": ["111", "100", "111", "001", "111"],
    "6": ["111", "100", "111", "101", "111"], "7": ["111", "001", "010", "010", "010"],
    "8": ["111", "101", "111", "101", "111"], "9": ["111", "101", "111", "001", "111"],
}


def text(s, x, y, c, target=None):
    """Draw text in the 3x5 pixel font, on the grid or into a separate layer."""
    for k, ch in enumerate(s):
        for j, row in enumerate(FONT[ch]):
            for i, bit in enumerate(row):
                if bit == "1":
                    if target is not None:
                        target[(x + k * 4 + i, y + j)] = c
                    else:
                        px(x + k * 4 + i, y + j, c)


# --- Sprites (top-down, slight front view; nose up unless flipped) ----------------------------
SEDAN = [
    "..oooooooo..",
    ".oybbbbbbyo.",
    "kobbbbbbbbok",
    "kobhhhhhhbok",
    ".owwwwwwwwo.",
    "oowwwwwwwwoo",
    ".obhhhhhhbo.",
    ".obhhhhhhbo.",
    ".obhhhhhhbo.",
    ".oddddddddo.",
    "kobbbbbbbbok",
    "korbbbbbbrok",
    "..oooooooo..",
]
HATCH = [
    "..oooooooo..",
    ".oybbbbbbyo.",
    "kobhhhhhhbok",
    ".owwwwwwwwo.",
    "oowwwwwwwwoo",
    ".obhhhhhhbo.",
    ".obhhhhhhbo.",
    "kobhhhhhhbok",
    "koddddddddok",
    "..oooooooo..",
]
MPV = [
    "..oooooooo..",
    ".oybbbbbbyo.",
    "kobhhhhhhbok",
    ".owwwwwwwwo.",
    "oowwwwwwwwoo",
    ".obhhhhhhbo.",
    ".obhhhhhhbo.",
    ".obhhhhhhbo.",
    ".obhhhhhhbo.",
    "kobhhhhhhbok",
    "kobhhhhhhbok",
    ".oddddddddo.",
    ".orbbbbbbro.",
    "..oooooooo..",
]
TAXI = [row for row in SEDAN]
TAXI[7] = ".obhsssshbo."
SCOOTER = [
    "kkkk",
    ".bb.",
    ".bb.",
    ".dd.",
    ".dd.",
    ".bb.",
    ".kk.",
]
WHEELCHAIR = [
    "..p..",
    "..p..",
    ".pppp",
    "p..p.",
    "p..pp",
    ".pp..",
]
CONE_SPRITE = [".c.", "cwc", "ccc"]


def car_palette(body, highlight):
    """The colour key for a car sprite with this body colour."""
    return {"o": INK, "b": body, "h": highlight, "w": GLASS, "d": GLASS_DARK, "y": HEADLIGHT,
            "r": TAIL, "k": "#111111", "s": YELLOW}


CARS = {
    "white": (SEDAN, car_palette("#e9e9ea", "#ffffff")),
    "red": (HATCH, car_palette("#d62839", "#ef5160")),
    "silver": (MPV, car_palette("#a9b0b8", "#c8cdd2")),
    "taxi": (TAXI, car_palette("#2a7de1", "#4b97f0")),
    "black": (SEDAN, car_palette("#2b2d42", "#454862")),
    "green": (HATCH, car_palette("#3f9d6a", "#5fbf88")),
}

# --- Scene layout -------------------------------------------------------------------------------
LOT_RIGHT = 158          # asphalt lot spans x 0..157; entry lane on the right
ROW_A = (29, 49)         # top row of bays (y range)
AISLE = (49, 71)
ROW_B = (71, 91)
BAY_W = 17
BAY_X0 = 2


def bay_x(i):
    """Left edge of parking bay i."""
    return BAY_X0 + i * BAY_W


# Ground: grass everywhere, then asphalt for the lot and the entry lane.
fill(0, 0, W, H, GRASS)
fill(0, 29, LOT_RIGHT, 63, ASPHALT)
fill(162, 0, 26, H, ASPHALT)
fill(LOT_RIGHT, AISLE[0], 4, AISLE[1] - AISLE[0], ASPHALT)        # aisle joins the entry lane
for _ in range(220):                                               # asphalt texture
    x, y = rng.randrange(W), rng.randrange(H)
    if grid[y][x] == ASPHALT:
        px(x, y, ASPHALT_SPECK)
for _ in range(90):                                                # grass tufts
    x, y = rng.randrange(W), rng.randrange(H)
    if grid[y][x] == GRASS:
        px(x, y, GRASS_DARK)

# HDB block facade along the top (we see its front face), with void deck.
fill(0, 0, 122, 16, "#f4c6a0")
fill(0, 0, 122, 2, "#e07a5f")
for x in (28, 29, 30, 74, 75, 76):
    fill(x, 2, 1, 14, "#e07a5f")                                   # painted bands
for y in (2, 7, 12):
    fill(0, y + 3, 122, 1, "#dca684")                              # corridor ledges
    for x in range(3, 120, 5):
        if x in range(27, 32) or x in range(73, 78):
            continue
        lit = rng.random() < 0.2
        fill(x, y, 2, 2, "#ffe08a" if lit else "#4e5d6c")
        if rng.random() < 0.16:                                    # laundry pole + clothes
            fill(x - 1, y + 3, 4, 1, "#a07850")
            for k, c in enumerate(rng.sample(["#e63946", "#ffd23f", "#4cc9f0", "#ffffff", "#f78fb3"], 2)):
                px(x - 1 + k * 2, y + 4, c)
fill(0, 16, 122, 6, "#6e6a62")                                     # void deck (shaded)
for x in range(2, 122, 9):
    fill(x, 16, 3, 6, "#cfc8b8")                                   # pillars
fill(51, 16, 11, 6, "#ffffff")
text("52", 53, 16, SIGN_BLUE)       # block number plate
fill(0, 22, 122, 1, mix("#6e6a62", INK, 0.3))

# Kerb stripes framing the lot.
for x in range(0, LOT_RIGHT, 6):
    fill(x, 28, 3, 1, INK)
    fill(x + 3, 28, 3, 1, KERB_WHITE)
    fill(x, 91, 3, 1, INK)
    fill(x + 3, 91, 3, 1, KERB_WHITE)
for y in list(range(28, AISLE[0], 6)) + list(range(AISLE[1], 92, 6)):
    fill(LOT_RIGHT, y, 1, 3, INK)
    fill(LOT_RIGHT, y + 3, 1, 3, KERB_WHITE)
fill(LOT_RIGHT + 1, 28, 3, AISLE[0] - 28, GRASS)                   # island beside the lane
fill(LOT_RIGHT + 1, AISLE[1], 3, 92 - AISLE[1], GRASS)

# Bay lines, stoppers, special bays.
for i in range(10):
    x = bay_x(i)
    if x < LOT_RIGHT:
        fill(x, ROW_A[0] + 1, 1, ROW_A[1] - ROW_A[0] - 1, PAINT)
        fill(x, ROW_B[0], 1, ROW_B[1] - ROW_B[0], PAINT)
fill(0, ROW_A[1] - 1, LOT_RIGHT, 1, PAINT)                         # bay ends
fill(0, ROW_B[0], LOT_RIGHT, 1, PAINT)

fill(bay_x(0) + 1, ROW_A[0] + 1, BAY_W - 1, 18, "#2f6fcf")          # accessible bay
sprite(WHEELCHAIR, bay_x(0) + 6, ROW_A[0] + 7, {"p": "#ffffff"}, cast_shadow=False)

lorry = bay_x(2)                                                   # yellow reserved bay (row B)
fill(lorry, ROW_B[0], 1, 20, YELLOW)
fill(lorry + BAY_W, ROW_B[0], 1, 20, YELLOW)
fill(lorry, ROW_B[1] - 1, BAY_W + 1, 1, YELLOW)
for k in range(0, 14, 3):                                          # hatching
    fill(lorry + 2 + k, ROW_B[0] + 3 + k, 2, 1, YELLOW)

moto = bay_x(6)                                                    # motorcycle lots (row B)
for k in range(1, 4):
    fill(moto + k * 4 + 1, ROW_B[0] + 6, 1, 14, PAINT)


def stopper(x, y):
    """Draw a wheel stopper at the head of a bay."""
    fill(x + 4, y, 9, 2, STOPPER)
    fill(x + 4, y, 2, 2, YELLOW)
    fill(x + 11, y, 2, 2, YELLOW)
    fill(x + 4, y + 2, 9, 1, mix(ASPHALT, INK, 0.4))


for i in range(9):
    if i not in (0,):
        stopper(bay_x(i), ROW_A[0] + 2)
    if i not in (2, 6):
        stopper(bay_x(i), ROW_B[1] - 4)

# Aisle markings: centre dashes and direction arrows.
for x in range(4, LOT_RIGHT, 10):
    fill(x, 60, 5, 1, PAINT)
ARROW_R = ["....p..", "....pp.", "ppppppp", "ppppppp", "....pp.", "....p.."]
sprite(ARROW_R, 30, 52, {"p": PAINT}, cast_shadow=False)
sprite([r[::-1] for r in ARROW_R], 122, 63, {"p": PAINT}, cast_shadow=False)

# Entry lane: double yellow lines, arrows, EPS gantry and kiosk.
for y in range(0, H):
    px(187, y, YELLOW)
    px(189, y, YELLOW)
for y in range(0, H, 8):
    fill(174, y, 1, 4, PAINT)
ARROW_UP = ["..p..", ".ppp.", "ppppp", ".ppp.", ".ppp.", ".ppp."]
sprite(ARROW_UP, 178, 74, {"p": PAINT}, cast_shadow=False)
sprite(ARROW_UP[::-1], 166, 74, {"p": PAINT}, cast_shadow=False)
fill(162, 32, 3, 4, INK)
fill(184, 32, 3, 4, INK)                 # gantry posts
for x in range(165, 184):
    px(x, 33, TAIL if (x // 3) % 2 == 0 else KERB_WHITE)            # barrier arm
    shadow(x + 1, 34)
fill(152, 23, 6, 9, INK)
fill(153, 24, 4, 7, "#8a94a0")
fill(154, 25, 2, 2, "#4cc9f0")   # EPS kiosk

# P sign and LED lots board (top right grass).
fill(141, 2, 15, 15, KERB_WHITE)
fill(142, 3, 13, 13, SIGN_BLUE)
sprite(["pppp.", "p...p", "p...p", "pppp.", "p....", "p....", "p...."], 146, 5,
       {"p": KERB_WHITE}, cast_shadow=False)
sprite(["pppp.", "p...p", "p...p", "pppp.", "p....", "p....", "p...."], 147, 5,
       {"p": KERB_WHITE}, cast_shadow=False)
fill(148, 17, 2, 4, "#5a6470")
fill(124, 4, 15, 9, INK)
fill(125, 5, 13, 7, "#101010")             # LED board (digits added later)
for x in range(140, 157):
    shadow(x, 17)


# Rain trees and shrubs on the verges (canopies seen from above).
def tree(cx, cy, r):
    """Draw a round tree with its shadow and two lighter layers."""
    for dy in range(-r + 1, r + 2):                               # shadow
        half = int(((r) ** 2 - (dy - 1) ** 2) ** 0.5 + 0.4) if abs(dy - 1) <= r else -1
        if half >= 0:
            for x in range(cx - half + 1, cx + half + 2):
                shadow(x, cy + dy)
    disc(cx, cy, r, LEAF_DARK)
    disc(cx - 1, cy - 1, r - 1, LEAF)
    disc(cx - 2, cy - 2, max(1, r - 3), LEAF_LIGHT)


for cx, cy, r in ((130, 22, 5), (192 - 2, 10, 4), (8, 94, 5), (60, 95, 4), (120, 95, 5)):
    tree(cx, cy, r)
for cx in range(26, 120, 22):
    disc(cx, 25, 2, LEAF)
    px(cx - 1, 24, LEAF_LIGHT)

# Parked cars. Row A: nose up into the bay. Row B: nose down into the bay.
row_a = {1: "white", 2: "silver", 4: "red", 5: "black", 7: "white", 8: "green"}
row_b = {0: "silver", 1: "red", 3: "taxi", 4: "white", 5: "black", 8: "red"}
for i, kind in row_a.items():
    rows, pal = CARS[kind]
    sprite(rows, bay_x(i) + 3, ROW_A[0] + 3, pal)
for i, kind in row_b.items():
    rows, pal = CARS[kind]
    sprite(rows, bay_x(i) + 3, ROW_B[1] - 3 - len(rows), pal, flip=True)
for k, colour in enumerate(("#e63946", "#ffd23f", "#4cc9f0")):
    sprite(SCOOTER, moto + 2 + k * 4, ROW_B[0] + 9, {"k": "#111111", "b": colour, "d": INK})

# Cones by the empty bay.
for cx, cy in ((bay_x(3) + 3, ROW_A[1] + 1), (bay_x(3) + 11, ROW_A[1] + 1), (bay_x(7) + 7, ROW_B[0] - 4)):
    sprite(CONE_SPRITE, cx, cy, {"c": CONE, "w": KERB_WHITE})

# --- Moving / blinking parts (separate groups) --------------------------------------------------
moving_car = {}
rows, pal = CARS["taxi"]
sprite(rows, 0, 0, pal, flip=True, target=moving_car)               # reverses into row A bay 6 (nose down)
led = {}
text("42", 127, 6, LED_GREEN, target=led)


# --- SVG output ----------------------------------------------------------------------------------
def rects_from_grid(cells, width, height):
    """Cut a colour map into rectangles: horizontal runs, merged downward when identical."""
    open_runs, done = {}, []
    for y in range(height):
        runs, x = [], 0
        while x < width:
            c = cells(x, y)
            if c is None:
                x += 1
                continue
            start = x
            while x < width and cells(x, y) == c:
                x += 1
            runs.append((start, x - start, c))
        next_open = {}
        for start, w, c in runs:
            key = (start, w, c)
            if key in open_runs:
                r = open_runs.pop(key)
                r[3] += 1
                next_open[key] = r
            else:
                next_open[key] = [start, y, w, 1, c]
        done.extend(open_runs.values())
        open_runs = next_open
    done.extend(open_runs.values())
    return done


def paths(rects, cls=None):
    """SVG path elements for the rectangles, one path per colour."""
    by_colour = {}
    for x, y, w, h, c in sorted(rects, key=lambda r: (r[4], r[1], r[0])):
        by_colour.setdefault(c, []).append(f"M{x} {y}h{w}v{h}h-{w}z")
    attr = f' class="{cls}"' if cls else ""
    return "\n".join(f'<path{attr} fill="{c}" d="{"".join(d)}"/>' for c, d in sorted(by_colour.items()))


def layer(points, cls=None):
    """SVG paths for a separate layer of points, such as the LED digits."""
    xs = [x for x, _ in points]
    ys = [y for _, y in points]
    w, h = max(xs) + 1, max(ys) + 1
    return paths(rects_from_grid(lambda x, y: points.get((x, y)), w, h), cls)


background = paths(rects_from_grid(lambda x, y: grid[y][x], W, H))
car_shadow = {(x + 1, y + 1): INK for (x, y) in moving_car if (x + 1, y + 1) not in moving_car}

PARK_X, PARK_Y = bay_x(6) + 3, ROW_A[0] + 3
svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" shape-rendering="crispEdges">
<!-- Generated by scripts/generate_pixel_scene.py; edit the script, not this file. -->
<style>
.px-reverse{{animation:px-reverse 9s steps(36) infinite}}
.px-led{{animation:px-blink 1.6s steps(2) infinite}}
@keyframes px-reverse{{0%,8%{{transform:translateY(24px)}}40%,78%{{transform:translateY(0)}}100%{{transform:translateY(24px)}}}}
@keyframes px-blink{{50%{{opacity:.35}}}}
@media (prefers-reduced-motion:reduce){{.px-reverse,.px-led{{animation:none;transform:none}}}}
</style>
{background}
<g transform="translate({PARK_X} {PARK_Y})"><g class="px-reverse">
<g opacity=".38">{layer(car_shadow)}</g>
{layer(moving_car)}
</g></g>
{layer(led, "px-led")}
</svg>
'''

if __name__ == "__main__":
    OUT.write_text(svg)
    print(f"wrote {OUT} ({len(svg.encode()):,} bytes)")
