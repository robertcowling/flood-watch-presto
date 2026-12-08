# ICON monitoring
# NAME Flood Watch
# DESC Live flood and weather picture
#
# A situational awareness display for the Pimoroni Presto (480x480), fed by
# floodforecast.co.uk/api/presto (presto_feed.py and presto_radar.py in the
# site's repo), which does the wording, ranking and image sizing, so this file
# only draws.
#
# Home is the radar loop: Met Office and flood warning counts and the FGS
# bottom left (tap for more) and the settings button bottom right. Anywhere
# else, tap or swipe to go through the pages: Weather now, Rain gauges,
# Overview, Flood warnings, Outlook, Briefing, Rivers, Rainfall, Thresholds,
# Forecast, Settings.
# A tap on the left third goes back; a tap on the top bar goes home.
#
# Built for speed: radar frames are decoded once and copied in, pages already
# drawn are kept, and downloads wait until nobody is touching the screen.
#
# The rear LEDs glow in the colour of the most serious warning in force, and
# flash for 30 seconds when a new warning arrives (or one is raised), with a
# banner on screen saying what it is.
#
# Settings (brightness, night dimming, loop speed and length, map, lights,
# what happens when idle) are changed on the Settings page and saved on the
# board in flood_watch.json. An optional presto_config.py can set FEED_URLS,
# a list of servers tried before floodforecast.co.uk.
import gc
import json
import math
import time

import jpegdec
import machine
import pngdec
from picovector import ANTIALIAS_BEST, PicoVector, Polygon, Transform
from presto import Presto

try:
    import presto_config as CFG
except ImportError:
    CFG = None

FEED_URLS = list(getattr(CFG, "FEED_URLS", []) if CFG else []) + ["https://floodforecast.co.uk/api/presto"]
SETTINGS_FILE = "/flood_watch.json"
SEEN_FILE = "/flood_watch_seen.json"    # threshold crossings already looked at
REFRESH_S = 120
HOME_S = 60
CYCLE_S = 20
FLASH_S = 30
NIGHT_HOURS = (23, 6)
NIGHT_LEVEL = 0.15

# Settings, with their choices: (label, value).
CHOICES = (
    ("bright", "Brightness", (("20%", 20), ("40%", 40), ("60%", 60), ("80%", 80), ("100%", 100))),
    ("night", "Dim at night", (("Off", 0), ("On", 1))),
    ("speed", "Loop speed", (("Slow", 0), ("Normal", 1), ("Fast", 2))),
    ("hours", "Loop length", (("90 min", 6), ("3 hours", 12), ("6 hours", 24))),
    ("kind", "Radar map", (("Satellite", "combined"), ("Map", "radar"))),
    ("leds", "Lights", (("Off", 0), ("Glow", 1), ("Flash", 2), ("Flash all", 3))),
    ("idle", "When idle", (("Radar", 0), ("Stay", 1), ("Cycle", 2))),
)
DEFAULTS = {"bright": 60, "night": 1, "speed": 1, "hours": 12, "kind": "combined", "leds": 2, "idle": 0}
STEP_MS = (520, 300, 160)
# The loop: every 15-minute frame for 90 minutes, 3 or 6 hours (6, 12 or 24
# frames). A decoded frame is 450 KB in one block; the newest MAX_FRAMES are
# kept decoded (shown in ~200 ms) and their JPEG dropped, the rest kept as
# their JPEG (~60 KB, decoded when shown, ~450 ms). Twelve, so a 3 hour loop
# plays from memory at full speed, plus one page. (The board crashed with
# eight slots once, but that was switching the display's buffer, not memory.)
MAX_FRAMES = 12
PAGE_SLOTS = 1              # pages kept drawn, besides the radar frames
WDT_MS = (16000, 8000)      # restart if the loop stops this long (RP2350 allows 16 s)
DWELL_MS = (2600, 2000, 1400)
MAX_BODY = 600000           # refuse anything bigger than a radar frame could be

presto = Presto(full_res=True, ambient_light=False)
display = presto.display
W, H = display.get_bounds()
vec = PicoVector(display)
vec.set_antialiasing(ANTIALIAS_BEST)
vec.set_transform(Transform())
vec.set_font("Roboto-Medium-With-Material-Symbols.af", 20)
vec.set_font_letter_spacing(100)
vec.set_font_word_spacing(100)
jpeg = jpegdec.JPEG(display)
png = pngdec.PNG(display)

# Speed: decoding a 480x480 JPEG takes ~380 ms here and drawing a page
# ~450 ms, but copying a ready 480x480 picture takes ~70 ms. So the app draws
# into its own buffer, each radar frame is decoded once into a slot of its
# own, and recently shown pages are kept drawn in slots too.
SLOT_BYTES = W * H * 2
gc.collect()
_main = bytearray(SLOT_BYTES)
display.set_framebuffer(_main)
MAIN = memoryview(_main)
_slots = []
for _i in range(MAX_FRAMES + PAGE_SLOTS):
    try:
        _slots.append(bytearray(SLOT_BYTES))
    except MemoryError:
        break
free_slots = list(range(len(_slots)))
page_cache = {}             # page -> [slot, rev]; insertion order is age


def take_slot():
    """A free slot, taking the oldest kept page if none is free."""
    if not free_slots and page_cache:
        old = next(iter(page_cache))
        free_slots.append(page_cache.pop(old)[0])
    return free_slots.pop() if free_slots else None


def give_slot(i):
    if i is not None and i not in free_slots:
        free_slots.append(i)


def show_slot(i):
    MAIN[:] = memoryview(_slots[i])

# -- Colours: the site's own (base.html, home_rivers.js, the FGS matrix) ------
NAVY = 0x293548
STRIP = 0x3A4A63
EDGE_DARK = 0x0B1220
SEA = 0xE0EDF3
CARD = 0xFFFFFF
SHADOW = 0xC5D5E0
INK = 0x1F2A3A
BODY = 0x334155
MUTED = 0x5B6B80
LINE = 0xD6E0EA
PALE = 0xCBD5E1
WHITE = 0xFFFFFF
TRACK = 0xEEF2F6
BRAND3 = 0x79D6DA
BRAND5 = 0x2F8696
BRAND7 = 0x1F555F
GOOD = 0x1E8E3E
LATE = 0xF9AB00
BAD = 0xD93025
SEV = {"alert": 0xF9AB00, "warning": 0xD93025, "severe": 0x343A40}
SEV_INK = {"alert": INK, "warning": WHITE, "severe": WHITE}
MET = {"yellow": 0xFDD835, "amber": 0xF08C00, "red": 0xD93025, "severe": 0x343A40}
# Rain gauge thresholds crossed (/raintable's heavy and extreme).
TH_FILL = {"heavy": 0xF08C00, "extreme": 0xD93025}
TH_INK = {"heavy": INK, "extreme": WHITE}
TH_WORD = {"heavy": "Heavy", "extreme": "Extreme"}
LEVEL_FILL = dict(MET, alert=SEV["alert"], warning=SEV["warning"], **TH_FILL)
LEVEL_INK = {"yellow": INK, "amber": INK, "alert": INK, "red": WHITE, "warning": WHITE, "severe": WHITE,
             "heavy": INK, "extreme": WHITE}
FGS = (0x90B86C, 0xEBE455, 0xE47012, 0xD40000)
FGS_NAME = ("Very low", "Low", "Medium", "High")
FGS_SHORT = ("VL", "L", "M", "H")
FGS_INK = (INK, INK, WHITE, WHITE)
BAND_FILL = {-2: 0x8C5A22, -1: 0xD2A866, 0: 0xFFFFFF, 1: 0x8FBDE6, 2: 0x3A82C4, 3: 0x1E4F94, 4: 0x14215A}
BAND_NAME = {-2: "Low", -1: "Below normal", 0: "Normal", 1: "Above normal", 2: "High",
             3: "Very high", 4: "Exceptional"}
RANK = {"yellow": 1, "alert": 1, "amber": 2, "warning": 3, "red": 3, "severe": 4}
LED_RGB = {"heavy": (255, 110, 0), "extreme": (255, 0, 0),
           "yellow": (255, 170, 0), "alert": (255, 130, 0), "amber": (255, 70, 0),
           "warning": (255, 0, 0), "red": (255, 0, 0), "severe": (255, 0, 40)}

PAGES = ("Radar", "Weather now", "Rain gauges", "Overview", "Flood warnings", "Outlook", "Briefing", "Next two days", "Rivers",
         "Rainfall", "Thresholds", "Forecast",
         "Settings")
P_RADAR, P_SETTINGS = 0, len(PAGES) - 1
M = 14                      # outer margin
CW = W - 2 * M              # card width
TOP = 74                    # first card's top on a page with a header
BOTTOM = 452                # last card's bottom (page dots below)


_pens = {}


def pen(c):
    p = _pens.get(c)
    if p is None:
        p = display.create_pen((c >> 16) & 255, (c >> 8) & 255, c & 255)
        _pens[c] = p
    return p


# -- Settings -----------------------------------------------------------------------
def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE) as f:
            saved = json.load(f)
    except Exception:
        saved = {}
    for key, _label, opts in CHOICES:
        if saved.get(key) in [v for _n, v in opts]:
            s[key] = saved[key]
    return s


def save_settings():
    try:
        with open(SETTINGS_FILE, "w") as f:
            json.dump(SET, f)
    except Exception as e:
        print("settings not saved", e)


SET = load_settings()


# -- Drawing helpers --------------------------------------------------------------
# PicoVector's measure_text gives (x0, y0, x1, y1) with y up from the baseline,
# and text() puts the baseline at y (measured on the board). These helpers place
# text by the top of its capitals, or centre it on a line.
_cap = {}


def cap(size):
    c = _cap.get(size)
    if c is None:
        vec.set_font_size(size)
        c = vec.measure_text("H")[3]
        _cap[size] = c
    return c


def width(s, size):
    vec.set_font_size(size)
    return vec.measure_text(s)[2]


def text(s, x, y, size, col, align=0):
    """s with its capitals' top at y. align 0 left, 1 centre, 2 right of x."""
    vec.set_font_size(size)
    if align:
        b = vec.measure_text(s)
        x = x - b[2] if align == 2 else x - (b[0] + b[2]) / 2
    display.set_pen(pen(col))
    vec.text(s, int(x), int(y + cap(size)))


