"""
MacroGUI.py — Standalone Macro Recorder with global hotkeys and settings saved to:
%APPDATA%\\MacroGUI\\settings.json
"""

import os
import json
import tempfile
import zipfile
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from pynput import keyboard  # used for global hotkeys & capture

# Import macro functions from macro.py
from Macro import (
    start_recording, stop_recording, pause_recording, resume_recording,
    start_playback, stop_playback, pause_playback, resume_playback,
    is_recording, is_recording_paused,
    is_playing, is_playback_paused,
    get_event_count, has_recording, get_total_duration,
    save_recording, load_recording,
    set_ignored_hotkeys
)



# -----------------------------
# SETTINGS PATH (APPDATA)
# -----------------------------
def _get_settings_path():
    appdata = os.getenv("APPDATA") or os.path.expanduser("~")
    base = os.path.join(appdata, "MacroGUI")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "settings.json")

SETTINGS_PATH = _get_settings_path()

def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_settings(data):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

# -----------------------------
# KEY NORMALIZATION
# -----------------------------
def key_to_name(key):
    """
    Normalize a pynput key to a string similar to macro's representation:
    - single char -> that char
    - Key.f9 -> 'F9'
    - Key.shift -> 'SHIFT'
    """
    try:
        if hasattr(key, "char") and key.char is not None:
            return str(key.char)
    except Exception:
        pass
    try:
        ks = str(key)  # eg 'Key.f9' or 'Key.shift'
        if ks.startswith("Key."):
            return ks.split(".", 1)[1].upper()
    except Exception:
        pass
    return str(key).upper()

def normalize_name_for_display(name: str) -> str:
    # Keep it human-friendly, e.g. 'f9' -> 'F9', 'a' -> 'a'
    if not isinstance(name, str):
        return str(name)
    s = name.strip()
    if s.lower().startswith("key."):
        s = s.split(".", 1)[1]
    return s.upper() if len(s) > 1 else s

# -----------------------------
# MAIN WINDOW
# -----------------------------
root = tk.Tk()
root.title("Macro Recorder (Standalone)")
root.geometry("380x380")
root.resizable(False, False)

# -----------------------------
# PIN WINDOW OPTION
# -----------------------------
pin_var = tk.BooleanVar(value=False)

def apply_pin_state():
    try:
        root.attributes("-topmost", pin_var.get())
    except Exception:
        pass

    # Save to settings
    settings = load_settings()
    settings["pin_enabled"] = bool(pin_var.get())
    save_settings(settings)

frame_pin = ttk.Frame(root)
frame_pin.pack(fill="x", padx=10, pady=(2,8))

pin_chk = ttk.Checkbutton(frame_pin,
    text="Pin window (Always on Top)",
    variable=pin_var,
    command=apply_pin_state
)
pin_chk.pack(anchor="w")

# -----------------------------
# STATUS LABEL
# -----------------------------

lbl_status = ttk.Label(root, text="Ready (0 events)")
lbl_status.pack(anchor="w", padx=10, pady=(10,6))

# File length label (shows range: 00:00 - MM:SS OR 00:00:00 - HH:MM:SS)
lbl_length = ttk.Label(root, text="Length: 00:00 - 00:00")
lbl_length.pack(anchor="w", padx=10, pady=(2,6))

# declare button vars early
btn_record = None
btn_play = None
btn_pause = None


