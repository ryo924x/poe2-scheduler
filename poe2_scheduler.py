# -*- coding: utf-8 -*-
"""PoE2 予約起動 & 自動クリック ツール (Windows専用 / 標準ライブラリのみ)

- 指定時刻に Steam 経由で Path of Exile 2 を起動
- ウィンドウが出たら、登録した位置(ゲーム画面に対する相対位置)を順番にクリック
"""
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

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "poe2_scheduler_config.json")

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # ずれ防止: DPI対応
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def find_game_window():
    """タイトルに 'Path of Exile 2' を含む可視ウィンドウの hwnd を返す"""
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
    """クライアント領域の (left, top, width, height) をスクリーン座標で返す"""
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


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_NAME)
        root.geometry("560x600")
        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.worker = None
        self.steps = []  # {"rx":float,"ry":float,"wait":float}

        cfg = self.load_config()
        self.steps = cfg.get("steps", [])

        f = ttk.Frame(root, padding=10)
        f.pack(fill="both", expand=True)

        ttk.Label(f, text="① 起動時刻 (24時間表記 HH:MM:SS)").pack(anchor="w")
        row = ttk.Frame(f); row.pack(anchor="w", pady=4)
        self.time_var = tk.StringVar(value=cfg.get("time", "20:00:00"))
        ttk.Entry(row, textvariable=self.time_var, width=10).pack(side="left")
        self.target_label = ttk.Label(row, text="")
        self.target_label.pack(side="left", padx=10)

        ttk.Label(f, text="② 起動後のクリック手順 (上から順に実行)").pack(anchor="w", pady=(10, 0))
        self.listbox = tk.Listbox(f, height=9)
        self.listbox.pack(fill="x", pady=4)

        rec = ttk.Frame(f); rec.pack(anchor="w", pady=2)
        ttk.Label(rec, text="このクリックの前に待つ秒数:").pack(side="left")
        self.wait_var = tk.StringVar(value="10")
        ttk.Spinbox(rec, from_=0, to=600, width=6, textvariable=self.wait_var).pack(side="left", padx=4)

        btns = ttk.Frame(f); btns.pack(anchor="w", pady=4)
        ttk.Button(btns, text="位置を記録 (5秒後にカーソル位置)", command=self.record).pack(side="left")
        ttk.Button(btns, text="選択を削除", command=self.delete).pack(side="left", padx=4)
        ttk.Button(btns, text="↑", width=3, command=lambda: self.move(-1)).pack(side="left")
        ttk.Button(btns, text="↓", width=3, command=lambda: self.move(1)).pack(side="left")
        ttk.Label(f, text="※ ゲームを開いた状態で、クリックしたい場所にマウスを置いて待つと記録されます",
                  foreground="#666").pack(anchor="w")

        self.test_btn = ttk.Button(f, text="クリック手順だけテスト実行 (ゲーム起動済み用)", command=self.test_run)
        self.test_btn.pack(anchor="w", pady=6)

        ttk.Separator(f).pack(fill="x", pady=8)
        ctl = ttk.Frame(f); ctl.pack(anchor="w")
        self.start_btn = ttk.Button(ctl, text="予約開始", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(ctl, text="キャンセル", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)

        self.status = tk.StringVar(value="待機中")
        ttk.Label(f, textvariable=self.status, wraplength=520, foreground="#0a5").pack(anchor="w", pady=8)

        self.refresh_list()
        self.root.after(200, self.pump)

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
                json.dump({"time": self.time_var.get(), "steps": self.steps}, fp,
                          ensure_ascii=False, indent=2)
        except Exception as e:
            self.status.set(f"設定の保存に失敗: {e}")

    # ---- 手順リスト ----
    def refresh_list(self):
        self.listbox.delete(0, "end")
        for i, s in enumerate(self.steps, 1):
            self.listbox.insert("end", f"{i}. {s['wait']:g}秒待つ → クリック (横 {s['rx']*100:.1f}%, 縦 {s['ry']*100:.1f}%)")
        self.save_config()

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

    def record(self):
        try:
            wait = float(self.wait_var.get())
        except ValueError:
            messagebox.showerror(APP_NAME, "待つ秒数は数字で入力してください")
            return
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
            self.steps.append({"rx": rx, "ry": ry, "wait": wait})
            self.refresh_list()
            self.status.set(f"記録しました (横 {rx*100:.1f}%, 縦 {ry*100:.1f}%)")

        countdown(5)

    # ---- 実行 ----
    def parse_target(self):
        t = datetime.strptime(self.time_var.get().strip(), "%H:%M:%S").time()
        now = datetime.now()
        target = datetime.combine(now.date(), t)
        if target <= now:
            target += timedelta(days=1)
        return target

    def start(self):
        if not self.steps:
            messagebox.showwarning(APP_NAME, "クリック手順が空です。先に位置を記録してください")
            return
        try:
            target = self.parse_target()
        except ValueError:
            messagebox.showerror(APP_NAME, "時刻は HH:MM:SS 形式で入力してください (例 20:00:00)")
            return
        self.save_config()
        self.cancel.clear()
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.target_label.config(text=f"→ {target:%m/%d %H:%M:%S} に起動")
        self.worker = threading.Thread(target=self.run, args=(target, True), daemon=True)
        self.worker.start()

    def test_run(self):
        if not self.steps:
            return
        self.cancel.clear()
        self.stop_btn.config(state="normal")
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
                    self.say(f"起動まであと {h:02d}:{m:02d}:{s:02d}")
                    time.sleep(0.2)
                if find_game_window():
                    self.say("すでにゲームが起動中のため、起動処理はスキップします")
                else:
                    self.say("Steam 経由でPoE2を起動中…")
                    os.startfile(STEAM_URL)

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
                elif kind == "done":
                    self.start_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
        except queue.Empty:
            pass
        self.root.after(200, self.pump)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