def text_mid(s, x, cy, size, col, align=0):
    """s with its capitals centred on cy (numbers sit exactly in a chip)."""
    text(s, x, cy - cap(size) / 2, size, col, align)


def outlined(s, x, cy, size, col=WHITE, edge=EDGE_DARK, align=0, r=2):
    """Text with a dark outline, readable over the radar and satellite."""
    for dx, dy in ((-r, -r), (r, r), (-r, r), (r, -r)):
        text_mid(s, x + dx, cy + dy, size, edge, align)
    text_mid(s, x, cy, size, col, align)


def fit(s, size, maxw):
    """s cut to maxw pixels with '...'."""
    if width(s, size) <= maxw:
        return s
    while s and width(s + "...", size) > maxw:
        s = s[:-1]
    return s.rstrip(" ,.") + "..."


def wrap(s, size, maxw, max_lines=99):
    words = s.split(" ")
    lines, cur, used = [], "", 0
    for i, word in enumerate(words):
        test = word if not cur else cur + " " + word
        if width(test, size) <= maxw:
            cur = test
            used = i + 1
            continue
        if cur:
            lines.append(cur)
        if len(lines) == max_lines:
            break
        cur = word
        used = i + 1
    else:
        if cur:
            lines.append(cur)
    if used < len(words) or len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit(lines[-1] + " " + "x" * 30, size, maxw)
    return lines


def rect(x, y, w, h, col, r=0):
    display.set_pen(pen(col))
    if r:
        vec.draw(Polygon().rectangle(int(x), int(y), int(w), int(h), (r, r, r, r)))
    else:
        display.rectangle(int(x), int(y), int(w), int(h))


def circle(x, y, r, col):
    display.set_pen(pen(col))
    vec.draw(Polygon().circle(int(x), int(y), int(r)))


def ring(x, y, r, col, stroke=2):
    display.set_pen(pen(col))
    vec.draw(Polygon().circle(int(x), int(y), int(r), stroke=stroke))


def line(x0, y0, x1, y1, col, th=2):
    display.set_pen(pen(col))
    vec.draw(Polygon().line(int(x0), int(y0), int(x1), int(y1), th))


def card(x, y, w, h):
    rect(x, y + 2, w, h, SHADOW, 16)
    rect(x, y, w, h, CARD, 16)


def head(x, y, w, title, right=None):
    """A card's heading row, centred on y + 24."""
    text_mid(title, x + 18, y + 24, 19, INK)
    if right:
        text_mid(right, x + w - 18, y + 24, 15, MUTED, 2)


# The font's Material Symbols cover only the launcher's icons (most report a
# size but draw nothing), so the few symbols used here are drawn as shapes.
def tick(cx, cy, s, col, th=4):
    line(cx - s, cy, cx - s * 0.3, cy + s * 0.7, col, th)
    line(cx - s * 0.3, cy + s * 0.7, cx + s, cy - s * 0.65, col, th)


def arrow(cx, cy, s, up, col):
    d = -1 if up else 1
    display.set_pen(pen(col))
    vec.draw(Polygon().path((int(cx), int(cy + d * s)), (int(cx + s), int(cy - d * s * 0.6)),
                            (int(cx - s), int(cy - d * s * 0.6))))


def sliders(cx, cy, col):
    """A 'settings' symbol: three sliders with knobs."""
    for i, k in enumerate((0.35, 0.7, 0.45)):
        y = cy - 8 + i * 8
        line(cx - 10, y, cx + 10, y, col, 2)
        circle(cx - 10 + 20 * k, y, 3, col)


def degrees(v, x, cy, size, col):
    """'14.0' and a small ring for the degree sign (the font has none)."""
    s = ("%.1f" % v) if isinstance(v, float) else str(v)
    text_mid(s, x, cy, size, col)
    w = width(s, size)
    r = max(3, size * 0.14)
    ring(x + w + r + 3, cy - cap(size) / 2 + r, r, col, 2)
    return int(w + 2 * r + 5)


def plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def today_day(d):
    return data.get("date", "")[:3] if d == "Today" else d[:3]


# -- State ------------------------------------------------------------------------
data = None
fetched_ms = None
fetch_fail = 0
last_error = ""
page = P_RADAR
radar_frames = []          # [{s, t, d, z, key, slot}] oldest first
radar_idx = 0
radar_dirty = False        # the map or loop length changed: fetch again
radar_loading = ""
content_rev = 0            # bumped when anything a page draws changes
rivers_at = None
river_png = None
accum_jpg = None           # the radar rainfall totals page, drawn by the server
accum_at = None
fgs_png = None             # the statement's five day maps, drawn by the server
fgs_png_id = None
gauge_sort = 2             # the gauge table's order: 0 6 h, 1 12 h, 2 24 h
OBS_PARAMS = ("temp", "wind", "gust", "vis")
OBS_NAMES = ("Temp", "Wind", "Gusts", "Vis")
obs_jpg = {}               # the observation maps, drawn by the server: param -> (reports' time, JPEG)
obs_param = 0              # the one on screen
known = None               # event keys already seen; None until the first fetch
th_known = None            # threshold keys at the last fetch; None until the first
th_seen = set()            # threshold keys the reader has looked at (kept in SEEN_FILE)
bell_hit = None            # where the alarm bell was last drawn: (x0, y0, x1, y1)
toast = None               # (level, words, until_ms)
SHOT_TOAST = None


