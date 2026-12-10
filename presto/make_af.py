"""Write an Alright Fonts (.af) file, the format PicoVector reads, from a TTF.

A re-implementation of Pimoroni PicoVector's Alright Fonts encoder
(alright-fonts.h): 12-byte header "af!?", flags (>H), glyph count (>H),
path count (>H), point count (>H); then 8-byte glyph entries (codepoint >H,
bbox x, y >bb, w, h >BB, advance >B, path count >B); then flat path point counts
(>B, or >H with FLAG_16BIT_POINT_COUNT); then flat x, y points (>bb).
Coordinates are font units scaled so the largest bbox extent is 127.

    python3 make_af.py FONT.ttf OUT.af [--match REF.ttf]

--match scales so this font's capital H is as tall as REF's would be in its own
file, so text set at a given size has the same cap height in both.

Outfit-Medium.af (the Presto's font) was made from Google Fonts' variable
Outfit and Roboto, each cut to weight 500 (fontTools varLib.instancer):

    python3 make_af.py Outfit-Medium.ttf Outfit-Medium.af --match Roboto-Medium.ttf

so Outfit sets at the same cap height as the firmware's Roboto Medium and the
app's layouts hold. Needs freetype-py. Outfit is under the SIL Open Font
Licence (Outfit-OFL.txt).
"""
import struct
import sys

CHARS = [c for c in range(32, 127)]
QUALITY = 1.0        # Visvalingam-Whyatt area threshold in scaled coords


def _winding(x, y, cs):
    w = 0
    for c in cs:
        n = len(c)
        for i in range(n):
            x1, y1 = c[i]
            x2, y2 = c[(i + 1) % n]
            if y1 <= y:
                if y2 > y and (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1) > 0:
                    w += 1
            elif y2 <= y and (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1) < 0:
                w -= 1
    return w


def _resolve_overlaps(contours):
    """Merge overlapping contours (variable/GF fonts) using non-zero winding
    so PicoVector's even-odd fill never punches stencil holes at joints."""
    if not contours:
        return contours
    try:
        from shapely.geometry import LineString, MultiPolygon
        from shapely.ops import polygonize, unary_union
    except ImportError:
        return contours
    segs = []
    for c in contours:
        if len(c) < 3:
            continue
        for i in range(len(c)):
            a, b = c[i], c[(i + 1) % len(c)]
            if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) > 1e-6:
                segs.append((a, b))
    ml = unary_union([LineString([a, b]) for a, b in segs])
    kept = [f for f in polygonize(ml)
            if _winding(f.representative_point().x, f.representative_point().y, contours) != 0]
    if not kept:
        return contours
    u = unary_union(kept)
    polys = list(u.geoms) if isinstance(u, MultiPolygon) else [u]
    out = []
    for p in polys:
        ext = simplify([(int(round(x)), int(round(y))) for x, y in p.exterior.coords[:-1]], QUALITY)
        if len(ext) >= 3:
            out.append(ext)
        for hole in p.interiors:
            hl = simplify([(int(round(x)), int(round(y))) for x, y in hole.coords[:-1]], QUALITY)
            if len(hl) >= 3:
                out.append(hl)
    return out


def face_scale(face):
    b = face.bbox
    return 127 / max(abs(b.xMin), abs(b.yMin), abs(b.xMax), abs(b.yMax))


def cap_height(face):
    face.load_char('H')
    bb = face.glyph.outline.get_bbox()
    return bb.yMax - bb.yMin


def bezier(t, pts):
    while len(pts) > 1:
        pts = [((1 - t) * a[0] + t * b[0], (1 - t) * a[1] + t * b[1]) for a, b in zip(pts, pts[1:])]
    return pts[0]


def tri_area(a, b, c):
    return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2


def simplify(coords, eps):
    """Visvalingam-Whyatt: drop the point making the smallest triangle while
    it is under eps; the ends are kept."""
    pts = list(coords)
    while len(pts) > 2:
        areas = [tri_area(pts[i - 1], pts[i], pts[i + 1]) for i in range(1, len(pts) - 1)]
        i = min(range(len(areas)), key=areas.__getitem__)
        if areas[i] >= eps:
            break
        del pts[i + 1]
    return pts


