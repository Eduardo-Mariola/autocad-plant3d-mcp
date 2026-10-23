"""Orthogonal router for P&ID lines.

On a P&ID nothing runs diagonally. Given A and B the router tries, in order:
a straight run, an L (horizontal first, then vertical first), a Z through a
corridor swept outwards from the midpoint, and finally a grid search with a
penalty per elbow. A route is rejected if it touches an obstacle box (symbols,
optionally labels) grown by `clearance`; crossing other pipes is allowed.

Ends must then sit exactly on a connection point: Plant 3D only links a line
whose end is at distance 0.000 from the component outline (or on a nozzle),
not "close" and not inside the box.
"""

from __future__ import annotations

import heapq

CLEARANCE = 0.06
GRID_STEP = 0.10


def _hits(p, q, boxes, clearance):
    lo_x, hi_x = min(p[0], q[0]), max(p[0], q[0])
    lo_y, hi_y = min(p[1], q[1]), max(p[1], q[1])
    for (ax, ay, bx, by) in boxes:
        if hi_x < ax - clearance or lo_x > bx + clearance or hi_y < ay - clearance or lo_y > by + clearance:
            continue
        return True
    return False


def route_ok(pts, boxes, clearance=CLEARANCE) -> bool:
    return not any(_hits(pts[i], pts[i + 1], boxes, clearance) for i in range(len(pts) - 1))


def clean(pts):
    """Drop repeated and collinear vertices."""
    out = []
    for p in pts:
        if not out or abs(p[0] - out[-1][0]) > 1e-9 or abs(p[1] - out[-1][1]) > 1e-9:
            out.append(tuple(p))
    i = 1
    while i < len(out) - 1:
        a, b, c = out[i - 1], out[i], out[i + 1]
        if (abs(a[0] - b[0]) < 1e-9 and abs(b[0] - c[0]) < 1e-9) or \
           (abs(a[1] - b[1]) < 1e-9 and abs(b[1] - c[1]) < 1e-9):
            out.pop(i)
        else:
            i += 1
    return out


def simple_route(a, b, boxes, limits, clearance=CLEARANCE, step=GRID_STEP):
    """Straight, L or Z route, or None."""
    a, b = tuple(a), tuple(b)
    if (abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6) and route_ok([a, b], boxes, clearance):
        return [a, b]
    for cand in ([a, (b[0], a[1]), b], [a, (a[0], b[1]), b]):
        if route_ok(cand, boxes, clearance):
            return cand
    x0, y0, x1, y1 = limits
    for k in range(1, 400):
        for sgn in (1, -1):
            m = (a[1] + b[1]) / 2.0 + sgn * k * step
            if y0 < m < y1:
                cand = [a, (a[0], m), (b[0], m), b]
                if route_ok(cand, boxes, clearance):
                    return cand
    for k in range(1, 400):
        for sgn in (1, -1):
            m = (a[0] + b[0]) / 2.0 + sgn * k * step
            if x0 < m < x1:
                cand = [a, (m, a[1]), (m, b[1]), b]
                if route_ok(cand, boxes, clearance):
                    return cand
    return None


def grid_route(a, b, boxes, limits, clearance=CLEARANCE, step=GRID_STEP, elbow_penalty=12):
    """Dijkstra on a grid with a cost per change of direction. Last resort."""
    x0, y0, x1, y1 = limits
    nx = int((x1 - x0) / step) + 1
    ny = int((y1 - y0) / step) + 1
    blocked = bytearray(nx * ny)
    for (ax, ay, bx, by) in boxes:
        ia = max(0, int((ax - clearance - x0) / step))
        ib = min(nx - 1, int((bx + clearance - x0) / step) + 1)
        ja = max(0, int((ay - clearance - y0) / step))
        jb = min(ny - 1, int((by + clearance - y0) / step) + 1)
        for i in range(ia, ib + 1):
            base = i * ny
            for j in range(ja, jb + 1):
                blocked[base + j] = 1

    def cell(p):
        return (min(nx - 1, max(0, int(round((p[0] - x0) / step)))),
                min(ny - 1, max(0, int(round((p[1] - y0) / step)))))

    start, goal = cell(a), cell(b)
    if start == goal:
        return [tuple(a), tuple(b)]
    dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
    inf = float("inf")
    dist = {(start[0], start[1], -1): 0}
    prev = {}
    pq = [(0, start[0], start[1], -1)]
    found = None
    while pq:
        c, i, j, d = heapq.heappop(pq)
        if dist.get((i, j, d), inf) < c:
            continue
        if (i, j) == goal:
            found = (i, j, d)
            break
        for nd, (di, dj) in enumerate(dirs):
            ni, nj = i + di, j + dj
            if not (0 <= ni < nx and 0 <= nj < ny):
                continue
            if blocked[ni * ny + nj] and (ni, nj) not in (goal, start):
                continue
            nc = c + 1 + (elbow_penalty if d != -1 and nd != d else 0)
            if nc < dist.get((ni, nj, nd), inf):
                dist[(ni, nj, nd)] = nc
                prev[(ni, nj, nd)] = (i, j, d)
                heapq.heappush(pq, (nc, ni, nj, nd))
    if found is None:
        return None
    path = []
    node = found
    while node in prev:
        path.append((node[0], node[1]))
        node = prev[node]
    path.append((start[0], start[1]))
    path.reverse()
    pts = [(round(x0 + i * step, 4), round(y0 + j * step, 4)) for i, j in path]
    pts[0], pts[-1] = tuple(a), tuple(b)
    # the first/last grid moves may be slightly off-axis after snapping the ends
    fixed = [pts[0]]
    for p in pts[1:]:
        last = fixed[-1]
        if abs(p[0] - last[0]) > 1e-9 and abs(p[1] - last[1]) > 1e-9:
            fixed.append((p[0], last[1]))
        fixed.append(p)
    return clean(fixed)


def route(a, b, boxes, limits, clearance=CLEARANCE, step=GRID_STEP) -> dict:
    """Best orthogonal route from a to b avoiding boxes; method tells which stage won."""
    r = simple_route(a, b, boxes, limits, clearance, step)
    if r:
        return {"ok": True, "method": "simple", "vertices": [list(p) for p in clean(r)]}
    r = grid_route(a, b, boxes, limits, clearance, step)
    if r:
        return {"ok": True, "method": "grid", "vertices": [list(p) for p in r]}
    return {"ok": False, "method": None, "vertices": None,
            "note": "no free orthogonal path: move a symbol or allow crossing labels"}
