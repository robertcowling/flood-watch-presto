"""Run once on the Presto (over the REPL) to start Flood Watch at power-up.

It adds a few lines to the stock launcher, /main.py, just after the launcher's
own "launch an app" check, and writes /autostart.txt naming the app. A copy
of the original is kept as /main_original.py. Running it again changes
nothing.

At power-up the launcher then imports the app named in /autostart.txt instead
of drawing its menu. If the app crashes the menu appears as before. The app's
Settings page has "Open launcher", which leaves /ramfs/stay.txt (RAM, cleared
at power-off) and resets, so the menu shows once. Delete /autostart.txt to
turn this off.
"""
import os

MARK = "# Flood Watch autostart"
BLOCK = '''
%s
try:
    os.remove("/ramfs/stay.txt")
except OSError:
    try:
        with open("/autostart.txt") as _f:
            _auto = _f.readline().strip()
        if _auto.endswith(".py"):
            __import__(_auto[:-3])
    except Exception as _e:
        print("autostart:", _e)
''' % MARK
ANCHOR = '    __import__(result[:-3])\n'

src = open("/main.py").read()
if MARK in src:
    print("already set up")
elif ANCHOR not in src:
    print("main.py is not the stock launcher: nothing changed")
else:
    try:
        os.stat("/main_original.py")
    except OSError:
        with open("/main_original.py", "w") as f:
            f.write(src)
    i = src.index(ANCHOR) + len(ANCHOR)
    with open("/main.py", "w") as f:
        f.write(src[:i] + BLOCK + src[i:])
    print("main.py updated")
with open("/autostart.txt", "w") as f:
    f.write("flood_display.py\n")
print("autostart: flood_display.py")
