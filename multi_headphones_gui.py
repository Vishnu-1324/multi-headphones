"""Multi Headphones - play your PC's audio on several headphones at once (Windows).

The Windows default output plays directly (no delay). Every output you switch on
here gets a mirrored copy, with its own volume slider.

Install:  pip install soundcard numpy customtkinter pillow
Run:      python multi_headphones_gui.py
"""
import os
import queue
import sys
import threading
import tkinter as tk
import warnings

import numpy as np

# With --noconsole (PyInstaller) there is no stdout/stderr; avoid crashes on print/warnings.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

import customtkinter as ctk  # noqa: E402
from PIL import Image  # noqa: E402
import soundcard as sc  # noqa: E402

RATE = 48000
BLOCK = 960     # 20 ms
BUFFER = 4800   # 100 ms device buffer
QUEUE_SIZE = 10

warnings.filterwarnings("ignore", message="data discontinuity")


# --------------------------------------------------------------------------
# Audio engine
# --------------------------------------------------------------------------
class Output:
    """One mirrored headphone: its own queue, player thread and volume."""

    def __init__(self, speaker):
        self.speaker = speaker
        self.gain = 1.0          # 1.0 = 100 %
        self.enabled = True      # switched on in the GUI
        self.error = None
        self.state = "off"       # shown in the GUI
        self.queue = queue.Queue(maxsize=QUEUE_SIZE)
        self.stop_event = threading.Event()
        self.thread = None

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running:
            if not self.stop_event.is_set():
                return                      # already playing
            self.thread.join(timeout=1.0)   # a stop is still finishing; wait for it
            if self.running:
                return
        self.error = None
        self.state = "starting..."
        self.queue = queue.Queue(maxsize=QUEUE_SIZE)
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self._run, args=(self.stop_event, self.queue), daemon=True
        )
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.state = "off"

    def push(self, data):
        q = self.queue
        if q.full():  # drop old audio so delay doesn't build up
            try:
                q.get_nowait()
            except queue.Empty:
                pass
        try:
            q.put_nowait(data)
        except queue.Full:
            pass

    def _run(self, stop_event, q):
        try:
            with self.speaker.player(samplerate=RATE, channels=2, blocksize=BUFFER) as player:
                self.state = "open, waiting for audio"
                while not stop_event.is_set():
                    try:
                        data = q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if self.gain != 1.0:
                        data = np.clip(data * self.gain, -1.0, 1.0)
                    player.play(data)
                    self.state = "playing"
            if not stop_event.is_set():
                self.state = "off"
        except Exception as error:  # device unplugged, busy, etc.
            self.state = "error"
            self.error = str(error)


class Engine:
    """Captures the default output (loopback) and feeds every enabled Output."""

    def __init__(self):
        self.source = None
        self.outputs = []
        self.capture_thread = None
        self.capture_stop = threading.Event()
        self.error = None
        self.level = 0.0
        self.default_id = None   # id of the Windows default output

    @property
    def running(self):
        return self.capture_thread is not None and self.capture_thread.is_alive()

    def list_speakers(self):
        return sc.all_speakers()

    def _drop_source_outputs(self):
        dropped = [o for o in self.outputs if o.speaker.id == self.source.id]
        for out in dropped:
            self.remove_output(out)
        return dropped

    def refresh_source(self):
        """Use the Windows default output as the source. Returns outputs dropped because they became the source."""
        self.source = sc.default_speaker()
        self.default_id = self.source.id
        return self._drop_source_outputs()

    def set_source(self, speaker):
        """Use a device picked by the user as the source."""
        self.source = speaker
        try:
            self.default_id = sc.default_speaker().id
        except Exception:
            pass
        return self._drop_source_outputs()

    def available(self):
        """Speakers that can still be added (not the source, not already added)."""
        added = {o.speaker.id for o in self.outputs}
        return [s for s in sc.all_speakers() if s.id != self.source.id and s.id not in added]

    def add_output(self, speaker):
        out = Output(speaker)
        self.outputs.append(out)
        if self.running:
            out.start()
        return out

    def remove_output(self, out):
        out.stop()
        if out in self.outputs:
            self.outputs.remove(out)

    def start(self):
        if self.running:
            return
        self.error = None
        self.capture_stop = threading.Event()
        for out in self.outputs:
            if out.enabled:
                out.start()
        self.capture_thread = threading.Thread(
            target=self._capture, args=(self.capture_stop,), daemon=True
        )
        self.capture_thread.start()

    def stop(self):
        self.capture_stop.set()
        self.level = 0.0
        for out in self.outputs:
            out.stop()

    def set_enabled(self, out, on):
        out.enabled = on
        if on and self.running:
            out.start()
        elif not on:
            out.stop()

    def _capture(self, stop_event):
        try:
            mic = sc.get_microphone(id=self.source.id, include_loopback=True)
            with mic.recorder(samplerate=RATE, channels=2, blocksize=BUFFER) as recorder:
                while not stop_event.is_set():
                    data = recorder.record(numframes=BLOCK)
                    self.level = max(float(np.abs(data).max()), self.level * 0.9)
                    for out in list(self.outputs):
                        if out.enabled and out.running:
                            out.push(data)
        except Exception as error:
            self.error = str(error)


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

