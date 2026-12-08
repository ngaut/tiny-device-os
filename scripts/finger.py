"""Repeatable single-finger contact traces in 360px screen coordinates."""
import math
import random


def validate(points, *, low=0, high=359, max_ms=5000):
    if not isinstance(points, list) or not 2 <= len(points) <= 32:
        raise ValueError("Expected 2 to 32 timed points")
    last = -1
    for point in points:
        if not isinstance(point, (tuple, list)) or len(point) != 3 or any(type(v) is not int for v in point):
            raise ValueError("A touch sample must be [elapsed_ms, x, y]")
        t, x, y = point
        if not last < t <= max_ms or not (low <= x <= high and low <= y <= high):
            raise ValueError("Touch times must increase and all samples must stay inside the input area")
        last = t
    if points[0][0] != 0 or last < 40:
        raise ValueError("Touch must start at 0 and last at least 40 ms")
    return points


def finger_path(x, y, *, seed, profile="tap", end=None):
    """Generate a contact centroid, not a disk that activates multiple targets."""
    rng = random.Random(seed)
    angle = rng.uniform(-math.pi, math.pi)
    radius = rng.randint(5, 22)
    dx, dy = round(radius * math.cos(angle)), round(radius * math.sin(angle))
    a, b = x + dx, y + dy
    roll_x, roll_y = rng.choice((-1, 1)) * rng.randint(2, 7), rng.choice((-1, 1)) * rng.randint(2, 7)
    settle = rng.randint(35, 60)
    path = [[0, a, b], [settle, a + roll_x, b + roll_y]]
    if profile in ("tap", "careful") and end is None:
        ms = rng.randint(130, 280) if profile == "tap" else rng.randint(620, 950)
        path.extend([[ms-45, a + roll_x, b + roll_y], [ms, a + roll_x//2, b + roll_y//2]])
    elif profile == "swipe" and end is not None:
        ex, ey = end
        if max(abs(ex-x), abs(ey-y)) < 40:
            raise ValueError("Aim a swipe at least 40 pixels from its start")
        ms = rng.randint(440, 740)
        # Roll onto the glass, accelerate, curve and pause just before lifting.
        cx, cy = rng.randint(-12, 12), rng.randint(-12, 12)
        u, v = ex + dx//2, ey + dy//2
        for time_part, distance_part in ((.30, .12), (.55, .53), (.76, .86)):
            bend = math.sin(math.pi * distance_part)
            path.append([round(ms*time_part), round(a+(u-a)*distance_part+cx*bend),
                         round(b+(v-b)*distance_part+cy*bend)])
        path.extend([[ms-45, u, v], [ms, u, v]])
    else:
        raise ValueError("Tap and careful take one aim point; swipe also needs an endpoint")
    # Reject an off-screen sample instead of redirecting an edge miss to a control.
    validate(path)
    if any((px - 179.5)**2 + (py - 179.5)**2 > 180**2 for _, px, py in path):
        raise ValueError("Generated contact misses the round display")
    return path