def _format_duration_auto(seconds: float) -> str:
    """Format seconds as MM:SS when < 1 hour, else HH:MM:SS.
    Examples:
      44 -> "00:44"
      125 -> "02:05"
      3724 -> "01:02:04"
    """
    try:
        s = max(0.0, float(seconds))
    except Exception:
        s = 0.0
    if s < 3600:
        mins = int(s // 60)
        secs = int(s % 60)
        return f"{mins:02d}:{secs:02d}"
    else:
        hrs = int(s // 3600)
        mins = int((s % 3600) // 60)
        secs = int(s % 60)
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"



# -----------------------------
# HOTKEY VARIABLES (StringVars)
# -----------------------------
record_hotkey_var = tk.StringVar(value="F9")
play_hotkey_var = tk.StringVar(value="F10")
pause_hotkey_var = tk.StringVar(value="F11")

# -----------------------------
# CONTROL PANEL (speed/loop)
# -----------------------------
frame_ctrl = ttk.Frame(root)
frame_ctrl.pack(fill="x", padx=10, pady=6)

ttk.Label(frame_ctrl, text="Speed").grid(row=0, column=0, padx=4)
speed_var = tk.StringVar(value="1.0")
speed_cb = ttk.Combobox(
    frame_ctrl,
    textvariable=speed_var,
    values=["0.25","0.5","0.75","1.0","1.5","2.0"],
    width=6,
    state="readonly"
)
speed_cb.grid(row=0, column=1, padx=4)

loop_var = tk.BooleanVar(value=False)
ttk.Checkbutton(frame_ctrl, text="Loop", variable=loop_var).grid(row=0, column=2, padx=6)

ttk.Label(frame_ctrl, text="Count").grid(row=0, column=3)
loopcount_var = tk.IntVar(value=1)
ttk.Spinbox(frame_ctrl, from_=1, to=999, textvariable=loopcount_var, width=6).grid(row=0, column=4, padx=6)

# -----------------------------
# HOTKEY SETTINGS UI
# -----------------------------
frame_hotkeys = ttk.LabelFrame(root, text="Macro Hotkeys (will NOT be recorded)")
frame_hotkeys.pack(fill="x", padx=10, pady=(6,8))

def _capture_hotkey(var: tk.StringVar):
    """
    Start a temporary listener to capture the next key press and set var.
    """
    dlg = tk.Toplevel(root)
    dlg.title("Capture Hotkey")
    dlg.geometry("300x80")
    dlg.resizable(False, False)
    ttk.Label(dlg, text="Press any key...  (Esc to cancel)").pack(padx=10, pady=8)
    captured = {"done": False}

    def on_press(key):
        if captured["done"]:
            return
        name = key_to_name(key)
        # If Esc pressed, cancel
        if name.upper() in ("ESC", "ESCAPE"):
            captured["done"] = True
            try:
                listener.stop()
            except Exception:
                pass
            dlg.destroy()
            return
        captured["done"] = True
        try:
            var.set(normalize_name_for_display(name))
        finally:
            try:
                listener.stop()
            except Exception:
                pass
            dlg.destroy()
            # apply changes immediately (save and set ignored)
            apply_and_save_hotkeys()

    def on_release(key):
        # ignore
        return

    listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    listener.daemon = True
    listener.start()

# Save / Reset buttons for hotkeys
def apply_and_save_hotkeys():
    r = normalize_name_for_display(record_hotkey_var.get())
    p = normalize_name_for_display(play_hotkey_var.get())
    s = normalize_name_for_display(pause_hotkey_var.get())
    # store and persist
    settings = load_settings()
    settings["hotkeys"] = {"record": r, "play": p, "pause": s}
    save_settings(settings)
    # tell macro to ignore these hotkeys while recording
    try:
        set_ignored_hotkeys([r, p, s])
    except Exception:
        pass
    # update status
    lbl_status.config(text=f"Hotkeys set: Record={r} Play={p} Pause={s}")

def reset_hotkeys_to_defaults():
    record_hotkey_var.set("F9")
    play_hotkey_var.set("F10")
    pause_hotkey_var.set("F11")
    apply_and_save_hotkeys()

# -----------------------------
# NEW HOTKEY LAYOUT (3-column grid)
# -----------------------------

# Column header labels
ttk.Label(frame_hotkeys, text="Record").grid(row=0, column=0, padx=10, pady=(4,2))
ttk.Label(frame_hotkeys, text="Play").grid(row=0, column=1, padx=10, pady=(4,2))
ttk.Label(frame_hotkeys, text="Pause/Resume").grid(row=0, column=2, padx=10, pady=(4,2))

# Entry boxes
ent_record = ttk.Entry(frame_hotkeys, textvariable=record_hotkey_var, width=12)
ent_record.grid(row=1, column=0, padx=10, pady=4)

ent_play = ttk.Entry(frame_hotkeys, textvariable=play_hotkey_var, width=12)
ent_play.grid(row=1, column=1, padx=10, pady=4)

ent_pause = ttk.Entry(frame_hotkeys, textvariable=pause_hotkey_var, width=12)
ent_pause.grid(row=1, column=2, padx=10, pady=4)

# Capture buttons under each entry
ttk.Button(frame_hotkeys, text="Capture", width=10,
           command=lambda: _capture_hotkey(record_hotkey_var)
).grid(row=2, column=0, padx=10, pady=(2,6))

ttk.Button(frame_hotkeys, text="Capture", width=10,
           command=lambda: _capture_hotkey(play_hotkey_var)
).grid(row=2, column=1, padx=10, pady=(2,6))

ttk.Button(frame_hotkeys, text="Capture", width=10,
           command=lambda: _capture_hotkey(pause_hotkey_var)
).grid(row=2, column=2, padx=10, pady=(2,6))

# Apply + Reset buttons
ttk.Button(frame_hotkeys, text="Apply", width=12,
           command=apply_and_save_hotkeys
).grid(row=3, column=1, pady=(6,8))

ttk.Button(frame_hotkeys, text="Reset Defaults", width=14,
           command=reset_hotkeys_to_defaults
).grid(row=3, column=2, pady=(6,8))


# -----------------------------
# BUTTON FUNCTIONS (thread-safe)
# -----------------------------
def _safe_set_button_text(btn, text):
    try:
        if btn is not None:
            btn.config(text=text)
    except Exception:
        pass

def _do_toggle_record():
    # Called from worker thread
    if is_recording():
        cnt = stop_recording()
        root.after(0, lambda: _safe_set_button_text(btn_record, "Record ⏺"))
        root.after(0, lambda: lbl_status.config(text=f"Recorded {cnt} events"))
    else:
        if is_playing():
            root.after(0, lambda: lbl_status.config(text="Stop playback first"))
            return
        ok = start_recording()
        if ok:
            root.after(0, lambda: _safe_set_button_text(btn_record, "Stop ⏹"))
            root.after(0, lambda: lbl_status.config(text="Recording..."))
        else:
            root.after(0, lambda: lbl_status.config(text="Failed to start recording"))

def _do_toggle_play():
    # Called from worker thread
    if is_playing():
        stop_playback()
        root.after(0, lambda: _safe_set_button_text(btn_play, "Play ▶"))
        root.after(0, lambda: lbl_status.config(text="Playback stopped"))
        return

    if is_recording():
        root.after(0, lambda: lbl_status.config(text="Stop recording first"))
        return

    if not has_recording():
        root.after(0, lambda: lbl_status.config(text="No macro to play"))
        return

    try:
        speed = float(speed_var.get())
    except Exception:
        speed = 1.0

    loop_enabled = loop_var.get()
    loops = loopcount_var.get() if loop_enabled else 1

    def on_finish():
        root.after(0, lambda: _safe_set_button_text(btn_play, "Play ▶"))
        root.after(0, lambda: lbl_status.config(text=f"Ready ({get_event_count()} events saved)"))

    ok = start_playback(
        speed=speed,
        loop=loop_enabled,
        loop_count=loops,
        on_finish=on_finish
    )

    if ok:
        root.after(0, lambda: _safe_set_button_text(btn_play, "Stop ⏹"))
        root.after(0, lambda: lbl_status.config(text="Playing..."))
    else:
        root.after(0, lambda: lbl_status.config(text="Playback failed to start"))

def _do_toggle_pause():
    # Called on main thread (button) or scheduled via root.after
    if is_recording():
        if is_recording_paused():
            resume_recording()
            _safe_set_button_text(btn_pause, "Pause ⏸")
        else:
            pause_recording()
            _safe_set_button_text(btn_pause, "Resume ▶")
        return

    if is_playing():
        if is_playback_paused():
            resume_playback()
            _safe_set_button_text(btn_pause, "Pause ⏸")
        else:
            pause_playback()
            _safe_set_button_text(btn_pause, "Resume ▶")
        return

    lbl_status.config(text="Nothing to pause")

# Public wrappers invoked by buttons (they create threads when needed)
def toggle_record():
    threading.Thread(target=_do_toggle_record, daemon=True).start()

def toggle_play():
    threading.Thread(target=_do_toggle_play, daemon=True).start()

def toggle_pause():
    # pause is quick; safe to run on main thread
    _do_toggle_pause()

# -----------------------------
# BUTTONS (created after functions)
# -----------------------------
frame_btn = ttk.Frame(root)
frame_btn.pack(pady=10)

btn_record = ttk.Button(frame_btn, text="Record ⏺", width=14, command=toggle_record)
btn_record.grid(row=0, column=0, padx=6)

btn_play = ttk.Button(frame_btn, text="Play ▶", width=14, command=toggle_play)
btn_play.grid(row=0, column=1, padx=6)

btn_pause = ttk.Button(frame_btn, text="Pause ⏸", width=14, command=toggle_pause)
btn_pause.grid(row=0, column=2, padx=6)

# -----------------------------
# SAVE / LOAD MACRO
# -----------------------------
def save_macro():
    if not has_recording():
        lbl_status.config(text="Nothing to save")
        return
    path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Macro ZIP","*.zip"), ("Macro JSON","*.json")])
    if not path:
        return
    try:
        _, ext = os.path.splitext(path)
        ext = ext.lower()
        if ext == ".zip":
            # Save to a temporary JSON file then zip it
            tmp = None
            try:
                tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
                tmp.close()
                save_recording(tmp.name)
                with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
                    # store with a consistent name inside zip
                    z.write(tmp.name, arcname="macro.json")
            finally:
                if tmp:
                    try:
                        os.remove(tmp.name)
                    except Exception:
                        pass
        else:
            # default: plain JSON
            save_recording(path)
        lbl_status.config(text=f"Saved {os.path.basename(path)}")
    except Exception as e:
        lbl_status.config(text=f"Save failed: {e}")


def load_macro():
    path = filedialog.askopenfilename(defaultextension=".json", filetypes=[("Macro ZIP","*.zip"), ("Macro JSON","*.json")])
    if not path:
        return
    try:
        _, ext = os.path.splitext(path)
        ext = ext.lower()
        if ext == ".zip":
            # open zip and find first .json inside
            tmp = None
            try:
                with zipfile.ZipFile(path, "r") as z:
                    json_files = [n for n in z.namelist() if n.lower().endswith('.json')]
                    if not json_files:
                        raise ValueError("No .json file found inside zip archive")
                    # extract first JSON to temp file
                    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
                    tmp.close()
                    with z.open(json_files[0]) as fsrc, open(tmp.name, "wb") as fdst:
                        fdst.write(fsrc.read())
                    load_recording(tmp.name)
            finally:
                if tmp:
                    try:
                        os.remove(tmp.name)
                    except Exception:
                        pass
        else:
            load_recording(path)
        lbl_status.config(text=f"Loaded {os.path.basename(path)}")
    except Exception as e:
        lbl_status.config(text=f"Load failed: {e}")

frame_files = ttk.Frame(root)
frame_files.pack(pady=6)
ttk.Button(frame_files, text="Save Macro...", command=save_macro).grid(row=0, column=0, padx=6)
ttk.Button(frame_files, text="Load Macro...", command=load_macro).grid(row=0, column=1, padx=6)

# -----------------------------
# LIVE STATUS UPDATER
# -----------------------------
def update_status():
    if is_recording():
        msg = f"Recording... ({get_event_count()} events)"
        if is_recording_paused():
            msg += " [PAUSED]"
    elif is_playing():
        msg = "Playing..."
        if is_playback_paused():
            msg += " [PAUSED]"
    else:
        msg = f"Ready ({get_event_count()} events saved)"
    lbl_status.config(text=msg)
    # update file length display (start shows hours only if needed)
    try:
        total = get_total_duration()
        end = _format_duration_auto(total)
        start = "00:00" if total < 3600 else "00:00:00"
        lbl_length.config(text=f"Length: {start} - {end}")
    except Exception:
        pass
    root.after(150, update_status)

# -----------------------------
# GLOBAL KEY LISTENER (always running)
# -----------------------------
# The listener checks current hotkey vars on each press
def _on_global_press(key):
    try:
        name = key_to_name(key)
    except Exception:
        return
    # Normalize for comparison (uppercase for multi-char names)
    comp = name.upper() if len(name) > 1 else name
    r = normalize_name_for_display(record_hotkey_var.get())
    p = normalize_name_for_display(play_hotkey_var.get())
    s = normalize_name_for_display(pause_hotkey_var.get())

    # Compare case-insensitively for multi-char keys (F9, ESC)
    # For single characters (like 'a'), compare as-is
    if comp == (r.upper() if len(r) > 1 else r):
        # trigger record toggle on main thread
        root.after(0, lambda: threading.Thread(target=_do_toggle_record, daemon=True).start())
    elif comp == (p.upper() if len(p) > 1 else p):
        root.after(0, lambda: threading.Thread(target=_do_toggle_play, daemon=True).start())
    elif comp == (s.upper() if len(s) > 1 else s):
        root.after(0, lambda: _do_toggle_pause())

# Start the global listener
global_listener = keyboard.Listener(on_press=_on_global_press)
global_listener.daemon = True
global_listener.start()

# -----------------------------
# Load saved settings on start
# -----------------------------
def _load_and_apply_saved_settings():
    settings = load_settings()
    hk = settings.get("hotkeys") or {}

    r = hk.get("record")
    p = hk.get("play")
    s = hk.get("pause")

    if r: record_hotkey_var.set(r)
    if p: play_hotkey_var.set(p)
    if s: pause_hotkey_var.set(s)

    try:
        set_ignored_hotkeys([
            normalize_name_for_display(record_hotkey_var.get()),
            normalize_name_for_display(play_hotkey_var.get()),
            normalize_name_for_display(pause_hotkey_var.get())
        ])
    except Exception:
        pass

    # Load + apply pin state
    pin = settings.get("pin_enabled", False)
    pin_var.set(pin)
    apply_pin_state()


_load_and_apply_saved_settings()

update_status()

# -----------------------------
# Clean up on exit
# -----------------------------
def _on_close():
    # Stop playback/recording if active
    try:
        stop_playback()
    except Exception:
        pass
    try:
        stop_recording()
    except Exception:
        pass
    try:
        global_listener.stop()
    except Exception:
        pass
    root.destroy()

root.protocol("WM_DELETE_WINDOW", _on_close)

if __name__ == "__main__":
    root.mainloop()

