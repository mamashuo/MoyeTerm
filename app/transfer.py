# -*- coding: utf-8 -*-
"""传输队列：上传/下载任务、进度、速度、取消；底部停靠面板。"""
import os
import posixpath
import re
import threading
import time

from PySide6.QtCore import QItemSelectionModel, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView,
                               QLabel, QMenu, QStyledItemDelegate, QStyle, QTableView,
                               QToolButton, QVBoxLayout, QWidget)

from . import icons
from . import theme


def human_size(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d B" % int(n)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "-"


_RE_NUM = re.compile(r"(\d+)")


def natkey(name):
    """自然排序：file2 排在 file10 前面（文件面板和传输队列共用）。"""
    return tuple((1, int(t)) if t.isdigit() else (0, t.lower())
                 for t in _RE_NUM.split(name))


class _Cancelled(Exception):
    pass


class TransferJob:
    _next_id = 0

    def __init__(self, kind, local, remote):
        TransferJob._next_id += 1
        self.id = TransferJob._next_id
        self.kind = kind          # 'up' / 'down'
        self.local = local
        self.remote = remote
        self.size = 0
        self.done = 0
        self.status = "排队中"
        self.speed = 0.0
        self.cancel_flag = False
        self.end_time = None      # 结束（完成 / 取消 / 失败）的时刻；没结束的没有
        self._last_t = 0.0
        try:
            self.name = os.path.basename(local if kind == "up" else remote) or remote
        except Exception:
            self.name = remote

    @property
    def finished(self):
        return self.status in ("完成", "已取消") or self.status.startswith("失败")


class TransferManager(QObject):
    sig_enqueued = Signal(object)     # TransferJob（入队即发，快速小任务也不丢）
    sig_done = Signal(object)         # TransferJob（结束即发：完成 / 取消 / 失败；工作线程里发）

    def __init__(self, session):
        super().__init__()
        self.session = session
        # 本地终端标签页里的「上传 / 下载」其实是本机内部的复制：传输面板的方向一栏换词
        self.local = getattr(session, "protocol", "") == "local"
        self.jobs = []
        self._queue = []
        self._cond = threading.Condition()
        self._worker = None
        self._running = True

    # ---------- 队列操作 ----------
    def enqueue(self, kind, local, remote):
        job = TransferJob(kind, local, remote)
        self.jobs.append(job)
        with self._cond:
            self._queue.append(job)
            self._cond.notify()
        self._ensure_worker()
        self.sig_enqueued.emit(job)
        return job

    def cancel(self, job):
        job.cancel_flag = True
        if not job.finished:
            job.status = "已取消"
            # 还在排队、没轮到的任务不会再进工作线程，结束时刻就记在取消这一下；
            # 正在传的那个真正停下来时，_run_job 会覆盖成实际的停止时刻
            if job.end_time is None:
                job.end_time = time.time()

    def cancel_all(self):
        for j in self.jobs:
            if not j.finished:
                self.cancel(j)

    def clear_finished(self):
        self.jobs = [j for j in self.jobs if not j.finished]

    def close(self):
        self._running = False
        with self._cond:
            self._cond.notify_all()

    # ---------- 工作线程 ----------
    def _ensure_worker(self):
        with self._cond:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._worker_loop, daemon=True)
                self._worker.start()

    def _worker_loop(self):
        while True:
            with self._cond:
                while self._running and not self._queue:
                    self._cond.wait()
                if not self._running:
                    return
                job = self._queue.pop(0)
            if job.cancel_flag or job.finished:
                continue
            self._run_job(job)

    def _run_job(self, job):
        job.status = "传输中"
        job._last_t = time.time()
        try:
            self._transfer(job, job._last_t)
        finally:
            job.end_time = time.time()        # 完成 / 取消 / 失败：结束时刻只在这一处记
            self.sig_done.emit(job)

    def _transfer(self, job, t0):
        try:
            sftp = self.session.open_sftp()
        except Exception as e:
            job.status = "失败：%s" % e
            return

        def cb(sent, total):
            if job.cancel_flag:
                raise _Cancelled()
            job.done = sent
            if total:
                job.size = total
            now = time.time()
            if now - job._last_t >= 0.3:
                job.speed = job.done / max(1e-6, now - t0)
                job._last_t = now

        try:
            if job.kind == "up":
                # TFTP 这类没有目录概念的文件接口不建目录（needs_dirs=False）
                if getattr(sftp, "needs_dirs", True):
                    self._ensure_remote_dir(sftp, posixpath.dirname(job.remote) or "/")
                sftp.put(job.local, job.remote, callback=cb)
            else:
                d = os.path.dirname(job.local)
                if d:
                    os.makedirs(d, exist_ok=True)
                sftp.get(job.remote, job.local, callback=cb)
            if not job.cancel_flag:
                job.status = "完成"
                job.done = job.size
        except _Cancelled:
            job.status = "已取消"
        except Exception as e:
            job.status = "失败：%s" % str(e)[:200]
        finally:
            try:
                sftp.close()
            except Exception:
                pass

    @staticmethod
    def _ensure_remote_dir(sftp, rdir):
        parts = [p for p in rdir.split("/") if p]
        cur = ""
        for part in parts:
            cur += "/" + part
            try:
                st = sftp.stat(cur)
                if st.st_mode and not (st.st_mode & 0o40000):
                    return  # 目标存在但是文件，让 put 自己报错
            except IOError:
                try:
                    sftp.mkdir(cur)
                except IOError:
                    pass


