"""The bot's window: the phone screen, what the bot is doing, and buttons to tell it what to do.

    python live_view.py --serial <adb serial>
"""
import ctypes
import json
import os
import subprocess
import sys
import time
import tkinter as tk
from tkinter import messagebox

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageTk

import auto
import rarity
import settings

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS, FOUND = os.path.join(HERE, "logs"), os.path.join(HERE, "found")
PHONE_H = 800
PHONE_W = int(PHONE_H * 1080 / 2412)
BG, CARD, FIELD, HOVER = "#0e1116", "#171b22", "#222834", "#2c3444"
INK, MUTED, FAINT = "#e8ecf4", "#8b95a9", "#566074"
BLUE, BLUE_HI, RED, GREEN, GOLD = "#4c7dff", "#6a93ff", "#f0525f", "#3ddc97", "#ffcc55"
SPOTS = ["left", "middle", "right"]


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default                                  # not there yet, or being written


def found_cards():
    try:
        with open(os.path.join(FOUND, "found.jsonl"), encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError):
        return []


def overlay(img, info):
    """Boxes and labels for what the bot reads during a battle, drawn on the (resized) screenshot."""
    k = PHONE_H / 2412
    st = info.get("state")
    if not st or time.time() - info.get("time", 0) > 20:
        return img

    def tag(text, x, y, color):
        text = text.encode("ascii", "replace").decode()
        cv2.rectangle(img, (x, y - 12), (x + 7 * len(text) + 4, y + 3), (20, 20, 20), -1)
        cv2.putText(img, text, (x + 2, y), cv2.FONT_HERSHEY_SIMPLEX, 0.38, color, 1, cv2.LINE_AA)

    for side, color in (("opp", (80, 80, 255)), ("me", (90, 220, 90))):
        for s in [st[side]["active"]] + st[side]["bench"]:
            if s and s.get("box") and s["name"] != "unknown":
                x0, y0, x1, y1 = [int(v * k) for v in s["box"]]
                cv2.rectangle(img, (x0, y0), (x1, y1), color, 2)
                tag(s["name"][:16] + (f" {s['hp']}" if "hp" in s else ""), x0 + 2, y0 + 14, color)
    return img


def alive(pid):
    """Is that process still running?  (os.kill(pid, 0) would end it on Windows.)"""
    if not hasattr(ctypes, "windll"):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return code.value == 259                                # still active


def clean(line):
    """A log line without its time stamp, in words."""
    line = line.strip()
    head, _, rest = line.partition(" ")
    if head.replace(".", "").isdigit():
        line = rest.strip()
    return line.replace("_", " ")


