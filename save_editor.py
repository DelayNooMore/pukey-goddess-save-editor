"""酒鬼女神的酒诡 · 存档修改器 — Tkinter front end for gvas.py.

Double-click 启动存档修改器.bat, or run:  python save_editor.py [path/to/GameData.sav]
Self-test on a temporary copy of the real save:  python save_editor.py --selftest
(exit code 0 = passed; a windowless build also shows the result in a dialog)

Copyright (c) 2026 DelayNooMore
SPDX-License-Identifier: CC-BY-NC-4.0
"""

import ctypes
import os
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog
from tkinter import ttk

import gvas

__version__ = "1.0.0"
SELFTEST_LOG = os.path.join(tempfile.gettempdir(), "PUKEY_SaveEditor_selftest.log")

GAME_EXE = "PUKEY_GODDESS_SHOT_TRICK-Win64-Shipping.exe"
DEFAULT_DIR = os.path.join(os.environ.get("USERPROFILE", ""), "AppData", "LocalLow",
                           "AllianceArts", "PUKEY_GODDESS_SHOT_TRICK")
DEFAULT_FILE = "GameData.sav"
FONT = ("Microsoft YaHei UI", 10)

# Field notes. Entries marked "实测" were verified in-game by the author; every other
# meaning is inferred from the field names used in the game binary.
NOTES = {
    "SaveDataVersion": "存档格式版本号，不要修改",
    "CultureName": "游戏语言",
    "ClearRoundIndex": "已通关的轮次",
    "LevelWinCount": "累计胜场",
    "EachRoundWinCounts": "每一轮各自的胜场",
    "UnlockedDrinkIDs": "已解锁的饮料 ID",
    "CurrentSkillItemIDs": "当前携带的技能道具 ID",
    "SkillItemRanks": "技能道具等级（ID → 等级）",
    "SeenSkillRanks": "已经见过的技能等级（ID → 等级）",
    "AchievedEndingIDs": "已达成的结局 ID",
    "bHasSeenFamRuleSuggest": "是否看过规则提示",
    "bHasSeenFirstPlayHelp": "是否看过首次游玩说明",
    "bHasSeenLevelHelp": "是否看过关卡说明",
    "AcquiredTipIDs": "已获得的笔记 ID",
    "ReadTipIDs": "已读过的笔记 ID",
    "bHasWonAgainstFam": "是否赢过 Fam",
    "AlcoholMax": "酒量上限（实测：进入游戏时会按等级重算，直接修改无效；想提高请提高等级）",
    "Coins": "金币（实测：修改后直接生效）",
    "LP": "LP 点数",
    "InitialActiveTrickCount": "开局时的主动诡计数量",
    "PlayerLevel": "玩家等级（由总经验推算；直接修改的效果未验证）",
    "TotalXP": "累计经验（实测：修改后需打完一局对决才生效）",
    "LastSavedTime": "最后保存时间（只读）",
    "AcquiredSoulCounts": "已获得的灵魂及数量",
    "SearchState": "搜索玩法的进度状态",
    "bInProgress": "搜索是否正在进行",
    "PlayerAlcohol": "当前酒量",
    "RemainingSearchCount": "剩余搜索次数",
    "MaxSearchCount": "最大搜索次数",
    "SoulAssignments": "各搜索点位安排的灵魂",
    "SpotName": "点位名称",
    "SoulID": "灵魂 ID",
    "RabbitSpotName": "兔子所在的点位",
    "RabbitAssignments": "兔子点位对应的笔记",
    "MemoID": "笔记 ID",
    "bFound": "是否已找到",
}

EDITABLE = ("int", "float", "bool", "string")
INPUT_HINT = {
    "int": "整数（例如 99999）", "float": "数字（例如 1.5）",
    "bool": "True 或 False", "string": "文本（例如 Memo000）",
}
READ_ONLY = {"array": "要改动其中的元素，请先选中具体的一项", "map": "要改动其中的项目，请先选中具体的一项",
             "struct": "请展开后修改里面的字段", "native": "这个字段由引擎直接存储，不支持修改",
             "unsupported": "这个字段的类型暂不支持修改"}


