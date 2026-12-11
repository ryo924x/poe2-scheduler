# -*- coding: utf-8 -*-
"""PoE2 予約起動クリッカー (Windows専用 / 標準ライブラリのみ)"""
import base64
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from datetime import datetime, timedelta
from tkinter import messagebox, ttk

APP_NAME = "PoE2 予約起動クリッカー"
STEAM_URL = "steam://rungameid/2694490"
WINDOW_TITLE_KEYWORD = "path of exile 2"

# ---- 配色 (黒 x 赤) ----
BG = "#101113"
PANEL = "#17181b"
PANEL2 = "#222327"
RED = "#a63d44"
RED_DARK = "#5e2a2f"
RED_HOVER = "#bf4d55"
FG = "#e6e3e0"
SUB = "#8d8f96"
SOFT = "#e8cdc9"
FONT = "Yu Gothic UI"

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "poe2_scheduler_config.json")

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
WEEK = "月火水木金土日"
WAIT_CHOICES = [0, 1, 2, 3, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def find_game_window():
    found = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if WINDOW_TITLE_KEYWORD in buf.value.lower():
                    found.append(hwnd)
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return found[0] if found else None


def client_rect_on_screen(hwnd):
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    pt = POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top


def click_at(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.08)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.06)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def click_relative(hwnd, rx, ry):
    left, top, w, h = client_rect_on_screen(hwnd)
    if w <= 0 or h <= 0:
        raise RuntimeError("ゲームウィンドウのサイズを取得できません(最小化中?)")
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.2)
    click_at(left + rx * w, top + ry * h)


