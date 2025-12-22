
import time
import threading
import json
from pynput import mouse, keyboard
from pynput.mouse import Button, Controller as MouseController
from pynput.keyboard import Controller as KeyboardController, Key

# Global state
recorded_events = []  # list of dicts {type, t, ...}
_events_lock = threading.Lock()

recording_active = {"state": False}
recording_paused = {"state": False}

playback_active = {"state": False}
playback_paused = {"state": False}
playback_thread = None

# Controllers
_mouse = MouseController()
_keyboard = KeyboardController()

# Listeners
_mouse_listener = None
_keyboard_listener = None

# Hotkeys to ignore when recording (strings like 'F9', 'CTRL', 'A')
ignored_hotkeys = set()

# Helpers for key/button conversion
def _key_to_str(key):
    """Return a normalized string representation for a pynput Key or character."""
    try:
        if hasattr(key, "char") and key.char is not None:
            return str(key.char)
    except Exception:
        pass
    try:
        ks = str(key)  # e.g. 'Key.f9' or 'Key.shift'
        if ks.startswith("Key."):
            return ks.split(".", 1)[1].upper()  # F9, SHIFT, ENTER
    except Exception:
        pass
    return str(key).upper()

def _str_to_key(s):
    """Convert a string back to a pynput.keyboard.Key if possible, otherwise return a character."""
    if not isinstance(s, str):
        return s
    # Single character: return as-is (pynput accepts characters)
    if len(s) == 1:
        return s
    # Known names like 'F9', 'SHIFT', 'ENTER' -> Key.f9, Key.shift
    name = s.lower()
    # map some common synonyms
    synonyms = {
        "return": "enter",
        "esc": "esc",
        "escape": "esc",
        "ctrl": "ctrl",
        "control": "ctrl",
        "alt": "alt",
        "space": "space",
        "backspace": "backspace",
        "tab": "tab",
        "enter": "enter",
    }
    if name in synonyms:
        name = synonyms[name]
    try:
        return getattr(Key, name)
    except Exception:
        # fallback: return original string (may be e.g. 'F13' or unknown)
        return s

def _button_to_str(btn):
    """Return 'left'/'right'/'middle' for mouse.Button"""
    try:
        if isinstance(btn, Button):
            return btn.name  # 'left', 'right', 'middle'
    except Exception:
        pass
    s = str(btn)
    if "." in s:
        return s.split(".", 1)[1]
    return s

def _str_to_button(s):
    """Convert 'left' -> Button.left"""
    if not isinstance(s, str):
        return s
    name = s.lower()
    try:
        return getattr(Button, name)
    except Exception:
        return Button.left  # fallback

def set_ignored_hotkeys(keys):
    """Provide a list/iterable of key-names to ignore when recording (e.g. ['F9','F10'])."""
    global ignored_hotkeys
    ignored_hotkeys = {str(k).upper() for k in keys if k is not None}

# Recording
def start_recording():
    """Start recording mouse and keyboard events. Returns True if recording started."""
    global _mouse_listener, _keyboard_listener, recorded_events
    if recording_active["state"]:
        return False

    with _events_lock:
        recorded_events = []

    recording_active["state"] = True
    recording_paused["state"] = False

    start_time = time.time()

    def on_move(x, y):
        if not recording_active["state"] or recording_paused["state"]:
            return
        event = {"type": "move", "t": time.time() - start_time, "x": x, "y": y}
        with _events_lock:
            recorded_events.append(event)

    def on_click(x, y, button, pressed):
        if not recording_active["state"] or recording_paused["state"]:
            return
        event = {
            "type": "click",
            "t": time.time() - start_time,
            "x": x,
            "y": y,
            "button": _button_to_str(button),
            "pressed": bool(pressed)
        }
        with _events_lock:
            recorded_events.append(event)

    def on_scroll(x, y, dx, dy):
        if not recording_active["state"] or recording_paused["state"]:
            return
        event = {"type": "scroll", "t": time.time() - start_time, "x": x, "y": y, "dx": dx, "dy": dy}
        with _events_lock:
            recorded_events.append(event)

    def on_press(key):
        if not recording_active["state"] or recording_paused["state"]:
            return
        key_str = _key_to_str(key)
        # ignore control hotkeys
        if key_str.upper() in ignored_hotkeys:
            return
        event = {"type": "key_press", "t": time.time() - start_time, "key": key_str}
        with _events_lock:
            recorded_events.append(event)

    def on_release(key):
        if not recording_active["state"] or recording_paused["state"]:
            return
        key_str = _key_to_str(key)
        if key_str.upper() in ignored_hotkeys:
            return
        event = {"type": "key_release", "t": time.time() - start_time, "key": key_str}
        with _events_lock:
            recorded_events.append(event)

    _mouse_listener = mouse.Listener(on_move=on_move, on_click=on_click, on_scroll=on_scroll)
    _keyboard_listener = keyboard.Listener(on_press=on_press, on_release=on_release)

    _mouse_listener.start()
    _keyboard_listener.start()
    return True