def enable_high_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def ui_scale():
    """Factor from 96-DPI design units to this screen's pixels (1.0, 1.25, 1.5, 2.0 ...)."""
    try:
        dc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(dc, 88)  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, dc)
        return max(dpi, 96) / 96
    except (AttributeError, OSError):
        return 1.0


def game_running():
    """True while the game itself is running (the bootstrap launcher does not count)."""
    try:
        # CREATE_NO_WINDOW: a windowless build must not flash a console for tasklist.
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"],
                             capture_output=True, timeout=15,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, AttributeError, subprocess.SubprocessError):
        return False
    return GAME_EXE.encode("ascii") in out


def type_label(node):
    kind = gvas.kind_of(node)
    if kind == "array":
        return f"数组 of {gvas.struct_name(node.chains[0])}"
    if kind == "map":
        return f"映射 {gvas.struct_name(node.chains[0])} → {gvas.struct_name(node.chains[1])}"
    if kind == "native":
        return f"{node.struct}（只读）"
    return node.type


def accepts_new_items(node):
    """Arrays/maps whose elements are plain values; struct containers are left alone."""
    kind = gvas.kind_of(node)
    if kind == "array":
        return gvas.element_kind(node.chains[0]) not in ("struct", "unsupported")
    if kind == "map":
        return all(gvas.element_kind(c) not in ("struct", "unsupported") for c in node.chains)
    return False


def is_removable(node):
    return node.container is not None and node.type != "StructProperty"