GREEN, GREEN_HOVER = "#2e9e5b", "#25804a"
RED, RED_HOVER = "#c0392b", "#992d22"
AMBER = "#e0a800"
GRAY = "#8a8f98"
MUTED = ("gray40", "gray65")

STATE_STYLE = {
    "playing": ("playing", "#2ecc71"),
    "open, waiting for audio": ("waiting for audio", AMBER),
    "starting...": ("starting...", AMBER),
    "error": ("error", "#e74c3c"),
    "off": ("off", GRAY),
}


# --------------------------------------------------------------------------
# "How to use" window
# --------------------------------------------------------------------------
def find_file(folder, name):
    """Look for <folder>/<name> next to the exe/script first, then inside the PyInstaller bundle."""
    roots = []
    if getattr(sys, "frozen", False):
        roots.append(os.path.dirname(sys.executable))
    else:
        roots.append(os.path.dirname(os.path.abspath(__file__)))
    if getattr(sys, "_MEIPASS", None):
        roots.append(sys._MEIPASS)
    for root in roots:
        path = os.path.join(root, folder, name)
        if os.path.isfile(path):
            return path
    return None


def find_image(name):
    return find_file("help_images", name)


def apply_icon(window):
    """Set the app icon. CustomTkinter sets its own icon after ~200 ms, so set ours a bit later."""
    path = find_file("assets", "app_icon.ico")
    if not path:
        return

    def _set():
        try:
            window.iconbitmap(path)
        except Exception:
            pass

    window.after(300, _set)


HELP_STEPS = [
    {
        "title": "Connect your headphones",
        "text": "Turn on every headphone you want to use and connect it to your PC "
                "(Settings > Bluetooth & devices). Wired headphones just need to be plugged in. "
                "Wait until Windows shows each one as Connected.",
        "button": ("Open Bluetooth settings", "ms-settings:bluetooth"),
        "image": "1_connect.png",
    },
    {
        "title": "Choose the source (your main headphone)",
        "text": "The source is the device your apps play to. It plays with no delay, and this app "
                "copies its audio to the other headphones. Pick your fastest device, usually the wired one.\n\n"
                "1. Right-click the speaker icon in the taskbar and choose Sound settings.\n"
                "2. Under Output, select the device you want as the source "
                "(on Windows 10 use the \"Choose your output device\" list).\n"
                "3. Come back to this app and press Use default. The name at the top should match.",
        "button": ("Open Sound settings", "ms-settings:sound"),
        "image": "2_default_output.png",
    },
    {
        "title": "Add the other headphones",
        "text": "Press + Add device, press Add next to each headphone you want to copy audio to, then press Done. "
                "If a headphone is missing, turn it on and press Rescan.\n\n"
                "For Bluetooth headphones, add the entry named Headphones or Stereo and skip the "
                "Hands-Free one.",
        "image": "3_add_device.png",
    },
    {
        "title": "Start mirroring",
        "text": "Press Start, then play music or a video. The Audio being captured bar should move, and each "
                "device should show a green \"playing\" dot.\n\n"
                "If the bar stays empty, the source is not the Windows default device. Go back to step 2.",
        "image": "4_start.png",
    },
    {
        "title": "Adjust and manage devices",
        "text": "Use a device's slider to change its volume (0 to 150%). Use its switch to turn it off without "
                "removing it, and the \u2715 button to remove it. You can add or remove devices while mirroring.\n\n"
                "To change the source, press Stop first.",
        "image": "5_manage.png",
    },
    {
        "title": "Tips",
        "text": "\u2022 Bluetooth headphones play 100 to 250 ms later than a wired source, so the copies are a little behind.\n"
                "\u2022 Three or more Bluetooth headphones on one laptop adapter may stutter.\n"
                "\u2022 To change the Windows default output: press Stop, change it in Windows, press Use default, then Start.\n"
                "\u2022 Do not mute the source device, or the copies may go silent.",
    },
]


class HelpDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.title("How to use")
        apply_icon(self)
        self.geometry("580x720")
        self.minsize(460, 460)
        self.transient(app)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._images = []  # keep references so images are not garbage collected

        ctk.CTkLabel(
            self, text="How to use", font=ctk.CTkFont(size=20, weight="bold")
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(16, 4))

        self.body = ctk.CTkScrollableFrame(self, corner_radius=12)
        self.body.grid(row=1, column=0, sticky="nsew", padx=16, pady=8)

        ctk.CTkButton(self, text="Close", width=100, command=self.destroy).grid(
            row=2, column=0, sticky="e", padx=16, pady=(4, 16)
        )

        for number, step in enumerate(HELP_STEPS, 1):
            self._add_step(number, step)
        self.after(150, self.lift)

    def _add_step(self, number, step):
        card = ctk.CTkFrame(self.body, corner_radius=12)
        card.pack(fill="x", padx=4, pady=8)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(12, 0))
        ctk.CTkLabel(
            head, text=str(number), width=28, height=28, corner_radius=14,
            fg_color=("#3b8ed0", "#1f6aa5"), text_color="white",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(side="left")
        ctk.CTkLabel(
            head, text=step["title"], font=ctk.CTkFont(size=15, weight="bold")
        ).pack(side="left", padx=10)

        ctk.CTkLabel(
            card, text=step["text"], anchor="w", justify="left", wraplength=470
        ).pack(fill="x", padx=14, pady=(8, 6))

        if step.get("button"):
            label, uri = step["button"]
            ctk.CTkButton(
                card, text=label, command=lambda u=uri: self._open(u)
            ).pack(anchor="w", padx=14, pady=(0, 8))

        if step.get("image"):
            self._add_image(card, step["image"])
        else:
            ctk.CTkFrame(card, height=6, fg_color="transparent").pack()

    def _add_image(self, card, name):
        path = find_image(name)
        if path:
            try:
                img = Image.open(path)
                width, height = img.size
                scale = min(1.0, 470 / width)
                picture = ctk.CTkImage(
                    light_image=img, dark_image=img,
                    size=(int(width * scale), int(height * scale)),
                )
                self._images.append(picture)
                ctk.CTkLabel(card, text="", image=picture).pack(padx=14, pady=(4, 14))
                return
            except Exception:
                pass
        box = ctk.CTkFrame(card, height=110, corner_radius=10, fg_color=("gray85", "gray20"))
        box.pack(fill="x", padx=14, pady=(4, 14))
        box.pack_propagate(False)
        ctk.CTkLabel(
            box, text_color=MUTED, justify="center",
            text=f"Screenshot not added yet\nSave one as help_images\\{name}",
        ).pack(expand=True)

    def _open(self, uri):
        try:
            os.startfile(uri)  # Windows only
        except Exception:
            pass


class AddDialog(ctk.CTkToplevel):
    """Popup that lists the devices that can still be added."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Add device")
        apply_icon(self)
        self.geometry("460x460")
        self.minsize(380, 320)
        self.transient(app)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            self, text="Available devices", font=ctk.CTkFont(size=16, weight="bold")
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(16, 4))

        self.list = ctk.CTkScrollableFrame(self, corner_radius=12)
        self.list.grid(row=1, column=0, sticky="nsew", padx=16, pady=8)

        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="ew", padx=16, pady=(4, 16))
        bottom.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            bottom, text="Rescan", width=100, fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"), text_color=("gray10", "gray90"),
            command=self.rescan,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(bottom, text="Done", width=100, command=self.destroy).grid(row=0, column=1)

        self.rescan()
        self.after(150, self._focus)

    def _focus(self):
        try:
            self.lift()
            self.focus()
            self.grab_set()
        except tk.TclError:
            pass

    def rescan(self):
        for child in self.list.winfo_children():
            child.destroy()
        try:
            speakers = self.app.engine.available()
        except Exception as error:
            ctk.CTkLabel(self.list, text=f"Could not list devices:\n{error}", wraplength=360).pack(pady=30)
            return
        if not speakers:
            ctk.CTkLabel(
                self.list, justify="left", wraplength=360, text_color=MUTED,
                text="No more devices found.\nTurn on or connect your headphone, then press Rescan.",
            ).pack(pady=30)
            return
        for speaker in speakers:
            row = ctk.CTkFrame(self.list, corner_radius=10)
            row.pack(fill="x", padx=4, pady=4)
            row.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                row, text=speaker.name, anchor="w", justify="left", wraplength=270,
            ).grid(row=0, column=0, sticky="w", padx=(12, 6), pady=10)
            ctk.CTkButton(
                row, text="Add", width=70,
                command=lambda sp=speaker, r=row: self.add(sp, r),
            ).grid(row=0, column=1, padx=(6, 12), pady=8)

    def add(self, speaker, row):
        self.app.add_device(speaker)
        row.destroy()
        if not self.list.winfo_children():
            self.rescan()  # shows the "no more devices" message


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Multi Headphones")
        apply_icon(self)
        self.geometry("580x700")
        self.minsize(500, 520)

        self.engine = Engine()
        self.cards = {}      # Output -> status label
        self.dialog = None
        self.help_dialog = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_list()
        self._build_footer()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.refresh_source()
        self.after(250, self.poll)

    # ---- layout ----------------------------------------------------------
    def _build_header(self):
        header = ctk.CTkFrame(self, corner_radius=14)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)

        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="w", padx=16, pady=(14, 0))
        logo_path = find_file("assets", "logo.png")
        if logo_path:
            try:
                logo = Image.open(logo_path)
                self.logo_img = ctk.CTkImage(light_image=logo, dark_image=logo, size=(40, 40))
                ctk.CTkLabel(brand, text="", image=self.logo_img).pack(side="left", padx=(0, 10))
            except Exception:
                pass
        ctk.CTkLabel(
            brand, text="Multi Headphones",
            font=ctk.CTkFont(size=22, weight="bold"),
        ).pack(side="left")

        theme = ctk.CTkSegmentedButton(
            header, values=["Dark", "Light"], width=120,
            command=lambda v: ctk.set_appearance_mode(v),
        )
        theme.set("Dark")
        theme.grid(row=0, column=1, padx=16, pady=(14, 0), sticky="e")

        ctk.CTkLabel(
            header, text="SOURCE (the device your apps play to, no delay)",
            font=ctk.CTkFont(size=11), text_color=MUTED,
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(10, 0))

        self.source_menu = ctk.CTkOptionMenu(
            header, values=["..."], command=self.on_source_chosen,
            dynamic_resizing=False, anchor="w", height=32,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.source_menu.grid(row=2, column=0, sticky="ew", padx=(16, 8), pady=(4, 0))
        self.source_btn = ctk.CTkButton(
            header, text="Use default", width=90, height=32,
            fg_color=("gray75", "gray30"), hover_color=("gray65", "gray40"),
            text_color=("gray10", "gray90"), command=self.refresh_source,
        )
        self.source_btn.grid(row=2, column=1, padx=(0, 16), pady=(4, 0), sticky="e")

        self.source_warning = ctk.CTkLabel(
            header, anchor="w", justify="left", wraplength=330, text_color=AMBER,
            font=ctk.CTkFont(size=12),
            text="This is not the Windows default device, so apps may not play to it. "
                 "Set it as the default output in Windows.",
        )
        self.source_warning.grid(row=3, column=0, sticky="w", padx=16, pady=(6, 0))
        self.sound_btn = ctk.CTkButton(
            header, text="Sound settings", width=110, height=26,
            command=self.open_sound_settings,
        )
        self.sound_btn.grid(row=3, column=1, padx=(0, 16), pady=(6, 0), sticky="e")
        self.source_warning.grid_remove()
        self.sound_btn.grid_remove()

        ctk.CTkLabel(
            header, text="AUDIO BEING CAPTURED",
            font=ctk.CTkFont(size=11), text_color=MUTED,
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=16, pady=(10, 0))
        self.level_bar = ctk.CTkProgressBar(header, height=10, progress_color="#2ecc71")
        self.level_bar.set(0)
        self.level_bar.grid(row=5, column=0, columnspan=2, sticky="ew", padx=16, pady=(4, 16))

    def _build_list(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=20, pady=(8, 0))
        bar.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            bar, text="Copy audio to", font=ctk.CTkFont(size=15, weight="bold")
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            bar, text="+ Add device", width=120, height=32,
            font=ctk.CTkFont(size=13, weight="bold"), command=self.open_add_dialog,
        ).grid(row=0, column=1, sticky="e")

        self.list = ctk.CTkScrollableFrame(self, corner_radius=14)
        self.list.grid(row=2, column=0, sticky="nsew", padx=16, pady=8)
        self.empty_label = ctk.CTkLabel(
            self.list, justify="center", wraplength=400, text_color=MUTED,
            text="No devices added yet.\nPress  + Add device  to choose the headphones to copy audio to.",
        )
        self.empty_label.pack(pady=40)

    def _build_footer(self):
        footer = ctk.CTkFrame(self, corner_radius=14)
        footer.grid(row=3, column=0, sticky="ew", padx=16, pady=(8, 16))
        footer.grid_columnconfigure(1, weight=1)

        self.start_btn = ctk.CTkButton(
            footer, text="Start", width=130, height=40,
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color=GREEN, hover_color=GREEN_HOVER, command=self.toggle,
        )
        self.start_btn.grid(row=0, column=0, padx=(14, 8), pady=14)

        self.status = ctk.CTkLabel(footer, text="Stopped", anchor="w", justify="left", wraplength=340)
        self.status.grid(row=0, column=1, sticky="ew", padx=12, pady=14)

        ctk.CTkButton(
            footer, text="How to use", width=100, height=40,
            fg_color=("gray75", "gray30"), hover_color=("gray65", "gray40"),
            text_color=("gray10", "gray90"), command=self.open_help,
        ).grid(row=0, column=2, padx=(8, 14), pady=14)

    def _make_card(self, out):
        card = ctk.CTkFrame(self.list, corner_radius=12)
        card.pack(fill="x", padx=4, pady=6)
        card.grid_columnconfigure(0, weight=1)
        out.card = card

        ctk.CTkLabel(
            card, text=out.speaker.name, anchor="w", justify="left", wraplength=300,
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=(14, 6), pady=(12, 2))

        var = tk.BooleanVar(value=out.enabled)
        out.switch_var = var
        ctk.CTkSwitch(
            card, text="", width=46, variable=var,
            command=lambda o=out, v=var: self.engine.set_enabled(o, v.get()),
        ).grid(row=0, column=1, padx=6, pady=(12, 2))

        ctk.CTkButton(
            card, text="\u2715", width=28, height=28, fg_color="transparent",
            hover_color=RED, text_color=MUTED,
            command=lambda o=out: self.remove_device(o),
        ).grid(row=0, column=2, padx=(0, 10), pady=(12, 2))

        vol = ctk.CTkFrame(card, fg_color="transparent")
        vol.grid(row=1, column=0, columnspan=3, sticky="ew", padx=14)
        vol.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(vol, text="Volume", text_color=MUTED).grid(row=0, column=0, padx=(0, 8))
        percent = ctk.CTkLabel(vol, text=f"{int(round(out.gain * 100))}%", width=48, anchor="e")

        def on_slide(value, o=out, label=percent):
            pct = int(round(value))
            o.gain = pct / 100.0
            label.configure(text=f"{pct}%")

        slider = ctk.CTkSlider(vol, from_=0, to=150, number_of_steps=150, command=on_slide)
        slider.set(out.gain * 100)
        slider.grid(row=0, column=1, sticky="ew")
        percent.grid(row=0, column=2, padx=(8, 0))

        status = ctk.CTkLabel(card, text="\u25cf off", anchor="w", text_color=GRAY)
        status.grid(row=2, column=0, columnspan=3, sticky="w", padx=14, pady=(2, 12))
        self.cards[out] = status

    # ---- actions ---------------------------------------------------------
    def _update_empty(self):
        if self.engine.outputs:
            self.empty_label.pack_forget()
        elif not self.empty_label.winfo_ismapped():
            self.empty_label.pack(pady=40)

    def refresh_source(self):
        if self.engine.running:
            return
        try:
            dropped = self.engine.refresh_source()
        except Exception as error:
            self.status.configure(text=f"Could not read default device: {error}")
            return
        for out in dropped:
            self.cards.pop(out, None)
            out.card.destroy()
        self._sync_source_menu()
        self._update_empty()

    def _sync_source_menu(self):
        try:
            speakers = self.engine.list_speakers()
        except Exception as error:
            self.status.configure(text=f"Could not list devices: {error}")
            speakers = []
        names = [sp.name for sp in speakers]
        self.source_speakers = {}
        for sp in speakers:
            label = sp.name if names.count(sp.name) == 1 else f"{sp.name} ({sp.id[-4:]})"
            self.source_speakers[label] = sp
        current = next(
            (lab for lab, sp in self.source_speakers.items() if sp.id == self.engine.source.id), None
        )
        if current is None:
            current = self.engine.source.name
            self.source_speakers[current] = self.engine.source
        self.source_menu.configure(values=list(self.source_speakers))
        self.source_menu.set(current)
        self._update_source_warning()

    def _update_source_warning(self):
        if self.engine.default_id and self.engine.source.id != self.engine.default_id:
            self.source_warning.grid()
            self.sound_btn.grid()
        else:
            self.source_warning.grid_remove()
            self.sound_btn.grid_remove()

    def on_source_chosen(self, label):
        if self.engine.running:
            self._sync_source_menu()
            return
        speaker = self.source_speakers.get(label)
        if speaker is None:
            return
        for out in self.engine.set_source(speaker):
            self.cards.pop(out, None)
            out.card.destroy()
        self._update_source_warning()
        self._update_empty()

    def open_sound_settings(self):
        try:
            os.startfile("ms-settings:sound")  # Windows only
        except Exception as error:
            self.status.configure(text=f"Could not open settings: {error}")

    def open_help(self):
        if self.help_dialog is not None and self.help_dialog.winfo_exists():
            self.help_dialog.lift()
            return
        self.help_dialog = HelpDialog(self)

    def open_add_dialog(self):
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        self.dialog = AddDialog(self)

    def add_device(self, speaker):
        out = self.engine.add_output(speaker)
        self._update_empty()
        self._make_card(out)

    def remove_device(self, out):
        self.engine.remove_output(out)
        self.cards.pop(out, None)
        out.card.destroy()
        self._update_empty()

    def toggle(self):
        if self.engine.running:
            self.engine.stop()
            self._set_idle("Stopped")
        else:
            if not self.engine.outputs:
                self.status.configure(text="Add a device first")
                return
            self.engine.start()
            self.status.configure(text="Mirroring...")
            self.start_btn.configure(text="Stop", fg_color=RED, hover_color=RED_HOVER)
            self.source_btn.configure(state="disabled")
            self.source_menu.configure(state="disabled")

    def _set_idle(self, message):
        self.status.configure(text=message)
        self.start_btn.configure(text="Start", fg_color=GREEN, hover_color=GREEN_HOVER)
        self.source_btn.configure(state="normal")
        self.source_menu.configure(state="normal")

    def poll(self):
        # Level meter
        level = min(1.0, self.engine.level ** 0.5)
        color = "#2ecc71" if level < 0.7 else (AMBER if level < 0.92 else "#e74c3c")
        self.level_bar.configure(progress_color=color)
        self.level_bar.set(level)

        # Per-device status + errors (e.g. headphone disconnected)
        for out, label in list(self.cards.items()):
            text, dot = STATE_STYLE.get(out.state, (out.state, GRAY))
            if not out.enabled:
                text, dot = "off", GRAY
            label.configure(text=f"\u25cf {text}", text_color=dot)
            if out.error:
                self.status.configure(text=f"{out.speaker.name} stopped: {out.error}")
                out.error = None
                out.enabled = False
                out.switch_var.set(False)

        # Capture thread died on its own
        if self.start_btn.cget("text") == "Stop" and not self.engine.running:
            self.engine.stop()
            self._set_idle(f"Stopped: {self.engine.error or 'capture stopped'}")

        self.after(250, self.poll)

    def on_close(self):
        self.engine.stop()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()