def make_button(parent, text, command, primary=False, width=None):
    base = RED if primary else PANEL2
    hover = RED_HOVER if primary else RED_DARK
    b = tk.Button(parent, text=text, command=command, bg=base, fg=FG,
                  activebackground=hover, activeforeground="#fff",
                  disabledforeground="#55555c", relief="flat", bd=0,
                  font=(FONT, 11, "bold"), padx=14, pady=8, cursor="hand2",
                  width=width)
    b._base, b._hover = base, hover
    b.bind("<Enter>", lambda e: b.config(bg=b._hover) if str(b["state"]) == "normal" else None)
    b.bind("<Leave>", lambda e: b.config(bg=b._base))
    return b


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_NAME)
        root.configure(bg=BG)
        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.worker = None
        self.active = False

        self.setup_style()
        cfg = self.load_config()
        self.steps = cfg.get("steps", [])
        hh, mm = cfg.get("hour", "20"), cfg.get("minute", "00")

        wrap = tk.Frame(root, bg=BG, padx=18, pady=14)
        wrap.pack(fill="both", expand=True)

        tk.Label(wrap, text="PoE2  予約起動", bg=BG, fg=RED_HOVER,
                 font=(FONT, 22, "bold")).pack(anchor="w")
        tk.Frame(wrap, bg=RED_DARK, height=2).pack(fill="x", pady=(4, 12))

        # ---- 1. 起動時刻 ----
        card1 = tk.Frame(wrap, bg=PANEL, padx=14, pady=12)
        card1.pack(fill="x")
        tk.Label(card1, text="① 起動する時刻を選ぶ", bg=PANEL, fg=FG,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        row = tk.Frame(card1, bg=PANEL)
        row.pack(anchor="w", pady=8)
        self.hour_var = tk.StringVar(value=hh)
        self.min_var = tk.StringVar(value=mm)
        self.hour_cb = ttk.Combobox(row, textvariable=self.hour_var, width=3, state="readonly",
                                    values=[f"{i:02d}" for i in range(24)], font=(FONT, 20, "bold"))
        self.hour_cb.pack(side="left")
        tk.Label(row, text="時", bg=PANEL, fg=FG, font=(FONT, 14, "bold")).pack(side="left", padx=(4, 14))
        self.min_cb = ttk.Combobox(row, textvariable=self.min_var, width=3, state="readonly",
                                   values=[f"{i:02d}" for i in range(60)], font=(FONT, 20, "bold"))
        self.min_cb.pack(side="left")
        tk.Label(row, text="分", bg=PANEL, fg=FG, font=(FONT, 14, "bold")).pack(side="left", padx=(4, 18))
        self.confirm_btn = make_button(row, "確定", self.confirm, primary=True, width=8)
        self.confirm_btn.pack(side="left")
        self.cancel_btn = make_button(row, "取消", self.stop, width=6)
        self.cancel_btn.pack(side="left", padx=8)
        self.cancel_btn.config(state="disabled")

        self.target_var = tk.StringVar(value="まだ予約されていません")
        tk.Label(card1, textvariable=self.target_var, bg=PANEL, fg=SUB,
                 font=(FONT, 11)).pack(anchor="w")
        self.count_var = tk.StringVar(value="--時間 --分 --秒")
        tk.Label(card1, textvariable=self.count_var, bg=PANEL, fg=SOFT,
                 font=(FONT, 28, "bold")).pack(anchor="w", pady=(2, 0))
        self.count_sub = tk.StringVar(value="")
        tk.Label(card1, textvariable=self.count_sub, bg=PANEL, fg=FG,
                 font=(FONT, 11)).pack(anchor="w")

        # ---- 2. クリック手順 ----
        card2 = tk.Frame(wrap, bg=PANEL, padx=14, pady=12)
        card2.pack(fill="both", expand=True, pady=(12, 0))
        tk.Label(card2, text="② 起動後にクリックする場所 (上から順に実行)", bg=PANEL, fg=FG,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        self.listbox = tk.Listbox(card2, height=5, bg=PANEL2, fg=FG, bd=0, highlightthickness=0,
                                  selectbackground=RED_DARK, selectforeground="#fff",
                                  font=(FONT, 11), activestyle="none", exportselection=False)
        self.listbox.pack(fill="both", expand=True, pady=8)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)

        wr = tk.Frame(card2, bg=PANEL)
        wr.pack(anchor="w")
        tk.Label(wr, text="このクリックの前に待つ秒数:", bg=PANEL, fg=FG, font=(FONT, 11)).pack(side="left")
        self.wait_var = tk.StringVar(value="10")
        ttk.Combobox(wr, textvariable=self.wait_var, width=5, state="readonly",
                     values=[str(v) for v in WAIT_CHOICES], font=(FONT, 12)).pack(side="left", padx=6)
        tk.Label(wr, text="秒", bg=PANEL, fg=FG, font=(FONT, 11)).pack(side="left")
        make_button(wr, "選んだ行に反映", self.apply_wait).pack(side="left", padx=(12, 0))

        br = tk.Frame(card2, bg=PANEL)
        br.pack(anchor="w", pady=8)
        make_button(br, "位置を記録 (5秒後)", self.record, primary=True).pack(side="left")
        make_button(br, "削除", self.delete).pack(side="left", padx=6)
        make_button(br, "上へ", lambda: self.move(-1)).pack(side="left")
        make_button(br, "下へ", lambda: self.move(1)).pack(side="left", padx=(6, 0))
        ar = tk.Frame(card2, bg=PANEL)
        ar.pack(anchor="w", pady=(0, 6))
        tk.Label(ar, text="位置の微調整  動かす幅:", bg=PANEL, fg=FG, font=(FONT, 11)).pack(side="left")
        self.step_var = tk.StringVar(value="0.5")
        ttk.Combobox(ar, textvariable=self.step_var, width=4, state="readonly",
                     values=["0.1", "0.5", "1", "2", "5"], font=(FONT, 12)).pack(side="left", padx=6)
        tk.Label(ar, text="%", bg=PANEL, fg=FG, font=(FONT, 11)).pack(side="left", padx=(0, 10))
        for label, dx, dy in (("左", -1, 0), ("右", 1, 0), ("上", 0, -1), ("下", 0, 1)):
            make_button(ar, label, lambda dx=dx, dy=dy: self.nudge(dx, dy)).pack(side="left", padx=2)
        tk.Label(card2, text="ゲームを開いた状態で、クリックしたい場所にマウスを置いて待つと記録されます",
                 bg=PANEL, fg=SUB, font=(FONT, 9)).pack(anchor="w")
        sr = tk.Frame(card2, bg=PANEL)
        sr.pack(anchor="w", pady=(10, 0))
        make_button(sr, "共有コードをコピー", self.export_code).pack(side="left")
        make_button(sr, "共有コードを読み込む", self.import_code).pack(side="left", padx=6)
        make_button(card2, "位置を確認 (カーソルが動くだけ・クリックなし)", self.preview).pack(anchor="w", pady=(10, 0))
        make_button(card2, "クリックだけテスト実行 (ゲーム起動済み用)", self.test_run).pack(anchor="w", pady=(10, 0))

        # ---- ステータス ----
        self.status = tk.StringVar(value="待機中")
        tk.Label(wrap, textvariable=self.status, bg=BG, fg=SUB, wraplength=560, justify="left",
                 font=(FONT, 10)).pack(anchor="w", pady=(10, 0))

        self.refresh_list()
        self.root.after(200, self.pump)
        self.root.update()
        self.root.minsize(self.root.winfo_width(), self.root.winfo_height())
        self.dark_titlebar()

    def dark_titlebar(self, win=None):
        """タイトルバーを黒にする (Windows 10/11)"""
        try:
            hwnd = user32.GetParent((win or self.root).winfo_id())
            dwm = ctypes.windll.dwmapi

            def setattr_(attr, val):
                v = ctypes.c_int(val)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)

            def rgb(h):
                return int(h[1:3], 16) | (int(h[3:5], 16) << 8) | (int(h[5:7], 16) << 16)

            setattr_(20, 1)  # 黒テーマ (Win11/新しいWin10)
            setattr_(19, 1)  # 古いWin10用
            setattr_(35, rgb(BG))   # バーの色 (Win11)
            setattr_(36, rgb(FG))   # バーの文字色 (Win11)
            setattr_(34, rgb(PANEL2))  # 枠線の色 (Win11)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x27)  # 再描画
        except Exception:
            pass

    def setup_style(self):
        st = ttk.Style()
        st.theme_use("clam")
        st.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2, foreground=FG,
                     arrowcolor=FG, bordercolor="#3a3b41", lightcolor=PANEL2, darkcolor=PANEL2,
                     arrowsize=18, padding=4)
        st.map("TCombobox",
               fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", FG)],
               selectbackground=[("readonly", PANEL2)], selectforeground=[("readonly", FG)],
               background=[("active", RED_DARK), ("readonly", PANEL2)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL2)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", RED_DARK)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#fff")
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 14))

    # ---- 設定 ----
    def load_config(self):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as fp:
                return json.load(fp)
        except Exception:
            return {}

    def save_config(self):
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as fp:
                json.dump({"hour": self.hour_var.get(), "minute": self.min_var.get(),
                           "steps": self.steps}, fp, ensure_ascii=False, indent=2)
        except Exception as e:
            self.status.set(f"設定の保存に失敗: {e}")

    # ---- 手順リスト ----
    def refresh_list(self):
        self.listbox.delete(0, "end")
        for i, s in enumerate(self.steps, 1):
            self.listbox.insert("end", f"  {i}.  {s['wait']:g}秒待つ → クリック  (横 {s['rx']*100:.1f}% / 縦 {s['ry']*100:.1f}%)")
        self.save_config()

    def on_select(self, _event=None):
        sel = self.listbox.curselection()
        if sel:
            self.wait_var.set(f"{self.steps[sel[0]]['wait']:g}")

    def apply_wait(self):
        sel = self.listbox.curselection()
        if not sel:
            self.status.set("秒数を変えたい行を、リストから先に選んでください")
            return
        i = sel[0]
        self.steps[i]["wait"] = float(self.wait_var.get())
        self.refresh_list()
        self.listbox.selection_set(i)
        self.status.set(f"手順{i+1}の待ち時間を {self.steps[i]['wait']:g}秒 に変更しました")

    def delete(self):
        sel = self.listbox.curselection()
        if sel:
            del self.steps[sel[0]]
            self.refresh_list()

    def move(self, d):
        sel = self.listbox.curselection()
        if not sel:
            return
        i, j = sel[0], sel[0] + d
        if 0 <= j < len(self.steps):
            self.steps[i], self.steps[j] = self.steps[j], self.steps[i]
            self.refresh_list()
            self.listbox.selection_set(j)

    # ---- 共有 ----
    def export_code(self):
        if not self.steps:
            self.status.set("共有するクリック手順がありません。先に位置を記録してください")
            return
        data = json.dumps({"v": 1, "steps": self.steps}, separators=(",", ":"))
        code = "POE2-" + base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii")
        self.root.clipboard_clear()
        self.root.clipboard_append(code)
        self.root.update()
        self.status.set("共有コードをコピーしました。LINEやDiscordに貼り付けて送ってください")

    @staticmethod
    def parse_code(text):
        t = "".join(text.split())
        if t.startswith("POE2-"):
            t = t[5:]
        t += "=" * (-len(t) % 4)
        data = json.loads(base64.urlsafe_b64decode(t.encode("ascii")).decode("utf-8"))
        steps = []
        for st in data["steps"]:
            rx, ry, wait = float(st["rx"]), float(st["ry"]), float(st["wait"])
            if not (0 <= rx <= 1 and 0 <= ry <= 1 and 0 <= wait <= 3600):
                raise ValueError("範囲外の値")
            steps.append({"rx": rx, "ry": ry, "wait": wait})
        if not steps:
            raise ValueError("空")
        return steps

    def import_code(self):
        win = tk.Toplevel(self.root)
        win.title("共有コードを読み込む")
        win.configure(bg=BG, padx=16, pady=14)
        win.transient(self.root)
        tk.Label(win, text="もらった共有コードを貼り付けてください", bg=BG, fg=FG,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        box = tk.Text(win, width=56, height=6, bg=PANEL2, fg=FG, insertbackground=FG,
                      relief="flat", font=("Consolas", 10), wrap="char")
        box.pack(pady=8)
        box.focus_set()

        def do():
            try:
                steps = self.parse_code(box.get("1.0", "end"))
            except Exception:
                messagebox.showerror(APP_NAME, "共有コードが正しくありません。コピーし直してください。", parent=win)
                return
            if self.steps and not messagebox.askyesno(
                    APP_NAME, "今のクリック手順は消えて、置き換わります。よろしいですか?", parent=win):
                return
            self.steps = steps
            self.refresh_list()
            self.status.set(f"{len(steps)}件のクリック手順を読み込みました")
            win.destroy()

        row = tk.Frame(win, bg=BG)
        row.pack(anchor="e")
        make_button(row, "読み込む", do, primary=True).pack(side="left")
        make_button(row, "閉じる", win.destroy).pack(side="left", padx=6)
        win.update()
        self.dark_titlebar(win)

    def move_cursor_to(self, st):
        hwnd = find_game_window()
        if hwnd:
            left, top, w, h = client_rect_on_screen(hwnd)
        else:
            left, top = 0, 0
            w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        user32.SetCursorPos(int(left + st["rx"] * w), int(top + st["ry"] * h))

    def nudge(self, dx, dy):
        sel = self.listbox.curselection()
        if not sel:
            self.status.set("位置を調整したい行を、リストから先に選んでください")
            return
        i = sel[0]
        st = self.steps[i]
        d = float(self.step_var.get()) / 100
        st["rx"] = min(1.0, max(0.0, st["rx"] + dx * d))
        st["ry"] = min(1.0, max(0.0, st["ry"] + dy * d))
        self.refresh_list()
        self.listbox.selection_set(i)
        self.move_cursor_to(st)
        self.status.set(f"手順{i+1}: 横 {st['rx']*100:.1f}% / 縦 {st['ry']*100:.1f}% に調整しました")

    def rerecord(self):
        sel = self.listbox.curselection()
        if not sel:
            self.status.set("場所を撮り直したい行を、リストから先に選んでください")
            return
        self.record(replace=sel[0])

    def record(self, replace=None):
        wait = float(self.wait_var.get())
        hwnd = find_game_window()
        if not hwnd:
            messagebox.showwarning(APP_NAME, "Path of Exile 2 のウィンドウが見つかりません。先にゲームを起動してください。")
            return

        def countdown(n):
            if n > 0:
                self.status.set(f"{n}秒後に現在のカーソル位置を記録します。クリックしたい場所にマウスを置いてください")
                self.root.after(1000, countdown, n - 1)
                return
            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            left, top, w, h = client_rect_on_screen(hwnd)
            rx, ry = (pt.x - left) / w, (pt.y - top) / h
            if not (0 <= rx <= 1 and 0 <= ry <= 1):
                self.status.set("カーソルがゲーム画面の外でした。もう一度記録してください")
                return
            if replace is None:
                self.steps.append({"rx": rx, "ry": ry, "wait": wait})
                self.refresh_list()
                self.status.set(f"記録しました (横 {rx*100:.1f}% / 縦 {ry*100:.1f}%)")
            else:
                self.steps[replace]["rx"], self.steps[replace]["ry"] = rx, ry
                self.refresh_list()
                self.listbox.selection_set(replace)
                self.status.set(f"手順{replace+1}の位置を変更しました (横 {rx*100:.1f}% / 縦 {ry*100:.1f}%)")

        countdown(5)

    # ---- 予約 ----
    def confirm(self):
        now = datetime.now()
        target = now.replace(hour=int(self.hour_var.get()), minute=int(self.min_var.get()),
                             second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        self.save_config()
        self.cancel.clear()
        self.active = True
        self.confirm_btn.config(state="disabled")
        self.cancel_btn.config(state="normal")
        self.hour_cb.config(state="disabled")
        self.min_cb.config(state="disabled")
        self.target_var.set(f"起動予定:  {target:%m/%d}({WEEK[target.weekday()]})  {target:%H:%M}")
        self.count_sub.set("後に起動します")
        self.worker = threading.Thread(target=self.run, args=(target, True), daemon=True)
        self.worker.start()

    def preview(self):
        if not self.steps or self.active:
            return
        sel = self.listbox.curselection()
        idxs = [sel[0]] if sel else list(range(len(self.steps)))
        self.cancel.clear()
        self.active = True
        self.confirm_btn.config(state="disabled")
        self.cancel_btn.config(state="normal")
        threading.Thread(target=self.run_preview, args=(idxs,), daemon=True).start()

    def run_preview(self, idxs):
        try:
            for i in idxs:
                hwnd = find_game_window()
                if hwnd:
                    left, top, w, h = client_rect_on_screen(hwnd)
                    where = "ゲーム画面"
                else:
                    left, top = 0, 0
                    w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
                    where = "メインモニター全体(ゲーム未起動)"
                st = self.steps[i]
                user32.SetCursorPos(int(left + st["rx"] * w), int(top + st["ry"] * h))
                self.say(f"手順{i+1}: {where}の 横{st['rx']*100:.1f}% / 縦{st['ry']*100:.1f}% に移動中 (クリックはしません)")
                if not self.sleep_cancelable(2.5):
                    self.say("中止しました"); return
            self.say("確認が終わりました (クリックはしていません)")
        except Exception as e:
            self.say(f"エラー: {e}")
        finally:
            self.q.put(("done", None))

    def test_run(self):
        if not self.steps or self.active:
            return
        if not find_game_window():
            self.status.set("ゲームが起動していません。ゲームなしで確認するときは「位置を確認」を使ってください")
            return
        self.cancel.clear()
        self.active = True
        self.confirm_btn.config(state="disabled")
        self.cancel_btn.config(state="normal")
        self.worker = threading.Thread(target=self.run, args=(None, False), daemon=True)
        self.worker.start()

    def stop(self):
        self.cancel.set()

    def say(self, msg):
        self.q.put(("status", msg))

    def sleep_cancelable(self, sec):
        end = time.time() + sec
        while time.time() < end:
            if self.cancel.is_set():
                return False
            time.sleep(0.1)
        return True

    def run(self, target, launch):
        try:
            if launch:
                while True:
                    remain = (target - datetime.now()).total_seconds()
                    if remain <= 0:
                        break
                    if self.cancel.is_set():
                        self.say("キャンセルしました"); return
                    h, rem = divmod(int(remain), 3600)
                    m, s = divmod(rem, 60)
                    self.q.put(("count", f"{h}時間 {m:02d}分 {s:02d}秒"))
                    time.sleep(0.2)
                self.q.put(("count", "起動中…"))
                if find_game_window():
                    self.say("すでにゲームが起動中のため、起動処理はスキップします")
                else:
                    self.say("Steam 経由でPoE2を起動中…")
                    os.startfile(STEAM_URL)

            if not self.steps:
                self.say("起動しました (クリック手順は未登録)"); return

            self.say("ゲームウィンドウを待っています…(最大5分)")
            hwnd = None
            for _ in range(3000):
                if self.cancel.is_set():
                    self.say("キャンセルしました"); return
                hwnd = find_game_window()
                if hwnd:
                    break
                time.sleep(0.1)
            if not hwnd:
                self.say("ゲームウィンドウが見つからずタイムアウトしました"); return

            for i, s in enumerate(self.steps, 1):
                self.say(f"手順{i}: {s['wait']:g}秒待機中…")
                if not self.sleep_cancelable(s["wait"]):
                    self.say("キャンセルしました"); return
                hwnd = find_game_window() or hwnd
                self.say(f"手順{i}: クリック")
                click_relative(hwnd, s["rx"], s["ry"])
            self.say("完了しました")
        except Exception as e:
            self.say(f"エラー: {e}")
        finally:
            self.q.put(("done", None))

    def pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "status":
                    self.status.set(val)
                elif kind == "count":
                    self.count_var.set(val)
                elif kind == "done":
                    self.active = False
                    self.confirm_btn.config(state="normal")
                    self.cancel_btn.config(state="disabled")
                    self.hour_cb.config(state="readonly")
                    self.min_cb.config(state="readonly")
                    self.count_var.set("--時間 --分 --秒")
                    self.count_sub.set("")
                    self.target_var.set("まだ予約されていません")
        except queue.Empty:
            pass
        self.root.after(200, self.pump)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