class EditorApp(tk.Tk):
    def __init__(self, path=None):
        super().__init__()
        self.scale = ui_scale()
        self.title(f"酒鬼女神的酒诡 · 存档修改器 v{__version__}")
        self.geometry(f"{int(1040 * self.scale)}x{int(800 * self.scale)}")
        self.minsize(int(780 * self.scale), int(480 * self.scale))
        self.doc = None
        self.path = None
        self.selected = None
        self._item_of = {}
        self._node_of = {}
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if path:
            self.open_path(path)

    # ----- construction ---------------------------------------------------

    def _build(self):
        font = (FONT[0], max(FONT[1], round(FONT[1] * self.scale)))
        style = ttk.Style(self)
        style.configure(".", font=font)
        style.configure("Treeview", rowheight=round(26 * self.scale))
        style.configure("Treeview.Heading", font=(font[0], font[1], "bold"))

        top = ttk.Frame(self, padding=(10, 10, 10, 6))
        top.pack(fill="x")
        ttk.Label(top, text="存档文件：").pack(side="left")
        self.path_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.path_var, state="readonly").pack(
            side="left", fill="x", expand=True, padx=6)
        ttk.Button(top, text="打开…", command=self.browse).pack(side="left", padx=2)
        ttk.Button(top, text="定位默认存档", command=self.open_default).pack(side="left", padx=2)

        body = ttk.Frame(self, padding=(10, 4))
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(body, columns=("value", "type", "note"), show="tree headings")
        # Only the notes column stretches, so the other three never get pushed out of view.
        for column, text, width, stretch in (
            ("#0", "字段", 250, False), ("value", "值", 210, False),
            ("type", "类型", 240, False), ("note", "说明（未标注“实测”的为按字段名推断）", 300, True),
        ):
            self.tree.heading(column, text=text)
            self.tree.column(column, width=round(width * self.scale), minwidth=150 if stretch else 60,
                             stretch=stretch, anchor="w")
        self.tree.tag_configure("modified", foreground="#c2410c")
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda event: self.entry.focus_set())

        editor = ttk.LabelFrame(body, text="修改所选字段", padding=(10, 8))
        editor.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.info = ttk.Label(editor, text="请在上方选择一个字段。")
        self.info.grid(row=0, column=0, columnspan=2, sticky="w")
        row = ttk.Frame(editor)
        row.grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(row, text="新值：").pack(side="left")
        self.new_value = tk.StringVar()
        self.entry = ttk.Entry(row, textvariable=self.new_value, width=40, state="disabled")
        self.entry.pack(side="left", padx=6)
        self.entry.bind("<Return>", lambda event: self.apply())
        self.apply_button = ttk.Button(row, text="应用修改", command=self.apply, state="disabled")
        self.apply_button.pack(side="left")
        actions = ttk.Frame(editor)
        actions.grid(row=1, column=1, sticky="e", padx=(20, 0))
        self.add_button = ttk.Button(actions, text="添加…", command=self.add, state="disabled")
        self.add_button.pack(side="left")
        self.remove_button = ttk.Button(actions, text="删除所选", command=self.remove, state="disabled")
        self.remove_button.pack(side="left", padx=6)

        bottom = ttk.Frame(self, padding=(10, 8, 10, 10))
        bottom.pack(fill="x")
        ttk.Button(bottom, text="放弃修改", command=self.reload).pack(side="left")
        self.status = ttk.Label(bottom, text="")
        self.status.pack(side="left", padx=14)
        ttk.Button(bottom, text="另存为…", command=lambda: self.save(save_as=True)).pack(side="right")
        ttk.Button(bottom, text="保存到存档", command=self.save).pack(side="right", padx=6)

    # ----- tree -----------------------------------------------------------

    def _shown(self, node):
        kind = gvas.kind_of(node)
        if kind == "struct":
            return "（结构体）"
        if kind == "array":
            return f"{len(node.children)} 个元素"
        if kind == "map":
            return f"{len(node.children)} 项"
        if kind == "unsupported":
            return "（不支持）"
        return str(gvas.display_value(node))

    def _fill_tree(self):
        self.tree.delete(*self.tree.get_children())
        self._item_of, self._node_of = {}, {}
        if self.doc is not None:
            for node in self.doc.roots:
                self._insert(node, "")

    def _insert(self, node, parent, label=None):
        kind = gvas.kind_of(node)
        values = (("* " if node.modified else "") + self._shown(node), type_label(node), NOTES.get(node.name, ""))
        item = self.tree.insert(parent, "end", text=label or node.name, values=values, open=True,
                                tags=("modified",) if node.modified else ())
        self._item_of[id(node)] = item
        self._node_of[item] = node
        if kind == "array":
            for position, child in enumerate(node.children):
                self._insert(child, item, f"[{position}]")
        elif kind == "struct":
            for child in node.children:
                self._insert(child, item)
        elif kind == "map":
            for position, (key, value) in enumerate(node.children):
                self._insert(value, item, f"[{position}]  {gvas.display_value(key)}")
        return item

    def _select(self, node):
        item = self._item_of.get(id(node))
        if item:
            self.tree.selection_set(item)
            self.tree.focus(item)
            self.tree.see(item)
            self.selected = node
            self._sync_editor()

    def _refresh(self, keep=None):
        current = keep or self.selected
        self._fill_tree()
        self._update_status()
        if current is not None:
            self._select(current)

    def on_select(self, event=None):
        picked = self.tree.selection()
        self.selected = self._node_of.get(picked[0]) if picked else None
        self._sync_editor()

    def _sync_editor(self):
        node = self.selected
        kind = gvas.kind_of(node) if node is not None else None
        editable = kind in EDITABLE
        self.entry.config(state="normal" if editable else "disabled")
        self.apply_button.config(state="normal" if editable else "disabled")
        self.add_button.config(state="normal" if node is not None and accepts_new_items(node) else "disabled")
        self.remove_button.config(state="normal" if node is not None and is_removable(node) else "disabled")
        if node is None:
            self.info.config(text="请在上方选择一个字段。")
            self.new_value.set("")
            return
        hint = f"可修改：{INPUT_HINT[kind]}" if editable else READ_ONLY.get(kind, "")
        self.info.config(text=f"{gvas.path_of(node)}　·　{hint}")
        self.new_value.set(str(node.value) if editable else "")

    # ----- editing --------------------------------------------------------

    def _attempt(self, action, done):
        """Run an edit; show the reason instead of changing anything if it is refused."""
        try:
            action()
        except gvas.SaveError as e:
            messagebox.showerror("无法完成", str(e), parent=self)
            return
        done()

    def apply(self):
        node = self.selected
        if node is None:
            return
        self._attempt(lambda: gvas.set_value(node, self.new_value.get()), lambda: self._refresh(node))

    def add(self, text=None, key_text=None, value_text=None):
        node = self.selected
        if node is None or not accepts_new_items(node):
            return
        where = gvas.path_of(node)
        if gvas.kind_of(node) == "array":
            if text is None:
                text = simpledialog.askstring(
                    "添加元素", f"向 {where} 添加一个元素\n\n请输入{INPUT_HINT[gvas.element_kind(node.chains[0])]}：",
                    parent=self)
            if text is None:
                return
            self._attempt(lambda: gvas.add_element(node, text), lambda: self._refresh(node))
        else:
            key_hint = INPUT_HINT[gvas.element_kind(node.chains[0])]
            value_hint = INPUT_HINT[gvas.element_kind(node.chains[1])]
            if key_text is None:
                key_text = simpledialog.askstring("添加一项", f"向 {where} 添加一项\n\n请输入键（{key_hint}）：", parent=self)
            if key_text is None:
                return
            if value_text is None:
                value_text = simpledialog.askstring("添加一项", f"键：{key_text}\n\n请输入值（{value_hint}）：", parent=self)
            if value_text is None:
                return
            self._attempt(lambda: gvas.add_pair(node, key_text, value_text), lambda: self._refresh(node))

    def remove(self):
        node = self.selected
        if node is None or not is_removable(node):
            return
        if not messagebox.askyesno("确认删除", f"确定删除这一项吗？\n\n{gvas.path_of(node)}", parent=self):
            return
        owner = node.container
        self._attempt(lambda: gvas.remove(node), lambda: self._refresh(owner))

    # ----- files ----------------------------------------------------------

    def browse(self):
        path = filedialog.askopenfilename(
            title="打开存档", initialdir=os.path.dirname(self.path or "") or DEFAULT_DIR,
            filetypes=[("存档文件", "*.sav"), ("所有文件", "*.*")], parent=self)
        if path:
            self.open_path(path)

    def open_default(self):
        path = os.path.join(DEFAULT_DIR, DEFAULT_FILE)
        if not os.path.isfile(path):
            messagebox.showerror("找不到存档", f"默认位置没有找到 {DEFAULT_FILE}：\n{path}", parent=self)
            return
        self.open_path(path)

    def open_path(self, path):
        if self.doc is not None and self._changed() and not messagebox.askyesno(
                "有未保存的修改", "放弃当前修改并打开另一个存档？", parent=self):
            return
        try:
            self.doc = gvas.SaveFile.load(path)
        except (gvas.SaveError, OSError) as e:
            self.doc = None
            self.path = None
            self.path_var.set("")
            self.selected = None
            self._refresh()
            messagebox.showerror("无法打开", f"{path}\n\n{e}", parent=self)
            return
        self.path = path
        self.path_var.set(path)
        self.selected = None
        self._refresh()

    def reload(self):
        if self.doc is not None and messagebox.askyesno(
                "放弃修改", "放弃所有未保存的修改，重新读取存档？", parent=self):
            self.doc = None
            self.open_path(self.path)

    def _changed(self):
        return self.doc is not None and any(node.modified for node in gvas.walk(self.doc.roots))

    def save(self, save_as=False, target=None):
        if self.doc is None:
            return
        backup_dir = None
        if save_as:
            if target is None:
                target = filedialog.asksaveasfilename(
                    title="另存为", defaultextension=".sav", initialfile=os.path.basename(self.path or DEFAULT_FILE),
                    initialdir=os.path.dirname(self.path or "") or DEFAULT_DIR,
                    filetypes=[("存档文件", "*.sav")], parent=self)
            if not target:
                return
        else:
            target = self.path
            if game_running():
                messagebox.showwarning(
                    "游戏正在运行", "请先退出游戏再保存。\n\n游戏运行期间会自动存档，现在写入的修改会被它覆盖。",
                    parent=self)
                return
            if not messagebox.askyesno(
                    "确认保存", f"即将把修改写入存档：\n{target}\n\n"
                    "原文件会先自动备份到同一位置的 backup 文件夹。\n继续吗？", parent=self):
                return
            backup_dir = os.path.join(os.path.dirname(target), "backup")
        try:
            backup = self.doc.save(target, backup_dir)
        except (gvas.SaveError, OSError) as e:
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        self.path = target
        self.path_var.set(target)
        self._refresh()
        if not save_as:
            messagebox.showinfo("保存成功", f"修改已写入：\n{target}\n\n原文件已备份到：\n{backup}", parent=self)

    def _update_status(self):
        if self.doc is None:
            self.status.config(text="")
            return
        count = sum(node.modified for node in gvas.walk(self.doc.roots))
        self.status.config(text=f"{os.path.basename(self.path)}　·　已修改 {count} 处" + ("（未保存）" if count else ""))

    def on_close(self):
        if self._changed() and not messagebox.askyesno("有未保存的修改", "还有未保存的修改，确定要关闭吗？", parent=self):
            return
        self.destroy()