class Jobs:
    """The one thing driving the phone right now."""

    def __init__(self, serial):
        self.serial, self.proc, self.name, self.log, self.started = serial, None, "", "", 0.0
        self.awake = self.spawn("keepalive.py")[0]

    def spawn(self, *args):
        os.makedirs(LOGS, exist_ok=True)
        log = os.path.join(LOGS, f"job_{os.path.splitext(args[0])[0]}.log")
        python = sys.executable.replace("pythonw.exe", "python.exe")
        with open(log, "w", encoding="utf-8") as out:
            proc = subprocess.Popen([python, "-u", *args, *(["--serial", self.serial] if self.serial else [])], cwd=HERE,
                                    stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return proc, log

    def own(self):
        return self.proc is not None and self.proc.poll() is None

    def outside(self):
        """A bot started somewhere else (a terminal, another window) is working."""
        if self.own():
            return False
        info = read_json(os.path.join(LOGS, "live.json"), {})
        age = time.time() - info.get("time", 0)
        return age < 90 and alive(info["pid"]) if info.get("pid") else age < 15

    def busy(self):
        return self.own() or self.outside()

    def title(self):
        if self.own():
            return self.name
        return read_json(os.path.join(LOGS, "live.json"), {}).get("job", "Bot") + " (started outside this window)"

    def start(self, name, *args):
        for f in ("STOP", "STOP_REC"):
            if os.path.exists(os.path.join(HERE, f)):
                os.remove(os.path.join(HERE, f))
        self.proc, self.log = self.spawn(*args)
        self.name, self.started = name, time.time()

    def stop(self):
        open(os.path.join(HERE, "STOP"), "w").close()

    def recent(self):
        """What the working bot has said lately, newest last."""
        info = read_json(os.path.join(LOGS, "live.json"), {})
        fresh = info.get("time", 0) >= self.started if self.own() else self.outside()
        return info.get("log", []) if fresh else []

    def lines(self, n=200):
        if self.busy() and self.recent():
            return self.recent()[-n:]
        try:
            with open(self.log, encoding="utf-8", errors="replace") as f:
                return [l.rstrip() for l in f if l.strip() and "Warn" not in l and "super(" not in l][-n:]
        except OSError:
            return []

    def doing(self):
        """(what is happening, what the bot is thinking)"""
        last = read_json(os.path.join(LOGS, "status.json"), {})
        if not self.busy():
            if self.proc is not None and last.get("time", 0) >= self.started:
                return last["doing"], ""
            return ("Stopped." if self.proc is not None else "Nothing running. Pick a job on the right."), ""
        recent = self.recent()
        for line in reversed(recent):
            if " ACTION " in line:                            # a battle decision and its reason
                move, _, why = clean(line)[len("ACTION "):].partition(" - ")
                board = read_json(os.path.join(LOGS, "live.json"), {}).get("state") or {}
                me, opp = board.get("me", {}).get("active"), board.get("opp", {}).get("active")
                versus = f"{me['name']} {me.get('hp', '?')} HP vs {opp['name']} {opp.get('hp', '?')} HP" if me and opp and "unknown" not in (me["name"], opp["name"]) else ""
                return f"Battling: {move.strip()}", "  \u00b7  ".join(x for x in (why.strip(), versus) if x)
            if "STATUS " in line:
                after = recent[recent.index(line) + 1:]
                return clean(line)[len("STATUS "):], clean(after[-1]) if after else ""
        if recent:
            return "Working", clean(recent[-1].splitlines()[0])
        return "Starting (loading can take a minute)", ""


_pills = {}


def pill(w, h, fill, outline=None, r=None):
    """A smooth rounded rectangle, drawn large and shrunk."""
    key = (w, h, fill, outline, r)
    if key not in _pills:
        k, r = 4, h // 2 if r is None else r
        im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
        ImageDraw.Draw(im).rounded_rectangle((k, k, w * k - k - 1, h * k - k - 1), r * k, fill=fill,
                                             outline=outline, width=2 * k if outline else 0)
        _pills[key] = ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS))
    return _pills[key]


class Button(tk.Label):
    """A flat rounded button that lights up under the pointer."""

    def __init__(self, parent, text, command, w, h=40, fill=FIELD, hover=HOVER, fg=INK, size=10, r=10, bg=CARD):
        super().__init__(parent, text=text, compound="center", bg=bg, bd=0, padx=0, pady=0, cursor="hand2",
                         font=("Segoe UI Semibold", size))
        self.command, self.shape, self.look, self.enabled, self.over = command, (w, h, r), (fill, hover, fg), True, False
        self.bind("<Button-1>", lambda _: self.enabled and self.command())
        self.bind("<Enter>", lambda _: self.paint(over=True))
        self.bind("<Leave>", lambda _: self.paint(over=False))
        self.paint()

    def paint(self, over=None, fill=None, hover=None, fg=None, enabled=None):
        self.over = self.over if over is None else over
        self.enabled = self.enabled if enabled is None else enabled
        self.look = (fill or self.look[0], hover or self.look[1], fg or self.look[2])
        w, h, r = self.shape
        colour = FIELD if not self.enabled else self.look[1 if self.over else 0]
        self.configure(image=pill(w, h, colour, r=r), fg=self.look[2] if self.enabled else FAINT,
                       cursor="hand2" if self.enabled else "arrow")


