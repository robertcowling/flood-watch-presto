# Flood Watch for the Pimoroni Presto

A desk display of the UK flood and weather picture for the
[Pimoroni Presto](https://shop.pimoroni.com/products/presto) (480x480, MicroPython).
It reads [floodforecast.co.uk](https://floodforecast.co.uk), which does the wording,
ranking and picture sizing, so the device only draws.

**This is not a warning service.** Data can be late, wrong or missing. For decisions
about safety, use the official warnings from the Met Office, Environment Agency,
Natural Resources Wales and SEPA.

## What it shows

The home screen is a rain radar loop. Down the left are the flood warning counts,
the Flood Guidance Statement (FGS) and the highest Met Office weather warning in
force (NSWWS). Tap or swipe for the other pages:
Weather now, Rain gauges, Thresholds, Flood warnings (a map of every warning in force),
Outlook, Briefing, Rivers, Radar accum, Forecast (three days of forecast
rain: UKV for the first two, ECMWF after) and Settings. Tap the left third to go back, or the
top bar to go home.

The rear lights glow steadily in the colour of the most serious warning in force;
they never flash. A new or raised warning, or a rain gauge newly over a heavy or
extreme threshold, gets a banner on screen for 30 seconds instead. An amber bell in
the top bar marks threshold crossings you have not yet looked at; tap it to open the
Thresholds page.

Page headers are set in [Outfit](https://github.com/Outfitio/Outfit-Fonts), from
`Outfit-Medium.af` on the board (SIL Open Font Licence, see `presto/Outfit-OFL.txt`),
with body text in the firmware's own Roboto.

## Install

You need a Presto running Pimoroni's MicroPython firmware (developed on MicroPython
1.26), a USB cable and a Wi-Fi network.

### 1. Copy the app and its header font

With [Thonny](https://thonny.org): open `presto/flood_display.py` and save it to the
board as `flood_display.py`, then upload `presto/Outfit-Medium.af` to the board's
root (View, Files, right-click, Upload to /).

Or with `mpremote`:

```
mpremote cp presto/flood_display.py :flood_display.py
mpremote cp presto/Outfit-Medium.af :Outfit-Medium.af
```

### 2. Set up Wi-Fi

On Windows, close Thonny and run this, changing `COM3` to your board's port:

```
powershell -ExecutionPolicy Bypass -File presto\set_wifi.ps1 -Port COM3
```

On other systems, create `secrets.py` on the board:

```python
WIFI_SSID = "your network name"
WIFI_PASSWORD = "your password"
```

Then reset the board and choose Flood Watch from the launcher.

## Start at power-up (optional)

Run `presto/autostart_setup.py` once on the board:

```
mpremote run presto/autostart_setup.py
```

It adds a few lines to the stock launcher and keeps the original as
`/main_original.py`. To get the menu once, use **Open launcher** on the Settings
page. To turn autostart off, delete `/autostart.txt`.

## Update

The app restarts the board if it stops for a few seconds, which can interrupt a
copy. On Windows, this script handles that:

```
powershell -ExecutionPolicy Bypass -File presto\update_board.ps1 -Port COM3
```

It copies `flood_display.py` and `Outfit-Medium.af` by default.

## Troubleshooting

- **"Wi-Fi: no connection"**: check the name and password in `secrets.py`. The
  Presto joins 2.4 GHz networks only.
- **The script cannot open the port**: close Thonny or anything else using it, and
  check the port number in Device Manager.
- **The board does not answer**: unplug it, plug it back in and try again.
- **The time at the top says "late"**: the data is old. Check the Wi-Fi and that
  floodforecast.co.uk is up.

## Security

- Your Wi-Fi password is stored only on the board, in `secrets.py`, as plain text.
- The board's software does not check HTTPS certificates, so someone who controls
  your network could show false data on the display.

## Data credits

Served by floodforecast.co.uk, using:

- Met Office warnings, Crown copyright, Open Government Licence v3.0
- Met Office radar and model data, British Crown copyright, CC BY-SA 4.0
- Modified EUMETSAT Meteosat imagery
- ECMWF forecast data
- Environment Agency data, Open Government Licence
- Natural Resources Wales information, (c) Natural Resources Wales and Database Right
- SEPA data, (c) Scottish Environment Protection Agency, Open Government Licence
- The Flood Guidance Statement from the Flood Forecasting Centre

The feed is provided as is and may change or stop. It is updated more often than
this repository.

## Licence

The code is under the MIT licence (see `LICENSE`). The data is not: it stays under
its providers' terms.