# ----- self-test ----------------------------------------------------------


class QuietBox:
    """Stands in for messagebox during the self-test, so nothing can block."""

    def __init__(self):
        self.problems = []

    def showerror(self, title, message, **kw):
        self.problems.append(f"{title}: {message}")

    def showwarning(self, title, message, **kw):
        self.problems.append(f"{title}: {message}")

    def showinfo(self, title, message, **kw):
        pass

    def askyesno(self, title, message, **kw):
        return True


class NoDialog:
    """Stands in for the file and input dialogs during the self-test."""

    def __getattr__(self, name):
        def refuse(*args, **kw):
            raise AssertionError(f"the {name} dialog must never open during the self-test")
        return refuse


def refused(action):
    """True when `action` raises SaveError."""
    try:
        action()
    except gvas.SaveError:
        return True
    return False


def check_library(path, backup_dir, original):
    """Edit a copy of the save through the library and read the result back."""
    doc = gvas.SaveFile.load(path)
    assert doc.to_bytes() == original, "untouched save must re-encode identically"
    souls = doc.find("SearchState/SoulAssignments").children
    assert souls and gvas.path_of(souls[0].children[1]) == "SearchState › SoulAssignments [0] › SoulID"
    untouched = doc.find("LevelWinCount").value

    # Changing one integer must touch only that field's value bytes and nothing else.
    coins_before = doc.find("Coins").value
    gvas.set_value(doc.find("Coins"), str(coins_before + 12345))
    changed = gvas.SaveFile(doc.to_bytes())
    moved = changed.find("Coins")
    diff = [i for i, (a, b) in enumerate(zip(original, changed.raw)) if a != b]
    assert len(changed.raw) == len(original) and moved.value == coins_before + 12345
    assert set(diff) <= set(range(moved.value_start, moved.value_start + 4)), diff

    doc = gvas.SaveFile.load(path)
    coins, level = doc.find("Coins"), doc.find("PlayerLevel")
    coins_after, level_after = coins.value + 1000, level.value + 1
    gvas.set_value(coins, str(coins_after))
    gvas.set_value(level, str(level_after))
    gvas.set_value(doc.find("bHasWonAgainstFam"), "False")
    gvas.set_value(doc.find("SearchState/PlayerAlcohol"), "99")
    rabbits = doc.find("SearchState/RabbitAssignments").children
    if rabbits:
        gvas.set_value(rabbits[0].children[2], "True")

    # Every edit below is relative to whatever this save currently holds.
    ranks = doc.find("SkillItemRanks")
    ranks_before = len(ranks.children)
    rank_key = ranks.children[0][0].value
    new_key = max(key.value for key, _ in ranks.children) + 1
    gvas.set_value(next(value for key, value in ranks.children if key.value == rank_key), "3")
    gvas.add_pair(ranks, str(new_key), "2")
    drinks = doc.find("UnlockedDrinkIDs")
    drinks_before = [c.value for c in drinks.children]
    gvas.add_element(drinks, "30")
    tips = doc.find("AcquiredTipIDs")
    if len(tips.children) < 2:
        gvas.add_element(tips, "Memo999")
    tips_before = [c.value for c in tips.children]
    removed_tip = tips.children[1].value
    gvas.remove(tips.children[1])

    # Refused input must leave everything as it was.
    assert refused(lambda: gvas.set_value(doc.find("Coins"), "abc"))
    assert refused(lambda: gvas.set_value(doc.find("Coins"), "99999999999"))
    assert refused(lambda: gvas.set_value(doc.find("Coins"), ""))
    assert refused(lambda: gvas.set_value(doc.find("bHasWonAgainstFam"), "maybe"))
    assert refused(lambda: gvas.set_value(doc.find("SearchState/SoulAssignments").children[0], "x")), \
        "editing a struct element itself must be refused"
    gvas.set_value(doc.find("SearchState/SoulAssignments").children[0].children[1], "SOULS_TEST01")
    assert doc.find("SearchState/SoulAssignments").children[0].children[1].value == "SOULS_TEST01", \
        "a field inside a struct element stays editable"
    assert refused(lambda: gvas.set_value(doc.find("LastSavedTime"), "x")), "the timestamp must stay read-only"
    assert refused(lambda: gvas.add_pair(ranks, str(new_key), "5")), "a duplicate key must be refused"
    assert refused(lambda: gvas.add_element(doc.find("SearchState/SoulAssignments"), "x"))
    assert refused(lambda: gvas.remove(doc.find("SearchState/SoulAssignments").children[0]))
    assert coins.value == coins_after and doc.find("bHasWonAgainstFam").value is False
    assert len(ranks.children) == ranks_before + 1 and len(drinks.children) == len(drinks_before) + 1

    backup = doc.save(path, backup_dir)
    with open(backup, "rb") as f:
        assert f.read() == original, "backup must hold the original bytes"
    with open(path, "rb") as f:
        on_disk = f.read()
    loaded = gvas.SaveFile(on_disk)
    assert loaded.to_bytes() == on_disk, "saved file must be stable"
    assert loaded.find("Coins").value == coins_after and loaded.find("PlayerLevel").value == level_after
    assert loaded.find("bHasWonAgainstFam").value is False
    assert loaded.find("SearchState/PlayerAlcohol").value == 99
    assert loaded.find("LevelWinCount").value == untouched, "untouched fields must survive"
    if rabbits:
        assert loaded.find("SearchState/RabbitAssignments").children[0].children[2].value is True
    pairs = {key.value: value.value for key, value in loaded.find("SkillItemRanks").children}
    assert pairs[rank_key] == 3 and pairs[new_key] == 2 and len(pairs) == ranks_before + 1
    assert [c.value for c in loaded.find("UnlockedDrinkIDs").children] == drinks_before + [30]
    tips_after = [c.value for c in loaded.find("AcquiredTipIDs").children]
    assert len(tips_after) == len(tips_before) - 1 and removed_tip not in tips_after
    assert loaded.find("SearchState/SoulAssignments").children[0].children[1].value == "SOULS_TEST01"
    return loaded