class Choice(tk.Frame):
    """One of a few options, side by side."""

    def __init__(self, parent, labels, value, width, command=None, bg=CARD):
        super().__init__(parent, bg=bg)
        self.value, self.command, self.buttons = value, command, []
        for i, text in enumerate(labels):
            b = Button(self, text, lambda i=i: self.pick(i), width, 36, bg=bg)
            b.pack(side="left", padx=(0, 6))
            self.buttons.append(b)
        self.pick(value, quiet=True)

    def pick(self, i, quiet=False):
        self.value = i
        for n, b in enumerate(self.buttons):
            b.paint(fill=BLUE if n == i else FIELD, hover=BLUE_HI if n == i else HOVER, fg="white" if n == i else MUTED)
        if self.command and not quiet:
            self.command()


class Stepper(tk.Frame):
    def __init__(self, parent, value, low, high, step=1):
        super().__init__(parent, bg=CARD)
        self.low, self.high, self.step = low, high, step
        self.var = tk.StringVar(value=str(value))
        Button(self, "-", lambda: self.move(-1), 34, 34).pack(side="left")
        tk.Entry(self, textvariable=self.var, width=4, justify="center", bg=CARD, fg=INK, insertbackground=INK,
                 relief="flat", font=("Segoe UI Semibold", 13)).pack(side="left", padx=4)
        Button(self, "+", lambda: self.move(1), 34, 34).pack(side="left")

    def get(self):
        try:
            return max(self.low, min(self.high, int(self.var.get())))
        except ValueError:
            return self.low

    def move(self, way):
        self.var.set(str(max(self.low, min(self.high, self.get() + way * self.step))))


class Switch(tk.Label):
    def __init__(self, parent, on):
        super().__init__(parent, bg=CARD, bd=0, cursor="hand2")
        self.on = on
        self.bind("<Button-1>", lambda _: self.set(not self.on))
        self.set(on)

    def set(self, on):
        self.on = on
        k = 4
        im = Image.new("RGBA", (46 * k, 26 * k), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, 46 * k - 1, 26 * k - 1), 13 * k, fill=BLUE if on else HOVER)
        x = (23 if on else 3) * k
        d.ellipse((x, 3 * k, x + 20 * k, 23 * k), fill="white" if on else MUTED)
        self.image = ImageTk.PhotoImage(im.resize((46, 26), Image.LANCZOS))
        self.configure(image=self.image)