_COLS = ["文件", "方向", "大小", "进度", "速度", "状态", "完成时间"]
_C_FILE, _C_DIR, _C_SIZE, _C_PCT, _C_SPEED, _C_STATUS, _C_END = range(len(_COLS))

# 状态列的排序：没结束的在前，之后 失败 → 已取消 → 完成（状态是「失败：原因」时按前两个字归类）
_STATUS_RANK = {"排队中": 0, "传输中": 1, "失败": 2, "已取消": 3, "完成": 4}


def _sort_key(job, col):
    """排序用的键：按列取能比大小的值（文件名自然序，大小 / 进度 / 速度按数值）。"""
    if col == _C_FILE:
        return natkey(job.name)
    if col == _C_DIR:
        return 0 if job.kind == "up" else 1
    if col == _C_SIZE:
        return job.size
    if col == _C_PCT:
        return (job.done / job.size) if job.size else -1.0     # 还不知道总大小的排在最前
    if col == _C_SPEED:
        return job.speed
    if col == _C_STATUS:
        return _STATUS_RANK.get(job.status, _STATUS_RANK.get(job.status[:2], 9))
    return 0


def _end_time_str(job):
    ts = getattr(job, "end_time", None)
    if not ts:
        return ""
    fmt = "%m-%d %H:%M:%S" if time.localtime(ts).tm_year == time.localtime().tm_year \
        else "%Y-%m-%d %H:%M:%S"
    try:
        return time.strftime(fmt, time.localtime(ts))
    except Exception:
        return "-"


class _ProgressDelegate(QStyledItemDelegate):
    def paint(self, p, option, index):
        val = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(val, (int, float)):
            super().paint(p, option, index)
            return
        p.save()
        # option.state 是 QStyle.StateFlag 枚举，不能直接和整数做位运算（PySide6 新版会抛
        # TypeError，这一格就画不出来）；和 State_Selected 本身比
        sel = bool(option.state & QStyle.StateFlag.State_Selected)
        u = theme.U
        p.fillRect(option.rect, QColor(u("view_sel") if sel else u("view_bg")))
        rect = option.rect.adjusted(2, 4, -2, -4)
        p.setPen(QColor(u("border")))
        p.drawRect(rect)
        w = int((rect.width() - 2) * max(0.0, min(1.0, val)))
        if w > 0:
            # prog_fill：浅色主题下比 accent 浅一档（accent 整格实心太深），深色 = accent 不变
            p.fillRect(rect.adjusted(1, 1, -(rect.width() - 1 - w), -1),
                       QColor(u("prog_fill")))
        p.setPen(QColor(u("text")))
        p.drawText(option.rect, Qt.AlignmentFlag.AlignCenter, "%d%%" % int(val * 100))
        p.restore()


class TransferPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._manager = None
        self._row_map = {}
        self._sort = None            # (列, 是否倒序)；None = 不排序，按入队先后
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 2, 6, 2)
        self.lbl = QLabel("无传输任务")
        bar.addWidget(self.lbl)
        bar.addStretch(1)
        self.b_clear = QToolButton()
        self.b_clear.setObjectName("Flat")
        self.b_clear.setText("清除已完成")
        self.b_clear.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.b_clear.clicked.connect(self._clear_done)
        bar.addWidget(self.b_clear)
        self.b_cancel = QToolButton()
        self.b_cancel.setObjectName("Flat")
        self.b_cancel.setText("全部取消")
        self.b_cancel.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.b_cancel.clicked.connect(self._cancel_all)
        bar.addWidget(self.b_cancel)
        self.apply_theme()
        lay.addLayout(bar)

        self.model = QStandardItemModel(0, len(_COLS), self)
        self.model.setHorizontalHeaderLabels(_COLS)
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.verticalHeader().setVisible(False)
        self.view.verticalHeader().setDefaultSectionSize(24)
        hh = self.view.horizontalHeader()
        hh.setSectionResizeMode(_C_FILE, QHeaderView.ResizeMode.Stretch)
        for i in range(1, len(_COLS)):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        # 点标题排序。不用 QTableView 自带的 sortingEnabled：它一打开就先按第 0 列排一次，
        # 而这里的缺省顺序是入队先后；而且它每变一格都重排，行号跟着跳，右键菜单认行就对不上任务
        hh.setSectionsClickable(True)
        hh.sectionClicked.connect(self._header_clicked)
        self.view.setItemDelegateForColumn(_C_PCT, _ProgressDelegate(self.view))
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.view, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()

    def bind(self, manager):
        self._manager = manager
        self._row_map = {}
        self.model.setRowCount(0)
        self._refresh()

    def apply_theme(self):
        self.b_clear.setIcon(icons.icon("clear", theme.U("text2"), 16))
        self.b_cancel.setIcon(icons.icon("x", theme.U("text2"), 16))
        self.lbl.setStyleSheet("color:%s;" % theme.U("text2"))

    def _clear_done(self):
        if self._manager:
            self._manager.clear_finished()
            self._refresh()

    def _cancel_all(self):
        if self._manager:
            self._manager.cancel_all()

    def _menu(self, pos):
        if not self._manager:
            return
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        jid = self.model.item(idx.row(), 0).data(Qt.ItemDataRole.UserRole)
        job = next((j for j in self._manager.jobs if j.id == jid), None)
        if job is None:
            return
        m = QMenu(self)
        a_cancel = m.addAction("取消该任务")
        a_remove = m.addAction("从列表移除")
        act = m.exec(self.view.viewport().mapToGlobal(pos))
        if act is a_cancel:
            self._manager.cancel(job)
        elif act is a_remove and job.finished:
            self._remove(job)

    def _remove(self, job):
        """把一个已结束的任务从列表里拿掉。"""
        if self._manager and job in self._manager.jobs:
            self._manager.jobs.remove(job)
            # 不单独 removeRow：行是照排好序的任务列表渲染的，交给 _refresh 整体对一遍，
            # 多出来的尾行它会删掉，其余任务的行号不会错位
            self._refresh()

    # ---------- 排序 ----------
    def _header_clicked(self, col):
        if col < 0 or col >= len(_COLS):
            return
        if self._sort is None or self._sort[0] != col:
            self._sort = (col, False)              # 第一下：升序
        elif not self._sort[1]:
            self._sort = (col, True)               # 第二下：降序
        else:
            self._sort = None                      # 第三下：回到入队先后
        hh = self.view.horizontalHeader()
        if self._sort is None:
            hh.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            hh.setSortIndicatorShown(False)
        else:
            hh.setSortIndicator(col, Qt.SortOrder.DescendingOrder if self._sort[1]
                                else Qt.SortOrder.AscendingOrder)
            hh.setSortIndicatorShown(True)
        self._refresh()

    def _ordered(self, jobs):
        col, desc = self._sort or (None, False)
        jobs = sorted(jobs, key=lambda j: j.id)        # 先按入队先后，同键的才算稳定
        if col is None:
            return jobs
        if col == _C_END:
            # 没结束的任务没有完成时间：不管正序倒序都排在最后
            done = sorted((j for j in jobs if getattr(j, "end_time", None) is not None),
                          key=lambda j: j.end_time, reverse=desc)
            return done + [j for j in jobs if getattr(j, "end_time", None) is None]
        return sorted(jobs, key=lambda j: _sort_key(j, col), reverse=desc)

    def _selected_ids(self):
        ids = set()
        for idx in self.view.selectionModel().selectedRows():
            jid = self.model.item(idx.row(), 0).data(Qt.ItemDataRole.UserRole)
            if jid is not None:
                ids.add(jid)
        return ids

    def _reselect(self, ids):
        """按任务（不是按行号）把选中的行选回去。"""
        rows = {self._row_map.get(j) for j in ids}
        rows.discard(None)
        sm = self.view.selectionModel()
        if {i.row() for i in sm.selectedRows()} == rows:
            return
        sm.clearSelection()
        for r in rows:
            sm.select(self.model.index(r, 0),
                      QItemSelectionModel.Select | QItemSelectionModel.Rows)

    # ---------- 刷新 ----------
    def _refresh(self):
        m = self._manager
        if m is None:
            self.lbl.setText("无传输任务")
            return
        jobs = self._ordered(m.jobs)
        while self.model.rowCount() > len(jobs):      # 清掉 / 移除任务后多出来的尾行
            self.model.removeRow(self.model.rowCount() - 1)
        # 排着序的时候行会随任务的状态挪动：先记住选中的是哪些任务，重排后按任务选回去
        selected = self._selected_ids() if self._sort is not None else ()
        self._row_map = {}
        for r, job in enumerate(jobs):
            if r >= self.model.rowCount():
                self.model.insertRow(r)
                for c in range(len(_COLS)):
                    self.model.setItem(r, c, QStandardItem())
            self._row_map[job.id] = r
            self._fill_row(r, job, m)
        if selected:
            self._reselect(selected)
        active = sum(1 for j in m.jobs if not j.finished)
        done = sum(1 for j in m.jobs if j.status == "完成")
        self.lbl.setText("任务 %d 个：进行中 %d，已完成 %d" % (len(m.jobs), active, done))

    def _fill_row(self, r, job, m):
        """把一个任务写进第 r 行。排序会把任务挪到别的行上，所以整行都核对一遍；
        值没变的格子不动（少发 dataChanged：后面几列是按内容自适应宽度的，发一次重算一次）。"""
        pct = (job.done / job.size) if job.size else None
        if getattr(m, "local", False):
            arrows = ("→ 复制", "← 复制")
        else:
            arrows = ("→ 上传", "← 下载")
        vals = [
            job.name,
            arrows[0] if job.kind == "up" else arrows[1],
            human_size(job.size) if job.size else "",
            pct,
            ("%s/s" % human_size(job.speed)) if job.status == "传输中" and job.speed else "",
            job.status,
            _end_time_str(job),
        ]
        for c, v in enumerate(vals):
            item = self.model.item(r, c)
            if item is None:
                continue
            if c == _C_PCT:
                if item.data(Qt.ItemDataRole.UserRole) != v:
                    item.setData(v, Qt.ItemDataRole.UserRole)
                if item.data(Qt.ItemDataRole.DisplayRole) != "":
                    item.setData("", Qt.ItemDataRole.DisplayRole)
            else:
                text = str(v)
                if item.data(Qt.ItemDataRole.DisplayRole) != text:
                    item.setData(text, Qt.ItemDataRole.DisplayRole)
            if c == _C_FILE and item.data(Qt.ItemDataRole.UserRole) != job.id:
                item.setData(job.id, Qt.ItemDataRole.UserRole)