def check_window(path, out):
    """Drive the real window (hidden) through load, edit, add, remove and save-as."""
    app = EditorApp()
    app.withdraw()
    try:
        app.open_path(path)
        coins = app.doc.find("Coins")
        assert len(app.tree.get_children()) == len(app.doc.roots)
        assert "金币" in app.tree.item(app._item_of[id(coins)], "values")[2]
        before = coins.value
        shown, wanted = str(before), str(before + 1)
        app._select(coins)
        assert app.new_value.get() == shown and str(app.entry["state"]) == "normal"
        assert str(app.add_button["state"]) == "disabled"
        app.new_value.set(wanted)
        app.apply()
        item = app._item_of[id(coins)]
        assert app.doc.find("Coins").value == before + 1
        assert "modified" in app.tree.item(item, "tags") and app.tree.item(item, "values")[0] == "* " + wanted
        assert "未保存" in app.status.cget("text")

        drinks = app.doc.find("UnlockedDrinkIDs")
        expected = [c.value for c in drinks.children][1:] + [77]
        app._select(drinks)
        assert str(app.add_button["state"]) == "normal"
        app.add("77")
        assert [c.value for c in app.doc.find("UnlockedDrinkIDs").children][-1] == 77
        app._select(app.doc.find("UnlockedDrinkIDs").children[0])
        assert str(app.remove_button["state"]) == "normal"
        app.remove()
        assert [c.value for c in app.doc.find("UnlockedDrinkIDs").children] == expected

        app._select(app.doc.find("LastSavedTime"))
        assert str(app.entry["state"]) == "disabled", "the timestamp must stay read-only"
        app._select(app.doc.find("SearchState"))
        assert str(app.entry["state"]) == "disabled", "a struct itself is not editable"
        counts = app.doc.find("EachRoundWinCounts")
        new_key = max(key.value for key, _ in counts.children) + 1
        app._select(counts)
        app.add(key_text=str(new_key), value_text="1")
        assert app.doc.find("EachRoundWinCounts").children[-1][0].value == new_key

        app.save(save_as=True, target=out)
        result = gvas.SaveFile.load(out)
        assert result.find("Coins").value == before + 1
        assert [c.value for c in result.find("UnlockedDrinkIDs").children] == expected
        assert result.find("EachRoundWinCounts").children[-1][1].value == 1
        assert "未保存" not in app.status.cget("text"), "saving clears the unsaved marker"
        app.update()
    finally:
        app.destroy()