class Chip(tk.Label):
    """A rarity: the game's own icons and its name; click to be told about it."""
    W, H = 268, 40

    def __init__(self, parent, key, on):
        super().__init__(parent, bg=CARD, bd=0, cursor="hand2")
        self.key, self.on, self.over = key, on, False
        icon = Image.open(os.path.join(HERE, "templates", "rarity", key[:-1] + ".png")).convert("RGBA")
        h = 19
        self.icon = icon.resize((max(1, round(icon.width * h / icon.height)), h), Image.LANCZOS)
        self.bind("<Button-1>", lambda _: self.set(not self.on))
        self.bind("<Enter>", lambda _: self.set(self.on, True))
        self.bind("<Leave>", lambda _: self.set(self.on, False))
        self.set(on)

    def set(self, on, over=None):
        self.on, self.over = on, self.over if over is None else over
        k = 3
        im = Image.new("RGBA", (self.W * k, self.H * k), (0, 0, 0, 0))
        fill = "#1d2a4d" if on else (HOVER if self.over else FIELD)
        ImageDraw.Draw(im).rounded_rectangle((k, k, self.W * k - k, self.H * k - k), 10 * k, fill=fill,
                                             outline=BLUE if on else None, width=2 * k)
        im = im.resize((self.W, self.H), Image.LANCZOS)
        for i in range(int(self.key[-1])):
            im.alpha_composite(self.icon, (10 + i * (self.icon.width - 2), (self.H - self.icon.height) // 2))
        self.image = ImageTk.PhotoImage(im)
        self.configure(image=self.image, text=rarity.label(self.key), compound="center", fg=INK if on else MUTED,
                       font=("Segoe UI Semibold" if on else "Segoe UI", 9))


def dark_title_bar(root):
    try:                                                    # Windows 10/11: dark caption to match
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        for attr, value in ((20, 1), (35, 0x0016110E), (36, 0x00F4ECE8)):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(ctypes.c_int(value)), 4)
    except (AttributeError, OSError):
        pass


def label(parent, text="", fg=INK, size=10, bold=False, bg=CARD, **kw):
    return tk.Label(parent, text=text, fg=fg, bg=bg, font=("Segoe UI Semibold" if bold else "Segoe UI", size), **kw)


class App:
    def __init__(self, root, serial):
        self.root, self.jobs = root, Jobs(serial)
        self.user = settings.user()
        self.photo, self.thumb, self.was_busy, self.seen_found, self.shown = None, None, False, None, 0
        root.title("PTCGP bot")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.go_buttons = []

        left = tk.Frame(root, bg=BG)
        left.pack(side="left", anchor="n", padx=(16, 8), pady=16)
        frame = tk.Frame(left, bg=CARD, padx=6, pady=6)
        frame.pack()
        self.screen = tk.Label(frame, bg="#000000", bd=0)
        self.screen.pack()
        self.screen_age = label(left, fg=FAINT, size=9, bg=BG)
        self.screen_age.pack(anchor="w", pady=(6, 0))

        right = tk.Frame(root, bg=BG)
        right.pack(side="left", fill="y", padx=(8, 16), pady=16)
        now = tk.Frame(right, bg=CARD, padx=20, pady=16)
        now.pack(fill="x")
        head = tk.Frame(now, bg=CARD)
        head.pack(fill="x")
        self.dot = label(head, "\u25cf", MUTED, 12)
        self.dot.pack(side="left")
        self.job_name = label(head, "IDLE", MUTED, 9, True)
        self.job_name.pack(side="left", padx=8)
        self.stop_button = Button(head, "Stop", self.jobs.stop, 90, 32, fill=RED, hover="#ff6b77", fg="white")
        self.stop_button.pack(side="right")
        self.doing = label(now, fg=INK, size=15, wraplength=530, justify="left", anchor="nw", height=2, width=46)
        self.doing.pack(fill="x", pady=(10, 0))
        self.thought = label(now, fg=MUTED, size=10, wraplength=540, justify="left", anchor="nw", height=2, width=60)
        self.thought.pack(fill="x")

        self.banner = Button(right, "", self.open_found, 590, 40, fill="#3a2f12", hover="#4a3c17", fg=GOLD, bg=BG)
        bar = tk.Frame(right, bg=BG)
        bar.pack(fill="x", pady=(14, 8))
        self.tabs = Choice(bar, ["Auto", "Open packs", "Play", "Found cards", "Details"], 0, 112, self.show_tab, bg=BG)
        self.tabs.pack(side="left")
        self.bar = bar
        holder = tk.Frame(right, bg=CARD)
        holder.pack(fill="both", expand=True)
        holder.grid_propagate(True)
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        self.pages = []
        for build in (self.build_auto, self.build_packs, self.build_play, self.build_found, self.build_log):
            page = tk.Frame(holder, bg=CARD, padx=20, pady=18)
            page.grid(row=0, column=0, sticky="nsew")
            build(page)
            self.pages.append(page)
        self.show_tab()
        dark_title_bar(root)
        self.refresh_found()
        self.tick()

    def show_tab(self):
        self.pages[self.tabs.value].tkraise()

    def go_button(self, parent, text, command, primary=True):
        b = Button(parent, text, command, 550, 46, fill=BLUE if primary else FIELD, hover=BLUE_HI if primary else HOVER,
                   fg="white" if primary else INK, size=11, r=12)
        self.go_buttons.append(b)
        return b

    # ------------------------------------------------------------------ pages
    def build_auto(self, f):
        cfg = self.user["auto"]
        label(f, "EVERY DAY, IN THIS ORDER", MUTED, 9, True).pack(anchor="w")
        label(f, "The game is opened first. Switch steps on or off and move them with the arrows.", FAINT, 9).pack(anchor="w", pady=(2, 8))
        self.steps_box = tk.Frame(f, bg=CARD)
        self.steps_box.pack(fill="x")
        self.steps = []
        for key, on in cfg["order"]:
            row = tk.Frame(self.steps_box, bg=CARD)
            number = label(row, "", FAINT, 11, True, width=2)
            number.pack(side="left")
            label(row, auto.NAMES[key], size=11).pack(side="left", padx=8)
            switch = Switch(row, on)
            switch.pack(side="right")
            step = (key, row, number, switch)
            Button(row, "\u25bc", lambda s=step: self.move(s, 1), 34, 30, size=8).pack(side="right", padx=(4, 14))
            Button(row, "\u25b2", lambda s=step: self.move(s, -1), 34, 30, size=8).pack(side="right")
            self.steps.append(step)
        self.layout_steps()
        tk.Frame(f, bg=FIELD, height=1).pack(fill="x", pady=16)
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x")
        label(row, "Extra games to play").pack(side="left")
        self.auto_games = Stepper(row, cfg["games"], 1, 10)
        self.auto_games.pack(side="right")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=(10, 0))
        label(row, "Run again every day at (24h)").pack(side="left")
        self.clock = tk.StringVar(value=cfg["time"])
        tk.Entry(row, textvariable=self.clock, width=6, justify="center", bg=FIELD, fg=INK, insertbackground=INK,
                 relief="flat", font=("Segoe UI Semibold", 12)).pack(side="right", ipady=4)
        label(f, "Packs follow the Open packs tab; an hourglass limit applies to every daily run.\n"
                 "Keep this window open and the phone plugged in and unlocked.", FAINT, 9, justify="left").pack(anchor="w", pady=(14, 0))
        self.go_button(f, "Start auto mode", lambda: self.run("Auto mode", "auto.py")).pack(side="bottom", pady=(14, 0))

    def layout_steps(self):
        for i, (_, row, number, _) in enumerate(self.steps):
            row.pack_forget()
            number.configure(text=str(i + 1))
        for _, row, _, _ in self.steps:
            row.pack(fill="x", pady=4)

    def move(self, step, way):
        i = self.steps.index(step)
        j = max(0, min(len(self.steps) - 1, i + way))
        self.steps[i], self.steps[j] = self.steps[j], self.steps[i]
        self.layout_steps()

    def build_packs(self, f):
        label(f, "BOOSTER", MUTED, 9, True).pack(anchor="w")
        self.booster = Choice(f, ["Left", "Middle", "Right"], SPOTS.index(self.user["booster"]), 179)
        self.booster.pack(anchor="w", pady=(6, 2))
        self.booster_name = label(f, fg=FAINT, size=9)
        self.booster_name.pack(anchor="w")
        self.fill_boosters()

        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=(12, 0))
        label(row, "Packs to open").pack(side="left")
        self.count = Stepper(row, self.user["packs"], 1, 50)
        self.count.pack(side="right")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=(10, 0))
        label(row, "Use hourglasses when free packs run out").pack(side="left")
        self.glasses = Switch(row, self.user["use_hourglasses"])
        self.glasses.pack(side="right")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=(10, 0))
        label(row, "Spend at most").pack(side="left")
        label(row, "12 per pack \u00b7 Poke Gold is never used", FAINT, 9).pack(side="left", padx=10)
        self.budget = Stepper(row, self.user["max_hourglasses"], 0, 999, 12)
        self.budget.pack(side="right")

        tk.Frame(f, bg=FIELD, height=1).pack(fill="x", pady=16)
        label(f, "SCREENSHOT AND TELL ME WHEN I GET", MUTED, 9, True).pack(anchor="w", pady=(0, 6))
        box = tk.Frame(f, bg=CARD)
        box.pack(fill="x")
        self.watch = {}
        for i, key in enumerate(rarity.KEYS):
            chip = Chip(box, key, key in self.user["watch"])
            chip.grid(row=i % 5, column=i // 5, padx=(0, 12) if i < 5 else 0, pady=3)
            self.watch[key] = chip
        self.go_button(f, "Open packs", lambda: self.run("Opening packs", "chores.py", "packs")).pack(side="bottom", pady=(14, 0))

    def build_play(self, f):
        label(f, "BATTLES", MUTED, 9, True).pack(anchor="w")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=(8, 10))
        label(row, "Games to play").pack(side="left")
        self.games = Stepper(row, 1, 1, 100)
        self.games.pack(side="right")
        self.go_button(f, "Play Random Battle (Beginner)",
                       lambda: self.run("Battle", "run_bot.py", "--games", str(self.games.get()))).pack()
        tk.Frame(f, bg=FIELD, height=1).pack(fill="x", pady=20)
        label(f, "CHORES", MUTED, 9, True).pack(anchor="w", pady=(0, 8))
        self.go_button(f, "Claim finished missions", lambda: self.run("Claiming missions", "chores.py", "missions"), False).pack()
        self.go_button(f, "Check free packs, hourglasses and booster names",
                       lambda: self.run("Checking", "chores.py", "check"), False).pack(pady=(10, 0))

    def build_found(self, f):
        self.found_list = tk.Listbox(f, font=("Segoe UI", 10), height=22, width=34, bd=0, highlightthickness=0,
                                     activestyle="none", bg=FIELD, fg=INK, selectbackground=BLUE, selectforeground="white")
        self.found_list.pack(side="left", fill="y")
        self.found_list.bind("<<ListboxSelect>>", self.show_card)
        self.found_list.bind("<Double-Button-1>", self.open_card)
        self.preview = label(f, "Cards you asked about show up here.\nDouble-click one to open it.", MUTED, wraplength=250)
        self.preview.pack(side="left", fill="both", expand=True, padx=(16, 0))

    def build_log(self, f):
        self.log = tk.Text(f, font=("Consolas", 9), height=30, width=76, bd=0, highlightthickness=0, bg=BG, fg=MUTED,
                           padx=10, pady=10, state="disabled")
        self.log.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ actions
    def fill_boosters(self):
        names = settings.user().get("booster_names") or ["", "", ""]
        found = [f"{spot}: {name}" for spot, name in zip(("Left", "Middle", "Right"), names) if name]
        self.booster_name.configure(text="   ".join(found) if found else "Run the check on the next tab to read the pack names.")

    def save(self):
        self.user = settings.user()
        self.user.update(booster=SPOTS[self.booster.value], packs=self.count.get(), use_hourglasses=self.glasses.on,
                         max_hourglasses=self.budget.get(), watch=[k for k, c in self.watch.items() if c.on],
                         auto={"order": [[k, sw.on] for k, _, _, sw in self.steps], "games": self.auto_games.get(),
                               "time": self.clock.get().strip()})
        settings.save_user(self.user)

    def run(self, name, *args):
        if self.jobs.busy():
            return
        self.save()
        daily = args[0] == "auto.py" and ["packs", True] in self.user["auto"]["order"]
        if (daily or args[:2] == ("chores.py", "packs")) and self.user["use_hourglasses"] and not messagebox.askyesno(
                "Use hourglasses?", f"The bot may spend up to {self.user['max_hourglasses']} hourglasses " +
                ("EVERY DAY while auto mode runs. " if daily else "this run. ") + "Go ahead?"):
            return
        self.jobs.start(name, *args)

    def show_card(self, _=None):
        pick = self.found_list.curselection()
        cards = list(reversed(found_cards()))
        if not pick or pick[0] >= len(cards):
            return
        try:
            im = Image.open(os.path.join(FOUND, cards[pick[0]]["file"]))
        except OSError:
            return
        im.thumbnail((250, 560))
        self.thumb = ImageTk.PhotoImage(im)
        self.preview.configure(image=self.thumb, text="")

    def open_card(self, _=None):
        pick = self.found_list.curselection()
        cards = list(reversed(found_cards()))
        if pick and pick[0] < len(cards):
            os.startfile(os.path.join(FOUND, cards[pick[0]]["file"]))

    def open_found(self):
        self.tabs.pick(3)
        self.banner.pack_forget()
        settings.save_user(dict(settings.user(), seen_found=len(found_cards())))

    def refresh_found(self):
        cards = found_cards()
        if len(cards) != self.seen_found:
            self.seen_found = len(cards)
            self.found_list.delete(0, "end")
            for c in reversed(cards):
                self.found_list.insert("end", f"{c['time']}   {c['label']}")
        new = len(cards) - settings.user().get("seen_found", 0)
        if new > 0:
            self.banner.configure(text=f"\u2605  While you were away: {new} card(s) you asked about. Click to see.")
            self.banner.pack(pady=(12, 0), before=self.bar)

    # ------------------------------------------------------------------ refresh
    def tick(self):
        info = read_json(os.path.join(LOGS, "live.json"), {})
        path = os.path.join(LOGS, "live.jpg")
        frame = cv2.imread(path) if os.path.exists(path) else None
        if frame is not None:
            frame = cv2.resize(frame, (PHONE_W, PHONE_H), interpolation=cv2.INTER_AREA)
            frame = overlay(frame, info)                  # draws nothing unless a battle is being read
            age = time.time() - os.path.getmtime(path)
            self.screen_age.configure(text="live" if age < 5 else f"last picture {age:.0f}s ago - it updates while a job runs")
        else:
            frame = np.zeros((PHONE_H, PHONE_W, 3), np.uint8)
        self.photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
        self.screen.configure(image=self.photo)

        busy = self.jobs.busy()
        self.dot.configure(fg=GREEN if busy else FAINT)
        self.job_name.configure(text=self.jobs.title().upper() if busy else "IDLE", fg=GREEN if busy else MUTED)
        headline, thinking = self.jobs.doing()
        self.doing.configure(text=headline)
        self.thought.configure(text=thinking)
        if busy != self.stop_button.enabled:
            self.stop_button.paint(enabled=busy)
        for button in self.go_buttons:
            if button.enabled == busy:
                button.paint(enabled=not busy)
        if self.was_busy and not busy:
            self.fill_boosters()
        self.was_busy = busy
        lines = self.jobs.lines()
        if lines and hash(tuple(lines[-3:])) + len(lines) != self.shown:
            self.shown = hash(tuple(lines[-3:])) + len(lines)
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("end", "\n".join(lines))
            self.log.see("end")
            self.log.configure(state="disabled")
        self.refresh_found()
        self.root.after(120, self.tick)

    def quit(self):
        if self.jobs.own() and not messagebox.askyesno("Close", "The bot is still working. Stop it and close?"):
            return
        self.save()
        if self.jobs.own():
            self.jobs.stop()
        self.jobs.awake.kill()
        self.root.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # sharp text
    except (AttributeError, OSError):
        pass
    serial = sys.argv[sys.argv.index("--serial") + 1] if "--serial" in sys.argv else None
    root = tk.Tk()
    App(root, serial)
    root.mainloop()


if __name__ == "__main__":
    main()
