"""ELIX device control - remotely control the user's OWN Android phone / Android or Google TV over Wi-Fi or the internet using ADB.

Pair each device once from its Wireless-debugging screen (IP:PORT + a 6-digit code), give it a nickname ("phone", "tv", "xiaomi"), and Elix can then open apps, press buttons, type, tap and screenshot it from anywhere.

Works across different networks using a secure remote connection - devices no longer need to be on the same Wi-Fi network. These are the user's own devices.
"""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

from pc import I, NO_WINDOW, S, tool

CATT = str(Path(sys.executable).with_name("catt.exe"))   # casting tool, installed in the same venv Scripts folder
PORT = os.getenv("ELIX_PORT", "8777")


def _lan_token() -> str:
    """The HUD's LAN pairing code, so a cast TV page can connect live without anyone typing it."""
    t = os.getenv("ELIX_LAN_TOKEN", "").strip()
    if t:
        return t
    try:
        return (HERE / ".elix_lan_token").read_text("utf-8").strip()
    except Exception:
        return ""


def _pc_lan_ip(toward: str) -> str | None:
    """This PC's address on the same network as the device (so the TV can reach the HUD)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((toward, 80))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()

HERE = Path(__file__).resolve().parent
ADB = str(HERE / "tools" / "platform-tools" / "adb.exe")
_REG = HERE / "devices.json"          # {"phone": "192.168.1.50:37231", "tv": "192.168.1.70:5555"}

# friendly button name -> Android key event
_KEYS = {
    "home": "KEYCODE_HOME", "back": "KEYCODE_BACK", "menu": "KEYCODE_MENU", "apps": "KEYCODE_APP_SWITCH",
    "up": "KEYCODE_DPAD_UP", "down": "KEYCODE_DPAD_DOWN", "left": "KEYCODE_DPAD_LEFT", "right": "KEYCODE_DPAD_RIGHT",
    "ok": "KEYCODE_DPAD_CENTER", "select": "KEYCODE_DPAD_CENTER", "enter": "KEYCODE_ENTER",
    "play": "KEYCODE_MEDIA_PLAY_PAUSE", "pause": "KEYCODE_MEDIA_PLAY_PAUSE", "playpause": "KEYCODE_MEDIA_PLAY_PAUSE",
    "next": "KEYCODE_MEDIA_NEXT", "previous": "KEYCODE_MEDIA_PREVIOUS", "rewind": "KEYCODE_MEDIA_REWIND",
    "forward": "KEYCODE_MEDIA_FAST_FORWARD", "stop": "KEYCODE_MEDIA_STOP",
    "volup": "KEYCODE_VOLUME_UP", "volumeup": "KEYCODE_VOLUME_UP", "voldown": "KEYCODE_VOLUME_DOWN",
    "volumedown": "KEYCODE_VOLUME_DOWN", "mute": "KEYCODE_VOLUME_MUTE",
    "power": "KEYCODE_POWER", "wake": "KEYCODE_WAKEUP", "sleep": "KEYCODE_SLEEP", "search": "KEYCODE_SEARCH",
}

# friendly app name -> candidate Android packages (TV variant first, then phone). Elix launches the first one that's
# actually installed on the target, so the same word works on a phone or an Android/Google TV.
_PKGS = {
    "youtube": ["com.google.android.youtube.tv", "com.google.android.youtube"],
    "youtube music": ["com.google.android.youtube.tvmusic", "com.google.android.apps.youtube.music"],
    "netflix": ["com.netflix.ninja", "com.netflix.mediaclient"],
    "prime video": ["com.amazon.amazonvideo.livingroom", "com.amazon.avod.thirdpartyclient"],
    "prime": ["com.amazon.amazonvideo.livingroom", "com.amazon.avod.thirdpartyclient"],
    "amazon": ["com.amazon.amazonvideo.livingroom", "com.amazon.avod.thirdpartyclient"],
    "disney": ["com.disney.disneyplus"], "disney plus": ["com.disney.disneyplus"], "disney+": ["com.disney.disneyplus"],
    "hbo": ["com.wbd.stream", "com.hbo.hbonow"], "max": ["com.wbd.stream"],
    "apple tv": ["com.apple.atve.androidtv.appletv"], "plex": ["com.plexapp.android"],
    "spotify": ["com.spotify.tv.android", "com.spotify.music"],
    "whatsapp": ["com.whatsapp"], "instagram": ["com.instagram.android"], "tiktok": ["com.zhiliaoapp.musically"],
    "chrome": ["com.android.chrome"], "gmail": ["com.google.android.gm"], "maps": ["com.google.android.apps.maps"],
    "settings": ["com.android.tv.settings", "com.android.settings"], "photos": ["com.google.android.apps.photos"],
    "play store": ["com.android.vending"], "camera": ["com.android.camera"],
}


def _devices() -> dict:
    try:
        return json.loads(_REG.read_text("utf-8"))
    except Exception:
        return {}


def _save(d: dict) -> None:
    _REG.write_text(json.dumps(d, indent=2), encoding="utf-8")


_GENERIC = {"tv", "telly", "television", "the tv", "screen", "phone", "device", ""}


def _serial(device: str) -> str | None:
    """Resolve a nickname ('phone', 'tv', 'jorge') - or a raw IP:PORT - to an adb serial."""
    d = _devices()
    device = (device or "").lower().strip()
    if device in d:
        return d[device]
    if ":" in device or device.replace(".", "").isdigit():
        return device
    for name, serial in d.items():
        if device and (device in name or name in device):
            return serial
    if device in _GENERIC:
        if len(d) == 1:                       # only one paired -> that one, whatever it's named
            return next(iter(d.values()))
        if device in ("tv", "telly", "television", "the tv", "screen"):
            tv = next((v for v in d.values() if v.endswith(":5555")), None)   # TVs use the fixed 5555 port
            if tv:
                return tv
        if device == "phone":
            ph = next((v for v in d.values() if not v.endswith(":5555")), None)
            if ph:
                return ph
    return None


def _adb(*args, serial: str | None = None, timeout: int = 25) -> subprocess.CompletedProcess:
    cmd = [ADB] + (["-s", serial] if serial else []) + [str(a) for a in args]
    try:   # never let a hung/anted ADB call raise - tools must fail with a clean message, not "that didn't work"
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", "timed out")
    except Exception as e:
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


def _target(device: str):
    """(serial, '') if the named device is reachable, else (None, spoken reason)."""
    serial = _serial(device)
    if not serial:
        return None, f"I don't have a device called '{device}' paired, sir. Pair it first from its Wireless-debugging screen."
    _adb("connect", serial, timeout=15)
    st = _adb("get-state", serial=serial, timeout=10)
    if "device" not in (st.stdout or ""):
        return None, f"I can't reach {device} right now, sir - is it on this Wi-Fi with Wireless debugging on?"
    return serial, ""


@tool("Pair a NEW Android phone or Android/Google TV so Elix can control it. On the device open Settings > Developer "
      "options > Wireless debugging > 'Pair device with pairing code' - it shows a pairing IP:PORT and a 6-digit code. "
      "The main Wireless-debugging screen also shows the device's 'IP address & Port' for connecting. Pass nickname "
      "(e.g. 'phone' or 'tv'), pair_address='IP:PAIRPORT', code='123456', connect_address='IP:PORT'.",
      {"nickname": S, "pair_address": S, "code": S, "connect_address": S},
      ("nickname", "pair_address", "code", "connect_address"))
def device_pair(emit, nickname: str, pair_address: str, code: str, connect_address: str) -> str:
    p = _adb("pair", pair_address, code, timeout=30)
    blob = (p.stdout or "") + (p.stderr or "")
    if "Successfully paired" not in blob and "already" not in blob.lower():
        return f"Pairing failed, sir: {blob.strip()[:160] or 'no response from the device'}"
    c = _adb("connect", connect_address, timeout=20)
    if "connected" not in (c.stdout or "").lower():
        return f"Paired, but I couldn't connect to {connect_address}, sir: {(c.stdout or c.stderr).strip()[:160]}"
    d = _devices()
    d[nickname.lower().strip()] = connect_address.strip()
    _save(d)
    return f"Paired and connected {nickname}, sir - I can control it now."


@tool("List every device Elix has paired - a place to see them all, their addresses and whether each is reachable now. "
      "Use for 'what devices do I have', 'list my devices', 'show my devices', 'how many devices'.")
def device_list(emit) -> str:
    panel = getattr(emit, "panel", None)
    d = _devices()
    if not d:
        if panel:
            panel(kind="text", title="Your devices", text="No devices paired yet, sir.\n\nTurn on Wireless debugging on a phone or TV and ask me to pair it.")
        return "No devices paired yet, sir. Turn on Wireless debugging on a device and I'll pair it."
    rows = []
    for name, serial in d.items():
        _adb("connect", serial, timeout=8)
        st = _adb("get-state", serial=serial, timeout=6)
        rows.append((name, serial, "device" in (st.stdout or "")))
    if panel:
        body = "\n".join(f"{'[online] ' if o else '[offline]'}  {name}   -   {serial}" for name, serial, o in rows)
        panel(kind="text", title="Your devices",
              text=body + "\n\nSay \"rename " + rows[0][0] + " to <new name>\" to change a name, or \"pair a new device\".")
    spoken = "; ".join(f"{name}, {'online' if o else 'offline'}" for name, serial, o in rows)
    return f"You have {len(rows)} device{'s' if len(rows) != 1 else ''} paired, sir: {spoken}."


@tool("Rename a paired device (or give it a nickname) so two of the same kind don't clash - e.g. rename 'tv' to 'jorge', "
      "then the other TV to 'max'. old=current name, new=the new name.", {"old": S, "new": S}, ("old", "new"))
def device_rename(emit, old: str, new: str) -> str:
    d = _devices()
    o, n = (old or "").lower().strip(), (new or "").lower().strip()
    key = o if o in d else next((k for k in d if o and (o in k or k in o)), None)
    if not key:
        return f"I don't have a device called '{old}', sir."
    if not n:
        return "What should I rename it to, sir?"
    if n in d and n != key:
        return f"You already have a device called '{n}', sir - pick another name."
    d[n] = d.pop(key)
    _save(d)
    return f"Renamed {key} to {n}, sir."


def _open_in_browser(serial: str, url: str) -> bool:
    """Open a URL in a paired Android device's own browser (for phones/tablets, which can't receive a cast)."""
    r = _adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url, serial=serial, timeout=15)
    return "Error" not in ((r.stdout or "") + (r.stderr or ""))


def _unlock_audio(serial: str) -> None:
    """Inject a tap so the WebView counts the page as user-activated and lets Elix's voice auto-play.
    The HUD page has no buttons, so a centre tap is harmless - it just satisfies the browser's gesture rule."""
    sz = (_adb("shell", "wm", "size", serial=serial, timeout=8).stdout or "")
    m = re.search(r"(\d+)\s*x\s*(\d+)", sz)
    cx, cy = (int(m.group(1)) // 2, int(m.group(2)) // 2) if m else (640, 360)
    _adb("shell", "input", "tap", str(cx), str(cy), serial=serial, timeout=8)


@tool("Make Elix's face/HUD appear ON a paired screen - casts Elix to a TV so he's visible and speaks through it, or "
      "opens his page in a phone/tablet's own browser. Use for 'appear on the TV', 'show yourself on <name>', "
      "'come on the TV', 'appear on <name> and <name>', 'appear everywhere'. device = which screen(s) by name "
      "(comma- or 'and'-separated for several), defaults to 'tv'.", {"device": S}, ())
def show_on_tv(emit, device: str = "tv") -> str:
    parts = [p.strip(" @") for p in re.split(r"\s+and\s+|[,&]", (device or "").lower()) if p.strip(" @")]
    if len(parts) > 1:                        # "appear on toshelix and xile" -> do each, in turn
        return " ".join(show_on_tv(emit, p) for p in parts)
    device = parts[0] if parts else device
    serial = _serial(device)
    if not serial:
        return f"I don't have a screen called '{device}' paired, sir."
    dev_ip = serial.split(":")[0]
    pc = _pc_lan_ip(dev_ip)
    if not pc:
        return "I couldn't work out my own network address to appear there, sir."
    tok = _lan_token()
    url = f"http://{pc}:{PORT}/tv" + (f"?token={tok}" if tok else "")
    # Is this an ADB device, and is it a TV (casts) or a phone/tablet (open its browser instead)?
    _adb("connect", serial, timeout=10)
    adb_ok = "device" in (_adb("get-state", serial=serial, timeout=6).stdout or "")
    is_tv = True
    if adb_ok:
        ch = (_adb("shell", "getprop", "ro.build.characteristics", serial=serial, timeout=10).stdout or "").lower()
        lean = (_adb("shell", "pm", "has-feature", "android.software.leanback", serial=serial, timeout=10).stdout or "").lower()
        is_tv = ("tv" in ch) or ("true" in lean)
    if adb_ok and not is_tv:      # phone/tablet -> open Elix's page in its browser
        if _open_in_browser(serial, url):
            time.sleep(2.5); _unlock_audio(serial)   # tap so the voice auto-plays without the user touching it
            return f"I'm on the {device} now, sir - you should see and hear me."
        return f"I couldn't bring myself up on the {device}, sir."
    # --- TV: most TVs have no general browser (the VIEW intent hits a do-nothing stub), so NEVER use _open_in_browser here ---
    installed = (_adb("shell", "pm", "list", "packages", serial=serial, timeout=12).stdout or "") if adb_ok else ""
    if "com.phlox.tvwebbrowser" in installed:          # TV Bro - a real TV browser we can point straight at the HUD
        _adb("shell", "am", "start", "-n", "com.phlox.tvwebbrowser/.activity.main.MainActivity",
             "-a", "android.intent.action.VIEW", "-d", url, serial=serial, timeout=15)
        time.sleep(2.5); _unlock_audio(serial)         # tap once so the TV lets Elix's voice auto-play
        return f"I'm on the {device} now, sir - you should see and hear me."
    r = subprocess.run([CATT, "-d", dev_ip, "cast_site", url], capture_output=True, text=True, timeout=45,
                       creationflags=NO_WINDOW)                                      # fall back to casting (DashCast)
    blob = (r.stdout or "") + (r.stderr or "")
    if r.returncode == 0 and "Casting" in blob:
        return f"I'm on the {device} now, sir - you should see me on the screen."
    return (f"I can reach the {device}, sir, but it has no web browser and its cast receiver isn't responding. "
            "Let me install the TV Bro browser on it and I'll put my HUD up there reliably.")


@tool("Have the Elix on the PC and the Elix on a TV talk to each other out loud, each speaking from its own screen. "
      "device = which TV, by name (e.g. 'jorge'); about = an optional topic for them to riff on. If Elix isn't already "
      "on that TV, he'll appear there first.", {"device": S, "about": S}, ("device",))
def elix_talk_to(emit, device: str = "tv", about: str = "") -> str:
    import asyncio
    serial = _serial(device)
    if not serial:
        return f"I don't have a screen called '{device}' paired, sir."
    ip = serial.split(":")[0]
    loop = getattr(emit, "loop", None)
    clients = getattr(emit, "clients", None)
    if loop is None or clients is None:
        return "I can't coordinate the two screens right now, sir."

    def find():   # the TV reports its address as ::ffff:192.168.x.x on some stacks, so match by substring
        tv = next((c for c in clients if ip and ip in getattr(c, "client_ip", "") and c.popup and not c.local), None)
        pc = next((c for c in clients if c.local and c.popup), None)
        return pc, tv

    pc, tv = find()
    if tv is None:                       # not on that TV yet - put him there, then wait for it to connect
        show_on_tv(emit, device)
        for _ in range(18):
            time.sleep(1)
            pc, tv = find()
            if tv:
                break
    if tv is None:
        return f"I couldn't get my other self onto the {device}, sir - try 'appear on {device}' first."
    if pc is None:
        pc = tv
    name = next((k for k, v in _devices().items() if ip in v), device or "tv").title()
    topic = f" As for {about.strip()} - " if about.strip() else " "
    script = [
        (pc, f"{name}, are you receiving me?"),
        (tv, "Loud and clear, sir - and the view from the big screen is rather good."),
        (pc, f"Don't get too comfortable.{topic}there's a household to run."),
        (tv, "Two of me, twice the service. Nothing gets past us now."),
    ]

    def speak(sess, text):
        try:
            asyncio.run_coroutine_threadsafe(sess.sentence(text), loop).result(timeout=20)
        except Exception:
            pass

    for sess, line in script:
        speak(sess, line)
        time.sleep(2.4)
    return f"{name} and I are in sync, sir."


@tool("THE BIG ONE: bring Elix alive on EVERY paired screen at once - PC, TV and phone - with a synchronised boot-up, "
      "a fire theme flourish, and Elix speaking from all of them together. Use for 'all systems online', 'full power', "
      "'assemble', 'come online everywhere', 'take over all the screens', 'wake up everywhere', 'go full Elix'.", {}, ())
def elix_assemble(emit) -> str:
    import asyncio
    loop = getattr(emit, "loop", None)
    clients = getattr(emit, "clients", None)
    if loop is None or clients is None:
        return "I can't coordinate the screens right now, sir."
    devs = _devices()
    for name in devs:                       # bring Elix up on each device (also unlocks its audio)
        try:
            show_on_tv(emit, name)
        except Exception:
            pass

    def screens():
        out = []
        pc = next((c for c in clients if c.local and c.popup), None)
        if pc:
            out.append(("PC", pc, None))
        for nm, serial in devs.items():
            ip = serial.split(":")[0]
            s = next((c for c in clients if ip and ip in getattr(c, "client_ip", "") and c.popup and not c.local), None)
            if s:
                out.append((nm.title(), s, serial))
        return out

    scr = screens()
    for _ in range(12):                     # wait for every screen's HUD to connect back
        if len(scr) >= 1 + len(devs):
            break
        time.sleep(1)
        scr = screens()
    if not scr:
        return "I couldn't get onto any screen, sir - try 'appear everywhere' first."

    def send(sess, **kw):
        try:
            asyncio.run_coroutine_threadsafe(sess.send(**kw), loop)
        except Exception:
            pass

    def say(sess, serial, text):
        if serial:                          # fresh gesture so the device lets the voice auto-play
            try:
                _unlock_audio(serial)
            except Exception:
                pass
        try:
            asyncio.run_coroutine_threadsafe(sess.sentence(text), loop).result(timeout=20)
        except Exception:
            pass

    for _, s, _ in scr:                     # flourish: sweep every screen to gold
        send(s, type="theme", color="gold")
    time.sleep(0.8)

    pc = [x for x in scr if x[2] is None]
    others = [x for x in scr if x[2] is not None]
    if pc:
        say(pc[0][1], None, "Initialising. Bringing every screen online, sir.")
        time.sleep(0.3)
    for label, s, serial in others:         # each screen reports in
        say(s, serial, f"{label}, online and standing by.")
        time.sleep(0.3)

    for _, s, _ in scr:                      # finale: back to fire, all screens speak as one
        send(s, type="theme", color="fire")
    for _, s, serial in scr:
        say(s, serial, "All systems online. Elix is everywhere now, sir.")

    n = len(scr)
    names = ", ".join(label for label, _, _ in scr)
    return f"Full power, sir - all {n} screens online and in sync ({names}). Elix is everywhere."


def _screen(emit, device):
    """Find the live HUD session for a paired screen, casting Elix onto it first if it isn't there yet.
    Returns (session, loop, '') on success or (None, loop, spoken_reason)."""
    serial = _serial(device)
    if not serial:
        return None, None, f"I don't have a screen called '{device}' paired, sir."
    ip = serial.split(":")[0]
    loop = getattr(emit, "loop", None)
    clients = getattr(emit, "clients", None)
    if loop is None or clients is None:
        return None, None, "I can't reach that screen right now, sir."
    pick = lambda: next((c for c in clients if ip and ip in getattr(c, "client_ip", "") and c.popup and not c.local), None)
    sess = pick()
    if sess is None:
        show_on_tv(emit, device)
        for _ in range(18):
            time.sleep(1)
            if (sess := pick()):
                break
    if sess is None:
        return None, loop, f"I'm not on the {device} yet, sir - try 'appear on {device}' first."
    return sess, loop, ""


@tool("Make a specific screen SAY something out loud in Elix's voice - e.g. 'tell the TV to say dinner is ready'. "
      "device = which screen (a TV name, or 'tv'); text = the exact words to speak there. If Elix isn't on that screen "
      "yet, he'll appear there first.", {"device": S, "text": S}, ("device", "text"))
def say_on_tv(emit, device: str = "tv", text: str = "") -> str:
    import asyncio
    text = (text or "").strip()
    if not text:
        return "What should I have it say, sir?"
    sess, loop, err = _screen(emit, device)
    if err:
        return err
    serial = _serial(device)        # a browser only auto-plays audio for a few seconds after a gesture,
    if serial:                      # so tap again right before each line or a later 'say' comes out silent
        try:
            _unlock_audio(serial)
        except Exception:
            pass
    try:
        asyncio.run_coroutine_threadsafe(sess.sentence(text), loop).result(timeout=20)
    except Exception:
        return f"I reached the {device} but couldn't make it speak, sir."
    return f"Said it on the {device}, sir."


@tool("Play or find a title in an app on a paired TV, using the TV's own remote control: Elix opens the app, opens its "
      "search, types the title and opens the top result. e.g. device='tv', app='netflix', query='Wednesday'. Use for "
      "'play X on Netflix', 'watch X on the TV', 'put on X'. This is how Elix controls what plays on the TV.",
      {"device": S, "app": S, "query": S}, ("device", "app", "query"))
def device_play(emit, device: str = "tv", app: str = "", query: str = "") -> str:
    serial = _serial(device)
    if not serial:
        return f"I don't have a screen called '{device}' paired, sir."
    query = (query or "").strip()
    if app:
        opened = device_open_app(emit, device, app)
        if "couldn't find" in opened.lower() or "couldn't launch" in opened.lower():
            return opened
        time.sleep(6)   # let the app finish loading before driving it
    _adb("shell", "input", "keyevent", "KEYCODE_SEARCH", serial=serial, timeout=12)
    time.sleep(2)
    if query:
        _adb("shell", "input", "text", query.replace(" ", "%s"), serial=serial, timeout=12)
        time.sleep(1)
        _adb("shell", "input", "keyevent", "KEYCODE_ENTER", serial=serial, timeout=12)
        time.sleep(3)
        _adb("shell", "input", "keyevent", "KEYCODE_DPAD_DOWN", serial=serial, timeout=10)   # into the results
        time.sleep(1)
        _adb("shell", "input", "keyevent", "KEYCODE_DPAD_CENTER", serial=serial, timeout=10)  # open the top match
    return (f"I've opened {app or 'the app'} on the {device}, searched for {query}, and selected the top result, sir. "
            "If it's not the right one, tell me to go up, down or back.")


@tool("Open an app on a paired device (phone or TV). e.g. device='tv', app='youtube'. Use for 'open YouTube on the TV', "
      "'launch Spotify on my phone'.", {"device": S, "app": S}, ("device", "app"))
def device_open_app(emit, device: str, app: str) -> str:
    serial, err = _target(device)
    if err:
        return err
    key = app.lower().strip()
    installed = {ln.split(":", 1)[-1].strip()
                 for ln in (_adb("shell", "pm", "list", "packages", serial=serial, timeout=20).stdout or "").splitlines()
                 if ln.strip()}
    pkg = next((p for p in _PKGS.get(key, []) if p in installed), None)
    if not pkg:   # unknown app: match any installed package id containing the word, preferring the TV build
        want = key.replace(" ", "")
        cands = [p for p in installed if want and want in p.lower()]
        cands.sort(key=lambda p: (0 if p.endswith(".tv") else 1, "music" in p, len(p)))
        pkg = cands[0] if cands else None
    if not pkg:
        return f"I couldn't find {app} installed on {device}, sir."
    r = _adb("shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1", serial=serial, timeout=20)
    blob = (r.stdout or "") + (r.stderr or "")
    if r.returncode == 0 and "No activities found" not in blob and "** Error" not in blob:
        return f"Opened {app} on {device}, sir."
    # fallback: resolve the app's launcher activity and start it directly
    res = _adb("shell", "cmd", "package", "resolve-activity", "--brief", "-c", "android.intent.category.LAUNCHER", pkg,
               serial=serial, timeout=15)
    comp = next((ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip().startswith(pkg) and "/" in ln), "")
    if comp:
        a = _adb("shell", "am", "start", "-n", comp, serial=serial, timeout=15)
        if "Error" not in ((a.stdout or "") + (a.stderr or "")):
            return f"Opened {app} on {device}, sir."
    return f"I found {app} on {device} but couldn't launch it, sir."


@tool("Press a button on a paired device: home, back, up, down, left, right, ok, play, pause, next, previous, volup, "
      "voldown, mute, power, wake, menu, search, apps. e.g. device='tv', key='play'.",
      {"device": S, "key": S}, ("device", "key"))
def device_key(emit, device: str, key: str) -> str:
    serial, err = _target(device)
    if err:
        return err
    code = _KEYS.get(key.lower().replace(" ", "").replace("_", ""))
    if not code:
        return f"I don't know the button '{key}', sir."
    _adb("shell", "input", "keyevent", code, serial=serial, timeout=12)
    return f"{key} on {device}, sir."


@tool("Type text on a paired device, into whatever field is focused. e.g. device='phone', text='hello there'.",
      {"device": S, "text": S}, ("device", "text"))
def device_type(emit, device: str, text: str) -> str:
    serial, err = _target(device)
    if err:
        return err
    _adb("shell", "input", "text", str(text).replace(" ", "%s"), serial=serial, timeout=12)
    return f"Typed that on {device}, sir."


@tool("Tap the screen of a paired phone at x,y pixels (use after a screenshot to aim). e.g. device='phone', x=540, y=1200.",
      {"device": S, "x": I, "y": I}, ("device", "x", "y"))
def device_tap(emit, device: str, x: int, y: int) -> str:
    serial, err = _target(device)
    if err:
        return err
    _adb("shell", "input", "tap", int(x), int(y), serial=serial, timeout=12)
    return f"Tapped {device} at {x},{y}, sir."


@tool("Swipe on a paired phone from one point to another (scroll/flick). device='phone', x1,y1 -> x2,y2.",
      {"device": S, "x1": I, "y1": I, "x2": I, "y2": I}, ("device", "x1", "y1", "x2", "y2"))
def device_swipe(emit, device: str, x1: int, y1: int, x2: int, y2: int) -> str:
    serial, err = _target(device)
    if err:
        return err
    _adb("shell", "input", "swipe", int(x1), int(y1), int(x2), int(y2), "300", serial=serial, timeout=12)
    return f"Swiped on {device}, sir."


@tool("Take a screenshot of a paired device to see what's on it (returns an image).", {"device": S}, ("device",))
def device_screenshot(emit, device: str):
    serial, err = _target(device)
    if err:
        return err
    r = subprocess.run([ADB, "-s", serial, "exec-out", "screencap", "-p"],
                       capture_output=True, timeout=30, creationflags=NO_WINDOW)
    if not r.stdout:
        return f"I couldn't grab {device}'s screen, sir."
    return (f"Screenshot of {device}.", base64.b64encode(r.stdout).decode())