def report_selftest(text, passed):
    """Print to the console when there is one; a windowless exe shows a dialog and a log file."""
    text = text[:1500]
    with open(SELFTEST_LOG, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    if sys.stdout is None:
        (messagebox.showinfo if passed else messagebox.showerror)("存档修改器自测", text)
    else:
        print(text)


def selftest():
    """Run all checks against a temporary copy; the real save is only ever read.

    Returns True when everything passed.
    """
    import shutil

    global filedialog, messagebox, simpledialog
    source = os.path.join(DEFAULT_DIR, DEFAULT_FILE)
    work = tempfile.mkdtemp(prefix="saveeditor_selftest_")
    path, out = os.path.join(work, "GameData.sav"), os.path.join(work, "out.sav")
    real_box = messagebox
    messagebox = QuietBox()
    filedialog = simpledialog = NoDialog()
    passed, text = False, ""
    try:
        if not os.path.isfile(source):
            raise RuntimeError(f"自测需要默认位置存在一份存档：\n{source}")
        with open(source, "rb") as f:
            original = f.read()
        shutil.copy2(source, path)
        check_library(path, os.path.join(work, "backup"), original)
        check_window(path, out)
        assert not messagebox.problems, messagebox.problems
        with open(source, "rb") as f:
            assert f.read() == original, "the real save must never be touched by the self-test"
        passed, text = True, "自测通过：已在存档副本上完成修改、保存和读回的全部检查，真实存档未被改动。"
    except Exception:
        import traceback
        text = "自测失败：\n\n" + "".join(traceback.format_exception(*sys.exc_info()))
    finally:
        shutil.rmtree(work, ignore_errors=True)
        messagebox = real_box
    report_selftest(text, passed)
    return passed


if __name__ == "__main__":
    enable_high_dpi()
    if "--selftest" in sys.argv:
        sys.exit(0 if selftest() else 1)
    else:
        args = [a for a in sys.argv[1:] if not a.startswith("--")]
        if not args and os.path.isfile(os.path.join(DEFAULT_DIR, DEFAULT_FILE)):
            args.append(os.path.join(DEFAULT_DIR, DEFAULT_FILE))  # opened read-only until "保存到存档"
        try:
            EditorApp(args[0] if args else None).mainloop()
        except Exception:  # launched without a console, so the traceback has to be shown
            import traceback
            messagebox.showerror("程序出错了", "".join(traceback.format_exception(*sys.exc_info())))
            raise
