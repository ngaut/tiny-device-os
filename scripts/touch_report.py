"""Local physical touch captures for scripted USB journeys."""
import base64
import json
from pathlib import Path
import secrets
import time

if __package__:
    from .badge_screen import decode_screen, png
else:
    from badge_screen import decode_screen, png

FINGER_RADIUS_PX = 22  # Display estimate in badge pixels. USB supplies x/y.


def covered_rows(samples):
    """Half-open pixel runs [y, left, right] for a swept disk on the round display."""
    size = 360
    rows = [bytearray(size) for _ in range(size)]
    previous = None
    for _, _, x, y in samples:
        if previous == (x, y):
            continue
        ax, ay = previous or (x, y)
        previous = (x, y)
        dx, dy = x - ax, y - ay
        length = dx * dx + dy * dy
        for py in range(max(0, min(ay, y) - FINGER_RADIUS_PX), min(size, max(ay, y) + FINGER_RADIUS_PX + 1)):
            row = rows[py]
            for px in range(max(0, min(ax, x) - FINGER_RADIUS_PX), min(size, max(ax, x) + FINGER_RADIUS_PX + 1)):
                if row[px] or (px - 179.5)**2 + (py - 179.5)**2 > 180**2:
                    continue
                u = max(0, min(1, ((px - ax)*dx + (py - ay)*dy) / length)) if length else 0
                if (px - ax - u*dx)**2 + (py - ay - u*dy)**2 < FINGER_RADIUS_PX**2:
                    row[px] = 1
    runs = []
    for py, row in enumerate(rows):
        left = row.find(1)
        while left >= 0:
            right = row.find(0, left)
            if right < 0:
                right = size
            runs.append([py, left, right])
            left = row.find(1, right)
    return runs


def overlay(image, areas, runs=()):
    """Draw full-screen, half-open target bounds and the measured finger path."""
    encoded = base64.b64encode(image).decode("ascii")
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 360">',
           f'<image width="360" height="360" href="data:image/png;base64,{encoded}"/>']
    if areas.get("surface") == "app":
        svg.append('<defs><clipPath id="app-input"><rect x="0" y="60" width="360" height="240"/>'
                   '</clipPath></defs><g clip-path="url(#app-input)">')
    for key, color, dash in (("padding", "#ffbe55", 'stroke-dasharray="4 3"'), ("boxes", "#51e5ee", "")):
        for left, top, right, bottom, target in areas.get(key, []):
            stroke = color if target else "#ac9aa5"
            svg.append(f'<rect x="{left}" y="{top}" width="{right-left}" height="{bottom-top}" '
                       f'fill="none" stroke="{stroke}" stroke-width="1.5" {dash}><title>Target {target}</title></rect>')
    if areas.get("surface") == "app":
        svg.append('</g>')
    if runs:
        path = " ".join(f"M{left} {y}h{right-left}v1H{left}z" for y, left, right in runs)
        svg.append(f'<path d="{path}" fill="#ff6498" fill-opacity=".48" shape-rendering="crispEdges">'
                   f'<title>Estimated {2*FINGER_RADIUS_PX} px fingertip coverage</title></path>')
    return "".join(svg) + "</svg>"


def record(client, directory, seconds):
    if not 1 <= seconds <= 300:
        raise ValueError("Choose a recording duration from 1 to 300 seconds")
    out = Path(directory)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    session = secrets.randbelow(2147483646) + 1
    after = lost = 0
    contacts = []
    pending = None
    def poll(action):
        fmt, data = client.request("touch.capture", action=action, session=session, after=after)
        if fmt != "json":
            raise RuntimeError("Unexpected capture response")
        return json.loads(data)
    def snapshot():
        areas = client.hit_map()
        image = png(decode_screen(*client.request("screen")))
        return areas, image
    previous_map, previous_image = snapshot()
    (out / "tap-areas.svg").write_text(overlay(previous_image, previous_map))
    (out / "tap-areas.json").write_text(json.dumps(previous_map))
    poll("start")
    print("Recording physical contacts", flush=True)
    stopped = False
    end = time.monotonic() + seconds
    try:
        while not stopped:
            time.sleep(.18)
            stopped = time.monotonic() >= end
            batch = poll("stop" if stopped else "read")
            after = batch["total"]
            if batch["lost"]:
                lost += batch["lost"]
                pending = None
            areas, image = snapshot()
            for sample in batch["samples"]:
                if sample[1] == 1:
                    pending = ([], previous_image, previous_map)
                if pending is None:
                    continue
                points, before, layout = pending
                points.append(sample)
                if sample[1] in (0, 3):
                    number = len(contacts) + 1
                    name = f"contact-{number:03}"
                    runs = covered_rows(points)
                    (out / (name + ".svg")).write_text(overlay(before, layout, runs))
                    (out / (name + "-before.png")).write_bytes(before)
                    (out / (name + "-after.png")).write_bytes(image)
                    contacts.append(dict(contact=number, samples=points, areas=layout, after_areas=areas,
                                         estimated_pixel_runs=runs,
                                         estimated_pixel_count=sum(r-l for _, l, r in runs),
                                         before=name + "-before.png", after=name + "-after.png"))
                    print(f"Contact {number}: {points[0][2:]} to {sample[2:]}", flush=True)
                    pending = None
            previous_map, previous_image = areas, image
    finally:
        if not stopped:
            try:
                poll("stop")
            except (OSError, RuntimeError):
                pass
        (out / "contacts.json").write_text(json.dumps(dict(contacts=contacts, lost=lost,
                                                           estimatedFootprintDiameterPx=2*FINGER_RADIUS_PX,
                                                           incomplete=pending is not None)))
    return len(contacts)