def now_secs():
    """UK seconds since midnight, from the server's clock at the last fetch."""
    if not data or fetched_ms is None:
        return None
    h, m, s = data["clock"]
    return (h * 3600 + m * 60 + s + time.ticks_diff(time.ticks_ms(), fetched_ms) // 1000) % 86400


def fetch_age_min():
    if fetched_ms is None:
        return None
    return time.ticks_diff(time.ticks_ms(), fetched_ms) // 60000


def clock_text():
    t = now_secs()
    return "%02d:%02d" % (t // 3600, (t // 60) % 60) if t is not None else "--:--"


# -- Network ------------------------------------------------------------------------
def wifi_ok():
    try:
        import network
        return network.WLAN(network.STA_IF).isconnected()
    except Exception:
        return False


def connect():
    """Join the Wi-Fi in secrets.py, feeding the watchdog while it waits
    (presto.connect() can block past the watchdog's 8 seconds)."""
    global last_error
    if wifi_ok():
        return True
    try:
        import network
        import secrets
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
        wlan.connect(secrets.WIFI_SSID, secrets.WIFI_PASSWORD)
        for _ in range(60):
            if wlan.isconnected():
                break
            feed_wdt()
            time.sleep_ms(250)
        if not wlan.isconnected():
            last_error = "Wi-Fi: no connection"
    except Exception as e:
        last_error = "Wi-Fi: " + str(e)[:40]
    return wifi_ok()


wdt = None
req_timeout = 10            # seconds; shorter if the watchdog is the 8 s one


def feed_wdt():
    if wdt:
        wdt.feed()


def read_body(r):
    """The body in 4 KB pieces, feeding the watchdog between them, so a slow
    download (a radar frame on a weak signal) never trips it."""
    n = 0
    try:
        n = int((r.headers or {}).get("Content-Length")
                or (r.headers or {}).get("content-length") or 0)
    except Exception:
        n = 0
    if n > MAX_BODY:
        raise OSError("Download too large")
    if n <= 0 or not hasattr(r.raw, "readinto"):
        return r.content
    buf = bytearray(n)
    mv = memoryview(buf)
    got = 0
    while got < n:
        k = r.raw.readinto(mv[got:min(n, got + 4096)])
        if not k:
            raise OSError("Download cut short")
        got += k
        feed_wdt()
    return buf


def get(path):
    """GET path from the first feed that answers: (status, body) or None."""
    global last_error
    import requests
    for base in FEED_URLS:
        r = None
        try:
            gc.collect()
            feed_wdt()
            r = requests.get(base + path, timeout=req_timeout)
            return r.status_code, read_body(r)
        except Exception as e:
            last_error = str(e)[:50] or "No answer"
        finally:
            if r:
                try:
                    r.close()
                except Exception:
                    pass
            feed_wdt()
    return None


def fetch():
    global data, fetched_ms, fetch_fail, last_error, content_rev
    if not connect():
        fetch_fail += 1
        return False
    res = get("")
    if res and res[0] == 200:
        try:
            doc = json.loads(bytes(res[1]))
        except ValueError:
            doc = None
        if doc and not doc.get("pending") and "radar" not in doc:
            # A server from before the feed carried the frame list.
            res = get("/radar?n=24")
            try:
                doc["radar"] = json.loads(bytes(res[1]))["frames"] if res and res[0] == 200 else []
            except (ValueError, KeyError):
                doc["radar"] = []
        if doc and not doc.get("pending"):
            data, fetched_ms, fetch_fail = doc, time.ticks_ms(), 0
            content_rev += 1
            check_new()
            return True
        last_error = "Server still starting up"
    elif res:
        last_error = "Server answered %d" % res[0]
    fetch_fail += 1
    return False


def fetch_rivers():
    """The river maps, only when the river data has changed."""
    global river_png, rivers_at, content_rev
    at = ((data or {}).get("rivers") or {}).get("g")
    if river_png and at == rivers_at:
        return
    res = get("/rivers.png?w=252&h=356")
    if res and res[0] == 200:
        river_png = res[1]
        rivers_at = at
    content_rev += 1


def fetch_accum():
    """The radar rainfall totals picture, only when there are newer totals."""
    global accum_jpg, accum_at, content_rev
    at = (data or {}).get("acc")
    if not at or at == accum_at:
        return
    res = get("/accum.jpg")
    if res and res[0] == 200:
        accum_jpg, accum_at = res[1], at
        content_rev += 1


def fetch_obs(only=None):
    """One observation map per call, the one on screen first, only when there
    are newer reports (the feed's "obs"). ~50 KB each; all four are kept."""
    global content_rev
    at = (data or {}).get("obs")
    if not at:
        return
    want = [only] if only is not None else [obs_param] + [i for i in range(len(OBS_PARAMS)) if i != obs_param]
    for i in want:
        p = OBS_PARAMS[i]
        hit = obs_jpg.get(p)
        if hit and hit[0] == at:
            continue
        res = get("/obs/%s.jpg" % p)
        if res and res[0] == 200:
            obs_jpg[p] = (at, res[1])
            content_rev += 1
        return


def fetch_fgsmap():
    """The FGS maps picture, only when a new statement has them."""
    global fgs_png, fgs_png_id, content_rev
    sid = ((data or {}).get("fgs") or {}).get("id")
    if not sid or sid == fgs_png_id:
        return
    res = get("/fgs/%d.png" % sid)
    if res and res[0] == 200:
        fgs_png, fgs_png_id = res[1], sid
        content_rev += 1


def wanted_frames():
    """The frames the loop should hold, oldest first, from the feed's list."""
    lst = (data or {}).get("radar") or []
    return lst[-SET["hours"]:]


def decode_into(slot, jpg):
    """Decode a frame into the drawing buffer (not shown until the next
    update) and keep a copy in its slot. The display's buffer is never
    switched: doing that while the board was busy crashed it."""
    jpeg.open_RAM(memoryview(jpg))
    jpeg.decode(0, 0, jpegdec.JPEG_SCALE_FULL)
    memoryview(_slots[slot])[:] = MAIN


def assign_slots():
    """Keep the newest MAX_FRAMES frames decoded in slots; older ones give
    their slot back and are shown from their JPEG."""
    global radar_frames
    newest = set(f["s"] for f in radar_frames[-MAX_FRAMES:])
    for f in radar_frames:
        if f["s"] not in newest and f.get("slot") is not None:
            give_slot(f.pop("slot"))
    # A frame with neither slot nor JPEG is dropped, to be fetched again.
    radar_frames = [f for f in radar_frames if f.get("slot") is not None or f.get("jpg")]
    for f in radar_frames[-MAX_FRAMES:]:
        if f.get("slot") is None:
            slot = take_slot()
            if slot is None:
                return
            try:
                decode_into(slot, f["jpg"])
                f["slot"] = slot
                f["jpg"] = None        # the slot holds it now; saves ~60 KB
            except Exception as e:
                print("decode", e)
                give_slot(slot)


def fetch_radar(show=False):
    """Bring the loop up to date, downloading only frames not already held,
    newest first. Each keeps its JPEG; the newest are decoded into slots."""
    global radar_frames, radar_idx, radar_dirty, radar_loading
    radar_dirty = False
    want = wanted_frames()
    if not want or not wifi_ok():
        return
    key = SET["kind"]
    names = set(f["s"] for f in want)
    have = {}
    for f in radar_frames:
        if f.get("key") == key and f["s"] in names:
            have[f["s"]] = f
        else:
            give_slot(f.get("slot"))
    radar_frames = sorted(have.values(), key=lambda x: x["s"])
    gc.collect()
    got_any = False
    for i in range(len(want) - 1, -1, -1):
        f = want[i]
        if f["s"] in have:
            continue
        if show:
            radar_loading = "Loading %d of %d" % (len(want) - i, len(want))
            if got_any:
                draw()
        r = get("/frame/%s/%s.jpg" % (key, f["s"]))
        if not (r and r[0] == 200):
            print("radar: frame %s failed: %s" % (f["s"], r[0] if r else last_error))
            continue
        g = dict(f)
        g["jpg"], g["key"] = r[1], key
        r = None
        have[f["s"]] = g
        radar_frames = sorted(have.values(), key=lambda x: x["s"])
        assign_slots()
        if not got_any and show:
            radar_idx = len(radar_frames) - 1
        got_any = True
        if radar_dirty:            # the settings changed again: start over
            break
    assign_slots()
    radar_idx = min(radar_idx, max(0, len(radar_frames) - 1))
    radar_loading = ""
    gc.collect()
    print("radar: %d of %d frames, %d decoded, %d slots free, %d bytes free" % (
        len(radar_frames), len(want), len([f for f in radar_frames if f.get("slot") is not None]),
        len(free_slots), gc.mem_free()))


def radar_behind():
    """True when the loop lacks any frame it should hold (a new one, or one
    whose download failed)."""
    held = set(f["s"] for f in radar_frames if f.get("key") == SET["kind"])
    return any(f["s"] not in held for f in wanted_frames())


# -- New warnings ---------------------------------------------------------------------
def load_seen():
    global th_seen
    try:
        with open(SEEN_FILE) as f:
            th_seen = set(json.load(f))
    except Exception:
        th_seen = set()


def mark_seen():
    """The thresholds page is on screen: everything on it has been seen."""
    global th_seen, content_rev
    keys = set(r[0] for r in (data or {}).get("th") or [])
    if keys != th_seen:
        th_seen = keys
        content_rev += 1
        try:
            with open(SEEN_FILE, "w") as f:
                json.dump(sorted(keys), f)
        except Exception:
            pass


def th_unseen():
    """The worst level among crossings not yet looked at, or None."""
    worst = None
    for r in (data or {}).get("th") or []:
        if r[0] not in th_seen:
            if r[1] == "extreme":
                return "extreme"
            worst = "heavy"
    return worst


def check_new():
    """Compare the warnings in force with the last fetch; flash for new ones."""
    global known, toast, th_known
    events = data.get("events") or []
    keys = set(e[0] for e in events)
    if known is not None and SET["leds"] >= 2:
        fresh = [e for e in events if e[0] not in known and (SET["leds"] == 3 or e[1] != "alert")]
        if fresh:
            fresh.sort(key=lambda e: -RANK.get(e[1], 0))
            top = fresh[0]
            words = top[2] if len(fresh) == 1 else "%s, and %d more" % (top[2], len(fresh) - 1)
            toast = (top[1], words, time.ticks_add(time.ticks_ms(), FLASH_S * 1000))
    known = keys
    # A gauge newly over a rain threshold flashes too (not after a restart:
    # th_known starts empty, and the bell carries anything not yet seen).
    th = data.get("th") or []
    tkeys = set(r[0] for r in th)
    if th_known is not None and SET["leds"] >= 2:
        fresh = [r for r in th if r[0] not in th_known and r[0] not in th_seen]
        if fresh and not toast_on():
            fresh.sort(key=lambda r: 0 if r[1] == "extreme" else 1)
            r = fresh[0]
            words = "%s rain: %s mm in %d hr at %s" % (TH_WORD[r[1]], r[5], r[4], r[2])
            if len(fresh) > 1:
                words += ", and %d more" % (len(fresh) - 1)
            toast = (r[1], words, time.ticks_add(time.ticks_ms(), FLASH_S * 1000))
    th_known = tkeys


def toast_on():
    return toast and time.ticks_diff(toast[2], time.ticks_ms()) > 0


def current_toast():
    return toast if toast_on() else SHOT_TOAST


# -- Shared frame for the pages with a header -------------------------------------
def status():
    """(dot colour, words) for the header: the time of the data on screen,
    with "late" when it or a feed behind it is behind (user request)."""
    age = fetch_age_min()
    if age is None or not data:
        return BAD, "No data"
    h, m = data["clock"][0], data["clock"][1]
    at = "%02d:%02d" % (h, m)
    late = [c for c in data.get("checked", []) if c["age"] + age > c["late"]]
    if age >= 20:
        return BAD, at + " late"
    if late or age >= 6:
        return LATE, at + " late"
    return GOOD, at


def frame(title):
    display.set_pen(pen(SEA))
    display.clear()
    header(title)
    n = len(PAGES)
    for i in range(n):
        x = W // 2 + (i - (n - 1) / 2) * 18
        if i == page:
            circle(x, 466, 5, BRAND7)
        else:
            ring(x, 466, 4, MUTED, 2)


def header(title):
    """The top bar: clock, date, page title and how fresh the data is."""
    rect(0, 0, W, 62, NAVY)
    clock = clock_text()
    text_mid(clock, M + 2, 31, 34, WHITE)
    cx = M + 12 + width(clock, 34)
    if data:
        global bell_hit
        text_mid(data.get("date", ""), cx, 22, 15, WHITE)
        zone = data.get("zone", "")
        text_mid(zone, cx, 42, 13, PALE)
        bx = cx + width(zone, 13) + 16
        col = bell_colour()
        if col:
            circle(bx, 42, 11, col)
        bell(bx, 41, 5, NAVY if col else PALE)
        bell_hit = (bx - 22, 26, bx + 22, 62)
    text_mid(fit(title, 24, 230), W - M, 20, 24, WHITE, 2)
    col, words = status()
    text_mid(words, W - M, 45, 18, WHITE, 2)
    circle(W - M - width(words, 18) - 12, 45, 7, col)


def bell(cx, cy, r, col, edge=None):
    """A small alarm bell: dome, flared rim and clapper."""
    for c, g in ((edge, 2), (col, 0)) if edge is not None else ((col, 0),):
        circle(cx, cy - r // 3, r + g, c)
        rect(cx - r - g, cy - r // 3, 2 * (r + g), r + g, c)
        rect(cx - r - 3 - g, cy + 2 * r // 3 - 1 - g, 2 * (r + 3 + g), 4 + 2 * g, c, 2)
        circle(cx, cy + r + 1, max(1, r // 3) + g, c)      # a small clapper (user: the big one jarred)


BELL_ON = 0xF5A300            # amber for any crossing not yet seen (user choice: never red)
LOOP_BAR = 0xF08C00           # the radar loop's progress bar (user choice: orange)


def bell_colour():
    return BELL_ON if th_unseen() else None


def finish():
    """On a page with a header, a new warning takes over the header bar."""
    t = current_toast()
    if not t:
        return
    fill = LEVEL_FILL.get(t[0], BAD)
    ink = LEVEL_INK.get(t[0], WHITE)
    rect(0, 0, W, 62, fill)
    rect(M, 15, 58, 32, ink, 16)
    text_mid("New", M + 29, 31, 16, fill, 1)
    text_mid(fit(t[1], 20, W - M * 2 - 74), M + 72, 31, 20, ink)


# -- Page: Radar -------------------------------------------------------------------
BTN_R = 24
GEAR = (W - M - BTN_R, H - M - BTN_R)


panel_open = False          # the radar's status panel starts folded


SB_X = 6                    # the warning chips sit hard left, clear of England


SB_FCY = H - 6 - 13         # the flood chips' centre line (bottom row)
SB_MCY = SB_FCY - 30        # the Met Office chips' and the "FGS" label's
SB_HY = SB_MCY - 25         # the "Warnings" heading's


def status_box():
    """The radar status box (also its tap area): the "Warnings" heading over
    the chips folded; open, weather warnings and flood risk above them too."""
    top = SB_HY - 80 if panel_open else SB_HY - 12
    pw = 214 if panel_open else 190
    return (SB_X - 4 if panel_open else SB_X, top, pw, H - top)


def page_radar():
    if radar_frames:
        f = radar_frames[radar_idx]
        if f.get("slot") is not None:
            show_slot(f["slot"])
        else:
            jpeg.open_RAM(memoryview(f["jpg"]))
            jpeg.decode(0, 0, jpegdec.JPEG_SCALE_FULL)
    else:
        display.set_pen(pen(NAVY))
        display.clear()
        text_mid(radar_loading or "Radar loading", W // 2, 230, 22, WHITE, 1)

    # The clock, as outlined text.
    outlined(clock_text(), M + 2, M + 26, 44)
    if data:
        outlined(data.get("date", "") + " " + data.get("zone", ""), M + 4, M + 62, 16)
        global bell_hit
        bx, by = M + 14, M + 92
        col = bell_colour()
        if col:
            circle(bx, by, 15, EDGE_DARK)
            circle(bx, by, 13, col)
            bell(bx, by - 1, 6, INK)
        else:
            bell(bx, by - 1, 7, WHITE, EDGE_DARK)
        bell_hit = (0, by - 22, bx + 28, by + 22)

    # Where the frame is in the loop (its time is drawn on it by the server).
    if radar_frames:
        f = radar_frames[radar_idx]
        latest = radar_idx == len(radar_frames) - 1
        outlined("Latest" if latest else f["d"], W - M - 2, M + 50, 15, align=2)
        n = len(radar_frames)
        bw = 160
        bx = W - M - bw
        rect(bx - 1, M + 64, bw + 2, 7, EDGE_DARK, 3)
        rect(bx, M + 65, bw, 5, 0x5A6B85, 2)
        rect(bx, M + 65, max(6, bw * (radar_idx + 1) // n), 5, LOOP_BAR, 2)

    if radar_loading and radar_frames:
        outlined(radar_loading, W - M - 2, M + 96, 14, align=2)

    # What is in force, bottom left, under a "Warnings" heading floating on
    # the map: Met Office weather warnings (yellow, amber, red: pills) over the
    # flood warning counts (severe, warning, alert: squarer chips), and the
    # flood risk chip with "FGS" above it. Kept below Ireland's south coast
    # (checked against the coastline at zoom 1). A tap opens a panel adding
    # both in words.
    if data:
        px, py, pw, ph = status_box()
        x0 = SB_X + (6 if panel_open else 0)
        if panel_open:
            rect(px, py, pw, ph, NAVY, 14)
            text_mid("Warnings", x0, SB_HY, 14, PALE)
        else:
            outlined("Warnings", x0 + 2, SB_HY, 14)
        met = data.get("met") or []
        mc = data.get("met_c") or {}
        rows = ((SB_MCY, (("yellow", MET["yellow"], INK), ("amber", MET["amber"], INK), ("red", MET["red"], WHITE)),
                 [mc.get(c, len([m for m in met if m["c"] == c])) for c in ("yellow", "amber", "red")], 13),
                (SB_FCY, [(k, SEV[k], SEV_INK[k]) for k in ("severe", "warning", "alert")],
                 [data["floods"][k] for k in ("severe", "warning", "alert")], 8))
        for cy, chips, counts, r in rows:
            cx = x0
            for (_k, fill, ink), n in zip(chips, counts):
                if not panel_open:
                    rect(cx - 1, cy - 14, 36, 28, EDGE_DARK, r + 1)
                rect(cx, cy - 13, 34, 26, fill, r)
                text_mid(str(n), cx + 17, cy, 16, ink, 1)
                cx += 38
        g = data.get("fgs")
        peak = max([dd["r"] for dd in g["days"]] or [g["r"]]) if g else None
        fx = x0 + 118
        if peak is not None:
            if not panel_open:
                rect(fx - 1, SB_FCY - 14, 44, 28, EDGE_DARK, 9)
            rect(fx, SB_FCY - 13, 42, 26, FGS[peak], 8)
            text_mid(FGS_SHORT[peak], fx + 21, SB_FCY, 16, FGS_INK[peak], 1)
            if panel_open:
                text_mid("FGS", fx + 21, SB_MCY, 14, PALE, 1)
            else:
                outlined("FGS", fx + 21, SB_MCY, 14, align=1)
        if panel_open:
            arrow(px + pw - 16, py + 18, 6, False, PALE)
            wy, ry_ = SB_HY - 30, SB_HY - 60
            text_mid("Weather", x0, wy, 14, PALE)
            if met:
                top = met[0]["c"]
                circle(x0 + 88, wy, 9, MET[top])
                same = len([m for m in met if m["c"] == top])
                text_mid("%d %s" % (same, top) + ("+" if len(met) > same else ""), x0 + 104, wy, 17, WHITE)
            else:
                text_mid("None", x0 + 80, wy, 17, WHITE)
            text_mid("Risk", x0, ry_, 14, PALE)
            if peak is not None:
                circle(x0 + 88, ry_, 9, FGS[peak])
                text_mid(FGS_NAME[peak], x0 + 104, ry_, 17, WHITE)
            else:
                text_mid("-", x0 + 80, ry_, 17, WHITE)
        else:
            arrow(x0 + 172, SB_MCY, 8, True, EDGE_DARK)
            arrow(x0 + 172, SB_MCY, 6, True, WHITE)

    # The settings button.
    circle(GEAR[0], GEAR[1], BTN_R, NAVY)
    sliders(GEAR[0], GEAR[1], WHITE)

    t = current_toast()
    if t:
        fill = LEVEL_FILL.get(t[0], BAD)
        ink = LEVEL_INK.get(t[0], WHITE)
        ty = 146
        rect(M, ty + 3, CW, 58, EDGE_DARK, 14)
        rect(M, ty, CW, 58, fill, 14)
        text_mid("New", M + 18, ty + 29, 17, ink)
        text_mid(fit(t[1], 19, CW - 90), M + 66, ty + 29, 19, ink)


def in_box(x, y, b):
    return b[0] <= x <= b[0] + b[2] and b[1] <= y <= b[1] + b[3]


def radar_tap(x, y):
    """A tap on the radar page: True if it hit a control."""
    global page, panel_open
    if data and in_box(x, y, status_box()):
        panel_open = not panel_open
        return True
    if (x - GEAR[0]) ** 2 + (y - GEAR[1]) ** 2 <= (BTN_R + 8) ** 2:
        page = P_SETTINGS
        return True
    return False


# -- Page: Overview ----------------------------------------------------------------
def calm_line():
    f = data["floods"]
    parts = []
    if f["severe"]:
        parts.append(plural(f["severe"], "severe flood warning"))
    if f["warning"]:
        parts.append(plural(f["warning"], "flood warning"))
    if f["alert"]:
        parts.append(plural(f["alert"], "flood alert"))
    if data["met_n"]:
        parts.append(plural(data["met_n"], "weather warning"))
    return (", ".join(parts) + " in force") if parts else "Nothing in force across the UK"


def banner(y, h=100):
    """The most significant thing in force; on a quiet day, the briefing's
    headline, which says what is coming."""
    lead = data.get("lead")
    if not lead:
        card(M, y, CW, h)
        ai = data.get("ai")
        if ai:
            text_mid("Briefing" + (", " + ai["t"] if ai.get("t") else ""), M + 18, y + 20, 14, BRAND5)
            for i, ln in enumerate(wrap(ai["h"], 20, CW - 36, 2)):
                text_mid(ln, M + 18, y + 48 + i * 27, 20, INK)
        else:
            circle(M + 44, y + h // 2, 26, GOOD)
            tick(M + 44, y + h // 2 - 2, 12, WHITE, 5)
            text_mid("No significant warnings", M + 86, y + 36, 24, INK)
            text_mid(fit(calm_line(), 16, CW - 104), M + 86, y + 68, 16, MUTED)
        return
    lv = data.get("level") or "amber"
    fill = LEVEL_FILL.get(lv, BAD)
    ink = LEVEL_INK.get(lv, WHITE)
    rect(M, y + 2, CW, h, SHADOW, 16)
    rect(M, y, CW, h, fill, 16)
    text_mid(fit(lead["l"], 23, CW - 36), M + 18, y + 24, 23, ink)
    line2 = lead["w"] + (", " + lead["a"] if lead.get("a") else "")
    text_mid(fit(line2, 17, CW - 36), M + 18, y + 54, 17, ink)
    text_mid(fit(lead["t"], 16, CW - 36), M + 18, y + 80, 16, ink)


def tile_floods(x, y, w, h):
    card(x, y, w, h)
    head(x, y, w, "Flood warnings")
    f = data["floods"]
    bw = (w - 36 - 16) // 3
    for i, (key, label) in enumerate((("severe", "Severe"), ("warning", "Warning"), ("alert", "Alert"))):
        bx = x + 18 + i * (bw + 8)
        rect(bx, y + 48, bw, 44, SEV[key], 10)
        text_mid(str(f[key]), bx + bw // 2, y + 70, 26, SEV_INK[key], 1)
        text_mid(label, bx + bw // 2, y + 106, 14, MUTED, 1)


def tile_met(x, y, w, h):
    card(x, y, w, h)
    head(x, y, w, "Weather warnings")
    met = data.get("met") or []
    if not met:
        text_mid("None in force", x + 18, y + 66, 21, INK)
        text_mid("Met Office", x + 18, y + 96, 15, MUTED)
        return
    counts = {}
    for m in met:
        counts[m["c"]] = counts.get(m["c"], 0) + 1
    cx = x + 18
    for c in ("red", "amber", "yellow"):
        if c in counts:
            circle(cx + 10, y + 66, 10, MET[c])
            s = "%d %s" % (counts[c], c)
            text_mid(s, cx + 27, y + 66, 19, INK)
            cx += 40 + width(s, 19)
    m = met[0]
    text_mid(fit(m["h"] + ", " + m["a"], 15, w - 36), x + 18, y + 98, 15, BODY)


def tile_fgs(x, y, w, h):
    card(x, y, w, h)
    g = data.get("fgs")
    head(x, y, w, "Flood risk")
    if not g:
        text_mid("Unavailable", x + 18, y + 66, 18, MUTED)
        return
    days = g["days"] or [{"d": "", "r": g["r"], "t": 0}]
    n = len(days)
    bw = (w - 36 - (n - 1) * 6) // n
    for i, dd in enumerate(days):
        bx = x + 18 + i * (bw + 6)
        rect(bx, y + 48, bw, 32, FGS[dd["r"]], 8)
        text_mid(today_day(dd["d"]), bx + bw // 2, y + 64, 13, FGS_INK[dd["r"]], 1)
    peak = max(dd["r"] for dd in days)
    flat = all(dd["r"] == peak for dd in days)
    s = FGS_NAME[peak] + (" all 5 days" if flat else " at peak")
    if g.get("imp"):
        s += ", " + g["imp"]
    text_mid(fit(s, 15, w - 36), x + 18, y + 100, 15, BODY)


def draw_png(buf, x, y):
    try:
        png.open_RAM(memoryview(buf))
        png.decode(int(x), int(y))
        return True
    except Exception as e:
        print("png", e)
        return False


def tile_rivers(x, y, w, h):
    card(x, y, w, h)
    head(x, y, w, "Rivers")
    rv = data.get("rivers")
    if not rv:
        text_mid("Unavailable", x + 18, y + 66, 17, MUTED)
        return
    counts = rv["n"]                     # catchments in each band, low to exceptional
    high = sum(counts[3:])
    low = sum(counts[:2])
    total = sum(counts) or 1
    text_mid(("%d above normal" % high) if high else "None above normal", x + 18, y + 56, 17, INK)
    # One bar, a slice per band in its own colour, high on the right.
    bx, bw, by = x + 18, w - 36, y + 74
    rect(bx - 1, by - 1, bw + 2, 16, PALE, 5)
    px = bx
    for b in range(-2, 5):
        n = counts[b + 2]
        if not n:
            continue
        sw = max(3, bw * n // total)
        sw = min(sw, bx + bw - px)
        rect(px, by, sw, 14, 0xE2E8F0 if b == 0 else BAND_FILL[b], 0)   # normal: pale grey, not white
        px += sw
    text_mid("%d below" % low, bx, by + 30, 13, MUTED)
    text_mid("%d catchments" % sum(counts), bx + bw, by + 30, 13, MUTED, 2)
    top = rv.get("top") or []
    if top and top[0].get("b") is not None and top[0]["b"] >= 1 and h > 128:
        t = top[0]
        circle(bx + 6, by + 54, 6, BAND_FILL[t["b"]])
        text_mid(fit("Highest: " + t["n"], 14, bw - 18), bx + 18, by + 54, 14, BODY)


def overview_boxes():
    """Each part of the Overview and the page it opens: (x, y, w, h, page fn)."""
    tw = (CW - 12) // 2
    th = 128
    y1 = TOP + 100 + 12
    y2 = y1 + th + 12
    lead = data.get("lead") if data else None
    goes = page_briefing
    if lead:
        goes = page_outlook if (data.get("level") in MET) else page_warnings
    return ((M, TOP, CW, 100, goes),
            (M, y1, tw, th, page_warnings), (M + tw + 12, y1, tw, th, page_outlook),
            (M, y2, tw, BOTTOM - y2, page_outlook), (M + tw + 12, y2, tw, BOTTOM - y2, page_rivers))


def overview_tap(x, y):
    for bx, by, bw, bh, fn in overview_boxes():
        if bx <= x <= bx + bw and by <= y <= by + bh:
            return DRAW.index(fn)
    return None


def page_overview():
    frame(title_of(page_overview))
    banner(TOP)
    b = overview_boxes()
    tile_floods(*b[1][:4])
    tile_met(*b[2][:4])
    tile_fgs(*b[3][:4])
    tile_rivers(*b[4][:4])
    finish()


# -- Page: Flood warnings ----------------------------------------------------------
LEVEL_WORD = {"severe": "Severe flood warning", "warning": "Flood warning", "alert": "Flood alert"}


def page_warnings():
    frame(title_of(page_warnings))
    y = TOP
    h1 = 148
    card(M, y, CW, h1)
    head(M, y, CW, "By nation")
    cols = ((M + CW - 204, "Severe", "severe"), (M + CW - 124, "Warning", "warning"),
            (M + CW - 44, "Alert", "alert"))
    for cx, label, _k in cols:
        text_mid(label, cx, y + 24, 14, MUTED, 1)
    ry = y + 56
    for nation, n in data["floods"]["by"]:
        text_mid(nation, M + 18, ry + 13, 18, INK)
        for i, (cx, _l, key) in enumerate(cols):
            if n is None:
                text_mid("-", cx, ry + 13, 18, MUTED, 1)
            elif n[i]:
                rect(cx - 22, ry, 44, 26, SEV[key], 8)
                text_mid(str(n[i]), cx, ry + 13, 17, SEV_INK[key], 1)
            else:
                text_mid("0", cx, ry + 13, 17, PALE, 1)
        ry += 30

    # What is in force, most serious first.
    y += h1 + 12
    hw = 112
    h2 = BOTTOM - y - hw - 12
    rank = {"severe": 0, "warning": 1, "alert": 2}
    evs = [e for e in data.get("events") or [] if e[1] in rank]
    evs.sort(key=lambda e: rank[e[1]])
    card(M, y, CW, h2)
    head(M, y, CW, "In force", ("%d" % len(evs)) if evs else None)
    ry = y + 46
    end = y + h2 - 10
    if not evs:
        text_mid("No flood warnings or alerts in force", M + 18, ry + 14, 17, BODY)
    # Two lines a warning while they fit, then one, then "and n more".
    two = len(evs) * 48 <= end - ry
    for i, e in enumerate(evs):
        words = e[2].split(": ", 1)[-1]
        lines = wrap(words, 16, CW - 54, 2) if two else [fit(words, 16, CW - 54)]
        need = len(lines) * 21 + 6
        if ry + need > end - (0 if i == len(evs) - 1 else 22):
            text_mid("and %d more" % (len(evs) - i), M + 36, ry + 11, 14, MUTED)
            break
        rect(M + 18, ry + 2, 8, need - 8, SEV[e[1]], 4)
        for j, ln in enumerate(lines):
            text_mid(ln, M + 36, ry + 11 + j * 21, 16, INK)
        ry += need

    # The past week.
    y += h2 + 12
    card(M, y, CW, hw)
    ch = data.get("changes") or {}
    head(M, y, CW, "Past 7 days", "Last day: %d new, %d ended" % (ch.get("issued", 0), ch.get("lifted", 0)))
    wk = data.get("week")
    if wk:
        gx, gy, gw, gh = M + 18, y + 46, CW - 36, hw - 76
        peak = max(max(wk["a"]), max(wk["w"]), 4)
        rect(gx, gy + gh, gw, 1, LINE)
        n = len(wk["a"])
        for vals, col in ((wk["a"], SEV["alert"]), (wk["w"], SEV["warning"])):
            pts = [(gx + gw * i // (n - 1), gy + gh - gh * v // peak) for i, v in enumerate(vals)]
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                line(x0, y0, x1, y1, col, 3)
        text_mid("Alerts %d" % wk["a"][-1], gx, gy + gh + 15, 14, 0x9A6B00)
        text_mid("Warnings %d" % wk["w"][-1], gx + 96, gy + gh + 15, 14, SEV["warning"])
        text_mid("Peak %d" % peak, gx + gw, gy + gh + 15, 14, MUTED, 2)
    finish()


# -- Pages: Briefing (the AI summary in full, over two pages) -------------------
BRIEF_LABELS = ("Now", "Last 24 hours", "Next two days")


def brief_parts():
    """The briefing's paragraphs as (label, text), split over the two pages:
    Now and Last 24 hours on the first, Next two days on the second."""
    ai = data.get("ai") or {}
    paras = ai.get("ps") or ([ai["p"]] if ai.get("p") else [])
    if len(paras) == 3:
        parts = list(zip(BRIEF_LABELS, paras))
        return parts[:2], parts[2:]
    cut = (len(paras) + 1) // 2
    return [(None, x) for x in paras[:cut]], [(None, x) for x in paras[cut:]]


def brief_text(parts, ry, end):
    """Draw the paragraphs from ry, at the largest size at which they fit."""
    tw = CW - 36
    for size, step in ((17, 22), (16, 20), (15, 19), (14, 17), (13, 16)):
        blocks = [(lab, wrap(t, size, tw)) for lab, t in parts]
        need = sum(len(b) * step + (20 if lab else 0) + 8 for lab, b in blocks)
        if ry + need <= end:
            break
    for lab, b in blocks:
        if lab:
            if ry + 20 + step > end:
                return
            text_mid(lab, M + 18, ry + 8, 13, BRAND5)
            ry += 20
        for j, ln in enumerate(b):
            if ry + step > end:
                return
            last = j == len(b) - 1 or ry + 2 * step > end
            if last and j < len(b) - 1:
                ln = fit(ln + " " + "x" * 30, size, tw)
            text_mid(ln, M + 18, ry + step // 2, size, BODY)
            ry += step
        ry += 8


def page_briefing():
    frame(title_of(page_briefing))
    y = TOP
    ai = data.get("ai")
    card(M, y, CW, BOTTOM - y)
    if not ai:
        text_mid("The briefing could not be loaded", M + 18, y + 40, 17, MUTED)
        finish()
        return
    text_mid("Issued " + ai["t"] if ai.get("t") else "Briefing", M + 18, y + 22, 13, MUTED)
    ry = y + 38
    for ln in wrap(ai["h"], 20, CW - 36, 2):
        text_mid(ln, M + 18, ry + 13, 20, INK)
        ry += 27
    brief_text(brief_parts()[0], ry + 8, BOTTOM - 12)
    finish()


def page_briefing2():
    frame(title_of(page_briefing2))
    y = TOP
    card(M, y, CW, BOTTOM - y)
    rest = brief_parts()[1] if data.get("ai") else []
    if not rest:
        text_mid("Nothing more in this briefing", M + 18, y + 40, 17, MUTED)
    else:
        ai = data["ai"]
        if ai.get("t"):
            text_mid("Issued " + ai["t"], M + 18, y + 22, 13, MUTED)
        brief_text(rest, y + 40, BOTTOM - 12)
    finish()


def page_empty(i):
    """A page with nothing to show yet is skipped."""
    fn = DRAW[i]
    if fn is page_briefing2:
        return not (data and data.get("ai") and brief_parts()[1])
    if fn is page_rainfall:
        return not accum_jpg
    return False


def step_page(p, d):
    for _ in range(len(PAGES)):
        p = (p + d) % len(PAGES)
        if not page_empty(p):
            return p
    return p


def title_of(fn):
    return PAGES[DRAW.index(fn)]


# -- Page: Outlook (flood risk and weather warnings) -----------------------------
def page_outlook():
    frame(title_of(page_outlook))
    y = TOP
    g = data.get("fgs")
    h1 = 188
    card(M, y, CW, h1)
    head(M, y, CW, "Flood Guidance Statement", g["issued"] if g else None)
    if g and fgs_png and g.get("id") == fgs_png_id:
        draw_png(fgs_png, M + 18, y + 46)       # five day maps, VL/L/M/H chips
    elif g:
        days = g["days"]
        if days:
            n = len(days)
            bw = (CW - 36 - (n - 1) * 8) // n
            for i, dd in enumerate(days):
                bx = M + 18 + i * (bw + 8)
                text_mid(dd["d"], bx + bw // 2, y + 60, 15, MUTED, 1)
                rect(bx, y + 74, bw, 46, FGS[dd["r"]], 10)
                text_mid(FGS_NAME[dd["r"]], bx + bw // 2, y + 97, 15, FGS_INK[dd["r"]], 1)
                if dd.get("t"):
                    arrow(bx + bw - 10, y + 60, 6, dd["t"] > 0, MUTED)
        else:
            rect(M + 18, y + 70, 180, 46, FGS[g["r"]], 10)
            text_mid(FGS_NAME[g["r"]] + " risk", M + 108, y + 93, 17, FGS_INK[g["r"]], 1)
        for i, ln in enumerate(wrap(g["h"], 15, CW - 36, 2)):
            text_mid(ln, M + 18, y + 144 + i * 22, 15, BODY)
    else:
        text_mid("The latest statement could not be loaded", M + 18, y + 90, 16, MUTED)

    y += h1 + 12
    h = BOTTOM - y
    met = data.get("met") or []
    card(M, y, CW, h)
    head(M, y, CW, "Met Office warnings", ("%d in force" % data["met_n"]) if met else None)
    ry = y + 48
    room = max(1, (h - 58) // 50)
    rows = met[:room]
    if not rows:
        text_mid("No weather warnings in force", M + 18, ry + 22, 18, BODY)
    for m in rows:
        rect(M + 18, ry + 4, 10, 38, MET[m["c"]], 5)
        name = m["c"].capitalize() + " " + m["h"].lower()
        if m.get("s"):
            name = m["s"] + ": " + name
        whn = m["w"]
        ww = width(whn, 14)
        text_mid(fit(name, 18, CW - 72 - ww), M + 40, ry + 13, 18, INK)
        text_mid(whn, M + CW - 18, ry + 13, 14, MUTED, 2)
        text_mid(fit(m["a"], 15, CW - 60), M + 40, ry + 35, 15, MUTED)
        ry += 50
    if len(met) > room:
        text_mid("and %d more" % (len(met) - room), M + CW - 18, y + 24, 13, MUTED, 2)
    finish()


# -- Page: Weather now (observations map, drawn by the server) -------------------
# The picture is 452x378: the UK on the left, the key and station lists on the
# right, with the panel's top 44 px left blank for these buttons.
OCHIP_W, OCHIP_GAP = 50, 4


def obs_chip_xs():
    return [M + 236 + i * (OCHIP_W + OCHIP_GAP) for i in range(len(OBS_PARAMS))]


def obs_tap(x, y):
    """A tap on a button shows that parameter."""
    global obs_param, content_rev
    if not TOP + 2 <= y <= TOP + 44:
        return False
    for i, cx in enumerate(obs_chip_xs()):
        if cx - 2 <= x <= cx + OCHIP_W + 2:
            if obs_param != i:
                obs_param = i
                content_rev += 1
                if OBS_PARAMS[i] not in obs_jpg:
                    fetch_obs(i)
            return True
    return False


def page_obs():
    frame(title_of(page_obs))
    hit = obs_jpg.get(OBS_PARAMS[obs_param])
    if hit:
        try:
            jpeg.open_RAM(memoryview(hit[1]))
            jpeg.decode(M, TOP, jpegdec.JPEG_SCALE_FULL)
        except Exception as e:
            print("obs", e)
    else:
        card(M, TOP, CW, BOTTOM - TOP)
        text_mid("Weather reports loading", M + 18, TOP + 120, 17, MUTED)
    for i, cx in enumerate(obs_chip_xs()):
        on = i == obs_param
        rect(cx, TOP + 8, OCHIP_W, 30, BRAND7 if on else 0xEEF2F6, 15)
        text_mid(OBS_NAMES[i], cx + OCHIP_W // 2, TOP + 23, 15, WHITE if on else BODY, 1)
    finish()


# -- Page: Rainfall (radar totals, drawn by the server) ---------------------------
def page_rainfall():
    frame(title_of(page_rainfall))
    if accum_jpg:
        try:
            jpeg.open_RAM(memoryview(accum_jpg))
            jpeg.decode(M, TOP, jpegdec.JPEG_SCALE_FULL)
        except Exception as e:
            print("accum", e)
    else:
        card(M, TOP, CW, 120)
        text_mid("Rainfall totals not loaded yet", M + 18, TOP + 60, 17, MUTED)
    finish()


# -- Page: Rivers ---------------------------------------------------------------------
def page_rivers():
    frame(title_of(page_rivers))
    y = TOP
    card(M, y, CW, BOTTOM - y)
    if river_png:
        draw_png(river_png, M + 6, y + 10)
    else:
        text_mid("Map loading", M + 130, y + 180, 16, MUTED, 1)
    rv = data.get("rivers")
    x = M + 270
    text_mid("River levels", x, y + 26, 19, INK)
    text_mid("by catchment", x, y + 48, 14, MUTED)
    if not rv:
        finish()
        return
    counts = rv["n"]
    ry = y + 78
    for b in range(4, -3, -1):
        n = counts[b + 2]
        if not n and b not in (-1, 0, 1):
            continue
        rect(x, ry - 9, 18, 18, BAND_FILL[b], 4)
        ring(x + 9, ry, 0, PALE)
        rect(x, ry - 9, 18, 1, PALE)
        rect(x, ry + 8, 18, 1, PALE)
        rect(x, ry - 9, 1, 18, PALE)
        rect(x + 17, ry - 9, 1, 18, PALE)
        text_mid("%d %s" % (n, BAND_NAME[b].lower()), x + 28, ry, 15, INK if n else MUTED)
        ry += 28
    ry += 10
    text_mid("Highest", x, ry, 14, MUTED)
    ry += 24
    for t in rv["top"][:3]:
        for ln in wrap(t["n"], 15, CW - 270 - 12, 2):
            text_mid(ln, x, ry, 15, INK)
            ry += 20
        ry += 6
    finish()


# -- Page: Rain gauges -------------------------------------------------------------
GAUGE_COLS = ("6 hr", "12 hr", "24 hr")
# The rain gauge table's Met Office scale (raintable.html ACCUM_*).
ACC_FROM = (0.03, 1, 5, 10, 20, 40, 60, 80, 100, 120, 140, 160, 180)
ACC_FILL = (0x3A6CFF, 0x00FF00, 0xFFFF95, 0xFFD563, 0xFF9618, 0xE86100, 0xBA2000,
            0xCC537D, 0xDB92DC, 0xFF02FF, 0xFFFFFF, 0xC8C8C8, 0xBFBF00)
ACC_INK = (WHITE, 0x003300, 0x333333, 0x333333, 0x333333, WHITE, WHITE,
           WHITE, 0x333333, 0x333333, 0x333333, 0x333333, 0x333333)
GCELL_W, GCELL_GAP = 62, 6


def gauge_cols():
    """x of each value column's left edge: shared by drawing and taps."""
    x0 = M + CW - 14 - 3 * GCELL_W - 2 * GCELL_GAP
    return [x0 + i * (GCELL_W + GCELL_GAP) for i in range(3)]


def gauge_rows():
    gt = data.get("gt")
    if gt:
        return gt
    # An older feed: the 24 hour list only.
    return [[g["n"], g["o"], None, None, g["v"]] for g in data.get("gauges") or []]


def gauge_tap(x, y):
    """A tap on a column heading sorts by it."""
    global gauge_sort, content_rev
    if not TOP + 6 <= y <= TOP + 50:
        return False
    for i, cx in enumerate(gauge_cols()):
        if cx - 3 <= x <= cx + GCELL_W + 3:
            if gauge_sort != i:
                gauge_sort = i
                content_rev += 1
            return True
    return False


def page_gauges():
    frame(title_of(page_gauges))
    y = TOP
    card(M, y, CW, BOTTOM - y)
    rows = gauge_rows()
    xs = gauge_cols()
    text_mid("Wettest gauges, mm", M + 16, y + 28, 18, INK)
    for i, cx in enumerate(xs):
        on = i == gauge_sort
        rect(cx, y + 14, GCELL_W, 28, BRAND7 if on else 0xEEF2F6, 14)
        text_mid(GAUGE_COLS[i], cx + GCELL_W // 2, y + 28, 15, WHITE if on else BODY, 1)
    if not rows:
        text_mid("Gauge totals not available", M + 16, y + 90, 17, MUTED)
        finish()
        return
    k = 2 + gauge_sort
    rows = sorted([r for r in rows if r[k] is not None], key=lambda r: -r[k])[:10]
    ry = y + 54
    rh = min(32, (BOTTOM - 10 - ry) // max(1, len(rows)))
    for r in rows:
        cy = ry + rh // 2
        # The gauge, then its county (or network) short, on one row.
        tag = r[5] if len(r) > 5 and r[5] else r[1]
        tw = width(tag, 12)
        text_mid(fit(r[0], 16, xs[0] - M - 30 - tw), M + 16, cy, 16, INK)
        text_mid(tag, xs[0] - 10, cy, 12, MUTED, 2)
        for i, cx in enumerate(xs):
            v = r[2 + i]
            if v is None:
                text_mid("-", cx + GCELL_W // 2, cy, 15, PALE, 1)
                continue
            b = -1
            for j, f in enumerate(ACC_FROM):
                if v >= f:
                    b = j
            if b < 0:
                text_mid("0", cx + GCELL_W // 2, cy, 15, PALE, 1)
                continue
            rect(cx, cy - rh // 2 + 2, GCELL_W, rh - 4, ACC_FILL[b], 6)
            text_mid("%.1f" % v, cx + GCELL_W // 2, cy, 15, ACC_INK[b], 1)
        ry += rh
    finish()


def page_thresholds():
    frame(title_of(page_thresholds))
    y = TOP
    card(M, y, CW, BOTTOM - y)
    th = data.get("th") if data else None
    head(M, y, CW, "Rain over a threshold", "past 24 hours")
    if th is None:
        text_mid("Not available yet", M + 18, y + 70, 17, MUTED)
        finish()
        return
    if not th:
        text_mid("No gauge over a threshold", M + 18, y + 70, 18, BODY)
    ry = y + 48
    rh = 37
    end = BOTTOM - 40
    for i, r in enumerate(th):
        if ry + rh > end and i < len(th):
            text_mid("and %d more" % (len(th) - i), M + 18, ry + 10, 14, MUTED)
            ry += 22
            break
        _k, lv, name, county, hrs, val, mm, when = r
        rect(M + 14, ry + 3, 66, 26, TH_FILL[lv], 8)
        text_mid(TH_WORD[lv], M + 47, ry + 16, 14, TH_INK[lv], 1)
        tag = county or ""
        text_mid(fit(name, 16, CW - 200 - width(tag, 12)), M + 92, ry + 9, 16, INK)
        text_mid(tag, M + CW - 112, ry + 9, 12, MUTED, 2)
        text_mid("%s mm in %d hr, %s" % (val, hrs, when), M + 92, ry + 27, 13, BODY)
        text_mid("%d+" % mm, M + CW - 18, ry + 16, 14, MUTED, 2)
        ry += rh
    text_mid("Heavy: 10 mm in 1 hr, 20 in 3, 30 in 6. Extreme: 30, 40, 50.", M + 18, BOTTOM - 20, 12, MUTED)
    finish()


# -- Page: Weather -----------------------------------------------------------------
def forecast_lines(rain, gusts):
    """The two things worth knowing from the models, as short sentences."""
    out = []
    wet = [r for r in rain if r.get("hi") is not None]
    if wet:
        r = max(wet, key=lambda r: r["hi"])
        if round(r["hi"]) >= 1:
            where = (" in " + r["r"]) if r.get("r") else ""
            out.append((BRAND5, "Wettest: %s, up to %d mm%s" % (r["d"], round(r["hi"]), where)))
        else:
            out.append((BRAND5, "Dry for the next five days"))
    windy = [g for g in gusts if g.get("hi") is not None]
    if windy:
        g = max(windy, key=lambda g: g["hi"])
        col = BAD if g["hi"] >= 70 else 0xC26100 if g["hi"] >= 55 else BODY
        out.append((col, "Windiest: %s, gusts up to %d mph" % (g["d"], g["hi"])))
    return out


def page_weather():
    frame(title_of(page_weather))
    y = TOP
    rain = data.get("rain") or []
    gusts = data.get("gusts") or []

    # What the models say, in two lines.
    h0 = 66
    card(M, y, CW, h0)
    lines = forecast_lines(rain, gusts)
    if not lines:
        text_mid("Model forecasts not available yet", M + 18, y + h0 // 2, 16, MUTED)
    for i, (col, ln) in enumerate(lines[:2]):
        cy = y + 20 + i * 26
        circle(M + 24, cy, 5, col)
        text_mid(fit(ln, 16, CW - 50), M + 38, cy, 16, INK)

    y += h0 + 10
    h1 = 142
    card(M, y, CW, h1)
    head(M, y, CW, "Forecast rain", "mm, wettest region")
    if rain:
        n = len(rain)
        colw = (CW - 36) // n
        topv = max(10, max((r["hi"] or 0) for r in rain))
        base = y + 104
        bh = 40
        for i, r in enumerate(rain):
            cx = M + 18 + i * colw + colw // 2
            lo, hi = r["lo"] or 0, r["hi"] or 0
            hh = max(3, int(bh * hi / topv))
            lh = max(3, int(bh * lo / topv))
            rect(cx - 15, base - hh, 30, hh, BRAND3, 5)
            rect(cx - 15, base - lh, 30, lh, BRAND5, 5)
            v = ("%d" % round(hi)) if round(lo) == round(hi) else ("%d-%d" % (round(lo), round(hi)))
            text_mid(v, cx, base - hh - 12, 15, INK, 1)
            text_mid(r["d"], cx, base + 14, 14, INK, 1)
            text_mid(fit(r["r"], 11, colw - 6), cx, base + 29, 11, MUTED, 1)
    else:
        text_mid("Not available yet", M + 18, y + 80, 16, MUTED)

    y += h1 + 10
    h2 = 84
    card(M, y, CW, h2)
    head(M, y, CW, "Forecast gusts", "mph, any region")
    if gusts:
        n = len(gusts)
        colw = (CW - 36) // n
        for i, gg in enumerate(gusts):
            cx = M + 18 + i * colw + colw // 2
            hi, lo = gg["hi"], gg["lo"]
            col = BAD if (hi or 0) >= 70 else 0xC26100 if (hi or 0) >= 55 else INK
            s = "-" if hi is None else (str(hi) if lo == hi else "%d-%d" % (lo, hi))
            text_mid(s, cx, y + 50, 18, col, 1)
            text_mid(gg["d"], cx, y + 70, 13, MUTED, 1)
    else:
        text_mid("Not available yet", M + 18, y + 56, 16, MUTED)
    text_mid("Ranges are the spread between the models (UKV, ECMWF, Met Office Global, GFS)",
             M + CW // 2, y + h2 + 12, 11, MUTED, 1)

    # Measured, not forecast: kept apart and labelled so.
    y += h2 + 24
    h3 = BOTTOM - y
    rect(M, y, CW, h3, 0xEEF2F6, 14)
    text_mid("Observed, last 24 hours", M + 14, y + 13, 12, MUTED)
    ext = data.get("ext") or {}
    third = (CW - 28) // 3
    for i, (k, label) in enumerate((("gust", "Gust"), ("hot", "Warmest"), ("cold", "Coldest"))):
        x = M + 14 + i * third
        e = ext.get(k)
        if not e:
            text_mid(label + " -", x, y + 30, 13, MUTED)
            continue
        if k == "gust":
            val = "%d mph" % e["v"]
            text_mid(val, x, y + 30, 14, INK)
            vw = width(val, 14)
        else:
            vw = degrees(float(e["v"]), x, y + 30, 14, INK) or 34
        text_mid(fit(e["n"], 11, third - vw - 12), x + vw + 5, y + 31, 11, MUTED)
    finish()


# -- Page: Settings ----------------------------------------------------------------
SET_ROW_H = 40
SEG_W = 288


def seg_box(row, i, n):
    """The screen box of choice i of n on settings row `row`."""
    y = TOP + 12 + row * SET_ROW_H
    x0 = W - M - 12 - SEG_W
    w = SEG_W // n
    return (x0 + i * w, y + 6, w, SET_ROW_H - 12)


def page_settings():
    frame(PAGES[P_SETTINGS])
    card(M, TOP, CW, BOTTOM - TOP)
    for row, (key, label, opts) in enumerate(CHOICES):
        y = TOP + 12 + row * SET_ROW_H
        if row:
            rect(M + 16, y, CW - 32, 1, LINE)
        text_mid(label, M + 18, y + SET_ROW_H // 2, 16, INK)
        n = len(opts)
        bx, by, _w, bh = seg_box(row, 0, n)
        rect(bx, by, SEG_W, bh, TRACK, bh // 2)
        for i, (name, val) in enumerate(opts):
            x, yy, w, h = seg_box(row, i, n)
            on = SET.get(key) == val
            if on:
                rect(x + 2, yy + 2, w - 4, h - 4, NAVY, (h - 4) // 2)
            text_mid(name, x + w // 2, yy + h // 2, 14, WHITE if on else BODY, 1)
    # The other apps: the launcher's menu, once (see autostart_setup.py).
    row = len(CHOICES)
    y = TOP + 12 + row * SET_ROW_H
    rect(M + 16, y, CW - 32, 1, LINE)
    text_mid("Other apps", M + 18, y + SET_ROW_H // 2, 16, INK)
    x, yy, w, h = launcher_box()
    rect(x, yy, w, h, TRACK, h // 2)
    text_mid("Open launcher", x + w // 2, yy + h // 2, 14, BODY, 1)
    rect(M + 16, y + SET_ROW_H + 4, CW - 32, 1, LINE)
    text_mid("floodforecast.co.uk", W // 2, (y + SET_ROW_H + BOTTOM) // 2 + 2, 17, BRAND7, 1)
    finish()


def launcher_box():
    x, y, _w, h = seg_box(len(CHOICES), 0, 1)
    return (x, y, SEG_W, h)


def open_launcher():
    """Back to the Presto's app menu: a note in RAM tells main.py to show its
    menu once instead of starting this app, then a reset."""
    try:
        with open("/ramfs/stay.txt", "w") as f:
            f.write("1")
    except OSError:
        pass
    for i in range(7):
        try:
            presto.set_led_rgb(i, 0, 0, 0)
        except Exception:
            pass
    machine.reset()


def settings_tap(x, y):
    """A tap on the settings page: True if it changed a setting."""
    global radar_dirty
    if in_box(x, y, launcher_box()):
        open_launcher()
    for row, (key, _label, opts) in enumerate(CHOICES):
        for i, (_name, val) in enumerate(opts):
            if in_box(x, y, seg_box(row, i, len(opts))):
                if SET.get(key) != val:
                    SET[key] = val
                    save_settings()
                    if key in ("kind", "hours"):
                        radar_dirty = True
                    backlight(force=True)
                return True
    return False


DRAW = (page_radar, page_obs, page_gauges, page_overview, page_warnings, page_outlook, page_briefing, page_briefing2, page_rivers,
        page_rainfall, page_thresholds, page_weather, page_settings)


def message(title, lines):
    display.set_pen(pen(SEA))
    display.clear()
    rect(0, 0, W, 62, NAVY)
    text_mid("Flood Watch", M + 4, 31, 26, WHITE)
    card(M, 140, CW, 200)
    text_mid(title, W // 2, 186, 24, INK, 1)
    for i, ln in enumerate(lines):
        text_mid(fit(ln, 16, CW - 40), W // 2, 232 + i * 28, 16, MUTED, 1)
    presto.update()


def draw_cached(p):
    """An information page: copied from its slot when nothing on it has
    changed (only the top bar is drawn again), else drawn and kept."""
    hit = page_cache.get(p)
    if hit and hit[1] == content_rev:
        page_cache[p] = page_cache.pop(p)       # now the newest
        show_slot(hit[0])
        header(PAGES[p])
        finish()
        return
    DRAW[p]()
    slot = hit[0] if hit else take_slot()
    if hit:
        page_cache.pop(p)
    if slot is not None:
        memoryview(_slots[slot])[:] = MAIN
        page_cache[p] = [slot, content_rev]


def prerender(p):
    """Draw page p into its slot without showing it, if it is out of date."""
    global page
    hit = page_cache.get(p)
    if hit and hit[1] == content_rev or not data:
        return
    slot = hit[0] if hit else take_slot()
    if slot is None:
        return
    page_cache.pop(p, None)
    shown = page
    page = p
    try:
        DRAW[p]()       # into the drawing buffer, not shown until the next update
        memoryview(_slots[slot])[:] = MAIN
        page_cache[p] = [slot, content_rev]
    except Exception as e:
        print("prerender", p, e)
        give_slot(slot)
    finally:
        page = shown


def draw():
    if not data and page not in (P_RADAR, P_SETTINGS):
        lines = ["Connecting to Wi-Fi" if not wifi_ok() else "Asking floodforecast.co.uk"]
        if last_error:
            lines.append(last_error)
        if fetch_fail:
            lines.append("Retrying, attempt %d" % (fetch_fail + 1))
        message("Getting the latest", lines)
        return
    try:
        if page in (P_RADAR, P_SETTINGS):
            DRAW[page]()
        else:
            draw_cached(page)
    except Exception as e:      # one bad field must not blank the screen
        message("Could not draw this page", [str(e)[:60]])
        print("draw error", page, repr(e))
        return
    presto.update()


# -- LEDs and backlight -------------------------------------------------------------
def worst_level():
    best, rank = None, 0
    for e in (data or {}).get("events") or []:
        r = RANK.get(e[1], 0)
        if r > rank:
            best, rank = e[1], r
    return best


def leds(nowms):
    rgb, k = None, 0
    if SET["leds"]:
        if toast_on():
            rgb = LED_RGB.get(toast[0], (255, 0, 0))
            k = 1.0 if (nowms // 250) % 2 == 0 else 0.0
        else:
            lv = worst_level()
            rgb = LED_RGB.get(lv)
            k = 0.18
            if RANK.get(lv, 0) >= 3:
                k = 0.12 + 0.2 * (0.5 + 0.5 * math.sin(nowms / 600))
    if not rgb:
        rgb, k = (0, 0, 0), 0
    for i in range(7):
        presto.set_led_rgb(i, int(rgb[0] * k), int(rgb[1] * k), int(rgb[2] * k))


_backlight = None


def backlight(force=False):
    global _backlight
    level = SET["bright"] / 100
    t = now_secs()
    if SET["night"] and t is not None:
        h = t // 3600
        start, end = NIGHT_HOURS
        if h >= start or h < end:
            level = min(level, NIGHT_LEVEL)
    if force or level != _backlight:
        presto.set_backlight(level)
        _backlight = level


# -- Main loop ----------------------------------------------------------------------
LOG_FILE = "/flood_watch_log.txt"


def log_start():
    """One line per start in /flood_watch_log.txt: why the board last reset
    (a watchdog reset means the app had stopped, or the board had crashed).
    Kept to the last 60 lines."""
    try:
        cause = {machine.PWRON_RESET: "power on", machine.WDT_RESET: "watchdog"}.get(
            machine.reset_cause(), "reset %d" % machine.reset_cause())
    except Exception:
        cause = "unknown"
    try:
        try:
            lines = open(LOG_FILE).read().split(chr(10))[-59:]
        except OSError:
            lines = []
        n = sum(1 for ln in lines if ln.startswith("start"))
        lines.append("start %d: %s, uptime %d ms" % (n + 1, cause, time.ticks_ms()))
        with open(LOG_FILE, "w") as f:
            f.write(chr(10).join(ln for ln in lines if ln))
    except Exception as e:
        print("log", e)
    print("start:", cause)


def main():
    """Run, and if anything goes wrong, show it and start again rather than
    stop. The watchdog restarts the board if the loop ever stops."""
    global wdt, req_timeout
    import os
    log_start()
    load_seen()
    try:
        os.stat("/nowdt")       # left by presto/update_board.ps1 while it copies files
        print("watchdog off: /nowdt")
    except OSError:
        try:
            for ms in WDT_MS:
                try:
                    wdt = machine.WDT(timeout=ms)
                    if ms < 12000:
                        req_timeout = 6
                    break
                except ValueError:
                    pass
        except Exception as e:
            print("no watchdog", e)
    while True:
        try:
            run()
        except KeyboardInterrupt:
            raise
        except MemoryError:
            gc.collect()
        except Exception as e:
            print("run error", repr(e))
            try:
                message("Restarting", [str(e)[:60]])
            except Exception:
                pass
            for _ in range(10):
                feed_wdt()
                time.sleep_ms(200)


draw_ms = [200, 470]         # radar step draw time: decoded frame, frame from JPEG


def run():
    global page, radar_idx, obs_param, content_rev
    backlight(force=True)
    message("Flood Watch", ["Starting up"])
    fetch()
    fetch_radar(show=True)
    fetch_rivers()
    fetch_accum()
    fetch_obs()
    draw()
    nowms = time.ticks_ms()
    next_fetch = time.ticks_add(nowms, (REFRESH_S if data else 15) * 1000)
    next_step = time.ticks_add(nowms, DWELL_MS[SET["speed"]])
    last_touch = last_cycle = nowms
    last_minute = -1
    had_toast = False
    touch = presto.touch
    down = None                 # (x, y, ms) where the finger went down
    last_xy = (0, 0)
    while True:
        touch.poll()
        nowms = time.ticks_ms()
        redraw = False

        if touch.state:
            last_xy = (touch.x, touch.y)
            if down is None:
                down = (touch.x, touch.y, nowms)
        elif down is not None:
            dx, dy = last_xy[0] - down[0], last_xy[1] - down[1]
            x, y = down[0], down[1]
            down = None
            last_touch = last_cycle = nowms
            redraw = True
            if abs(dx) > 24 or abs(dy) > 24:
                if abs(dx) > abs(dy):
                    page = step_page(page, 1 if dx < 0 else -1)
                else:
                    redraw = False
            elif bell_hit and bell_hit[0] <= x <= bell_hit[2] and bell_hit[1] <= y <= bell_hit[3]:
                page = DRAW.index(page_thresholds)   # the alarm bell
            elif y < 62 and page != P_RADAR:
                page = P_RADAR                  # the top bar is home
            elif page == P_SETTINGS:
                redraw = settings_tap(x, y)
            elif page == P_RADAR and radar_tap(x, y):
                pass
            elif DRAW[page] is page_gauges and gauge_tap(x, y):
                pass
            elif DRAW[page] is page_obs and obs_tap(x, y):
                pass
            elif DRAW[page] is page_overview and overview_tap(x, y) is not None:
                page = overview_tap(x, y)
            else:
                page = step_page(page, 1 if x > W // 3 else -1)
            if DRAW[page] is page_thresholds:
                mark_seen()             # opened by the reader: the bell goes back to normal

        # When nobody is touching it.
        idle = time.ticks_diff(nowms, last_touch) // 1000
        if idle >= HOME_S:
            if SET["idle"] == 0 and page != P_RADAR:
                page = P_RADAR
                redraw = True
            elif SET["idle"] == 2 and time.ticks_diff(nowms, last_cycle) >= CYCLE_S * 1000:
                page = step_page(page, 1)          # every page but Settings
                if page == P_SETTINGS:
                    page = step_page(page, 1)
                if DRAW[page] is page_obs:
                    # Each visit shows the next of the maps that have loaded.
                    for _ in OBS_PARAMS:
                        obs_param = (obs_param + 1) % len(OBS_PARAMS)
                        if OBS_PARAMS[obs_param] in obs_jpg:
                            break
                    content_rev += 1
                last_cycle = nowms
                redraw = True

        # Downloads stop everything for about a second each, so none starts
        # while a finger is down or in the few seconds after a touch.
        busy = down is not None or idle < 6
        if radar_dirty and not busy:
            fetch_radar(show=page == P_RADAR)
            next_step = time.ticks_add(time.ticks_ms(), DWELL_MS[SET["speed"]])
            redraw = True
        if time.ticks_diff(nowms, next_fetch) >= 0 and not busy:
            fetch()
            if radar_behind():
                fetch_radar()
            fetch_rivers()
            fetch_accum()
            fetch_fgsmap()
            fetch_obs()
            fetch_obs()
            gc.collect()
            next_fetch = time.ticks_add(time.ticks_ms(), (REFRESH_S if not fetch_fail else 30) * 1000)
            redraw = True

        # The loop: a frame every step, holding on the latest.
        if page == P_RADAR and radar_frames and down is None and time.ticks_diff(nowms, next_step) >= 0:
            radar_idx = (radar_idx + 1) % len(radar_frames)
            last = radar_idx == len(radar_frames) - 1
            # Even pace: a decoded frame draws in ~200 ms, one from its JPEG
            # in ~450 ms, so each step starts early by however long the next
            # frame is expected to take (measured as it plays), and every
            # frame reaches the screen the same time after the one before.
            t0 = time.ticks_ms()
            draw()
            backlight()
            redraw = False
            shown = time.ticks_ms()
            kind = 0 if radar_frames[radar_idx].get("slot") is not None else 1
            draw_ms[kind] = (draw_ms[kind] * 3 + time.ticks_diff(shown, t0)) // 4
            if last:
                next_step = time.ticks_add(shown, DWELL_MS[SET["speed"]] - draw_ms[0])
                prerender(1)        # the Overview, in the pause on the latest frame
            else:
                nxt = radar_frames[(radar_idx + 1) % len(radar_frames)]
                slow = any(f.get("slot") is None for f in radar_frames)
                pace = max(STEP_MS[SET["speed"]], draw_ms[1] + 40) if slow else STEP_MS[SET["speed"]]
                expect = draw_ms[0 if nxt.get("slot") is not None else 1]
                next_step = time.ticks_add(shown, max(10, pace - expect))

        t = now_secs()
        minute = t // 60 if t is not None else -1
        if minute != last_minute:
            last_minute = minute
            redraw = True
        on = bool(toast_on())
        if on != had_toast:
            had_toast = on
            redraw = True
        if redraw:
            draw()
            backlight()
        leds(time.ticks_ms())
        feed_wdt()
        time.sleep_ms(10)


main()