def glyph(face, cp, k):
    if face.get_char_index(cp) == 0:
        return None
    face.load_char(cp)
    g = face.glyph
    bb = g.outline.get_bbox()
    out = {
        'cp': cp,
        'adv': round(g.metrics.horiAdvance * k),
        'x': round(bb.xMin * k), 'y': round(bb.yMin * k),
        'w': round((bb.xMax - bb.xMin) * k), 'h': round((bb.yMax - bb.yMin) * k),
        'contours': [],
    }
    o = g.outline
    start = 0
    for end in o.contours:
        pts = [(x * k, -y * k) for x, y in o.points[start:end + 1]]
        tags = list(o.tags[start:end + 1])
        # Rotate so the contour begins on an on-curve point (or implied midpoint).
        if not (tags[0] & 1):
            pts.insert(0, ((pts[-1][0] + pts[0][0]) / 2, (pts[-1][1] + pts[0][1]) / 2))
            tags.insert(0, 1)
        pts.append(pts[0])
        tags.append(tags[0])
        contour = []
        while len(pts) > 1:
            seg_start = pts.pop(0)
            tags.pop(0)
            ctrl = []
            while tags and not (tags[0] & 1):
                ctrl.append(pts.pop(0))
                tags.pop(0)
            seg_end = pts[0]
            if ctrl:
                ons = [seg_start]
                for a, b in zip(ctrl, ctrl[1:]):
                    ons.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
                ons.append(seg_end)
                for i, c in enumerate(ctrl):
                    s, e = ons[i], ons[i + 1]
                    n = 5
                    coords = [bezier(j / n, [s, c, e]) for j in range(n)] + [e]
                    for p in simplify(coords, QUALITY)[:-1]:
                        contour.append((p[0], p[1]))
            else:
                contour.append(seg_start)
        out['contours'].append(contour)
        start = end + 1
    out['contours'] = _resolve_overlaps(out['contours'])
    return out


def pack(glyphs):
    """Pack glyphs into Pimoroni PicoVector's Alright Fonts (.af) layout."""
    max_pts = max((len(c) for g in glyphs for c in g['contours']), default=0)
    flags = 1 if max_pts > 255 else 0
    path_count = sum(len(g['contours']) for g in glyphs)
    point_count = sum(len(c) for g in glyphs for c in g['contours'])
    head = b'af!?' + struct.pack('>HHHH', flags, len(glyphs), path_count, point_count)
    dic = bytearray()
    paths = bytearray()
    pts = bytearray()
    p_fmt = '>H' if flags else '>B'
    for g in glyphs:
        assert len(g['contours']) <= 255, 'too many contours in %r' % g['cp']
        assert 0 <= g['adv'] <= 127, 'advance overflows int8_t in %r' % g['cp']
        dic += struct.pack('>HbbBBBB', g['cp'], g['x'], g['y'], g['w'], g['h'], g['adv'], len(g['contours']))
        for contour in g['contours']:
            paths += struct.pack(p_fmt, len(contour))
            for x, y in contour:
                pts += struct.pack('>bb', max(-128, min(127, x)), max(-128, min(127, y)))
    return bytes(head + dic + paths + pts)


def main():
    import freetype
    src, out = sys.argv[1], sys.argv[2]
    face = freetype.Face(src)
    k = face_scale(face)
    if '--match' in sys.argv:
        ref = freetype.Face(sys.argv[sys.argv.index('--match') + 1])
        k = face_scale(ref) * cap_height(ref) / cap_height(face)
    glyphs = [g for g in (glyph(face, cp, k) for cp in CHARS) if g]
    big = max(max(abs(v) for c in g['contours'] for p in c for v in p) if g['contours'] else 0 for g in glyphs)
    assert big <= 127, 'coordinates overflow a byte: %d' % big
    assert all(0 <= g['adv'] <= 255 and g['w'] <= 255 and g['h'] <= 255 for g in glyphs)
    data = pack(glyphs)
    with open(out, 'wb') as f:
        f.write(data)
    print(out, len(glyphs), 'glyphs', len(data), 'bytes, scale', round(k, 5), 'largest', big)


if __name__ == '__main__':
    main()