def stop_recording():
    """Stop recording and return number of events recorded."""
    global _mouse_listener, _keyboard_listener
    if not recording_active["state"]:
        return 0
    recording_active["state"] = False
    recording_paused["state"] = False
    if _mouse_listener:
        try:
            _mouse_listener.stop()
        except Exception:
            pass
        _mouse_listener = None
    if _keyboard_listener:
        try:
            _keyboard_listener.stop()
        except Exception:
            pass
        _keyboard_listener = None
    with _events_lock:
        return len(recorded_events)

def pause_recording():
    if not recording_active["state"]:
        return False
    recording_paused["state"] = True
    return True

def resume_recording():
    if not recording_active["state"]:
        return False
    recording_paused["state"] = False
    return True

# Playback
def start_playback(speed=1.0, loop=False, loop_count=1, on_finish=None):
    """Start playing back recorded events. speed multiplies timeline (1.0=normal)."""
    global playback_thread
    if playback_active["state"] or recording_active["state"]:
        return False
    with _events_lock:
        if not recorded_events:
            return False
        events_copy = list(recorded_events)
    playback_active["state"] = True
    playback_paused["state"] = False

    def worker():
        try:
            runs = 0
            infinite = loop and (loop_count <= 0)
            target = loop_count if loop and loop_count > 0 else None
            while playback_active["state"]:
                runs += 1
                start_time = time.time()
                for ev in events_copy:
                    if not playback_active["state"]:
                        break
                    # pause handling
                    while playback_paused["state"]:
                        if not playback_active["state"]:
                            break
                        time.sleep(0.05)
                    # scaled timestamp
                    target_t = ev["t"] / max(speed, 1e-6)
                    while time.time() - start_time < target_t:
                        if not playback_active["state"] or playback_paused["state"]:
                            break
                        time.sleep(0.001)
                    if not playback_active["state"]:
                        break
                    if playback_paused["state"]:
                        # wait until resumed
                        while playback_paused["state"] and playback_active["state"]:
                            time.sleep(0.05)
                        # adjust start_time to keep timings consistent after pause
                        start_time = time.time() - target_t
                    # execute event
                    etype = ev.get("type")
                    try:
                        if etype == "move":
                            _mouse.position = (ev["x"], ev["y"])
                        elif etype == "click":
                            _mouse.position = (ev["x"], ev["y"])
                            btn = _str_to_button(ev.get("button", "left"))
                            if ev.get("pressed"):
                                _mouse.press(btn)
                            else:
                                _mouse.release(btn)
                        elif etype == "scroll":
                            _mouse.position = (ev["x"], ev["y"])
                            _mouse.scroll(ev.get("dx", 0), ev.get("dy", 0))
                        elif etype == "key_press":
                            k = _str_to_key(ev.get("key"))
                            try:
                                _keyboard.press(k)
                            except Exception:
                                pass
                        elif etype == "key_release":
                            k = _str_to_key(ev.get("key"))
                            try:
                                _keyboard.release(k)
                            except Exception:
                                pass
                    except Exception:
                        # ignore execute errors and continue
                        pass
                if not playback_active["state"]:
                    break
                if not loop:
                    break
                if not infinite and target is not None and runs >= target:
                    break
        finally:
            playback_active["state"] = False
            playback_paused["state"] = False
            if callable(on_finish):
                try:
                    on_finish()
                except Exception:
                    pass

    playback_thread = threading.Thread(target=worker, daemon=True)
    playback_thread.start()
    return True

def pause_playback():
    if not playback_active["state"]:
        return False
    playback_paused["state"] = True
    return True

def resume_playback():
    if not playback_active["state"]:
        return False
    playback_paused["state"] = False
    return True

def stop_playback():
    if playback_active["state"]:
        playback_active["state"] = False
        playback_paused["state"] = False
        return True
    return False

# Accessors
def is_recording():
    return recording_active["state"]

def is_recording_paused():
    return recording_paused["state"]

def is_playing():
    return playback_active["state"]

def is_playback_paused():
    return playback_paused["state"]

def get_event_count():
    with _events_lock:
        return len(recorded_events)

def has_recording():
    with _events_lock:
        return len(recorded_events) > 0


def get_total_duration():
    """Return the total duration (seconds) of the current recording (0.0 if none)."""
    with _events_lock:
        if not recorded_events:
            return 0.0
        # find max timestamp
        return max((ev.get("t", 0.0) for ev in recorded_events), default=0.0)

# Save / Load using JSON
def save_recording(path):
    """
    Save recorded events to JSON.
    Events are already JSON-serializable dicts (types normalized to strings).
    """
    with _events_lock:
        data = {"events": list(recorded_events)}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_recording(path):
    """
    Load recorded events from JSON file and replace current recording.
    """
    global recorded_events
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    evs = data.get("events", [])
    # Basic validation: ensure list of dicts with 'type' and 't'
    cleaned = []
    for ev in evs:
        if isinstance(ev, dict) and "type" in ev and "t" in ev:
            cleaned.append(ev)
    with _events_lock:
        recorded_events = cleaned