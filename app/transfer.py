# -*- coding: utf-8 -*-
"""传输队列：上传/下载任务、进度、速度、取消；底部停靠面板。"""
import os
import posixpath
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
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
        t0 = job._last_t
        try:
            sftp = self.session.open_sftp()
        except Exception as e:
            job.status = "失败：%s" % e
            self.sig_done.emit(job)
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
            self.sig_done.emit(job)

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


_COLS = ["文件", "方向", "大小", "进度", "速度", "状态"]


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
            p.fillRect(rect.adjusted(1, 1, -(rect.width() - 1 - w), -1),
                       QColor(u("accent")))
        p.setPen(QColor(u("text")))
        p.drawText(option.rect, Qt.AlignmentFlag.AlignCenter, "%d%%" % int(val * 100))
        p.restore()


class TransferPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._manager = None
        self._row_map = {}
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
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in (1, 2, 3, 4, 5):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        self.view.setItemDelegateForColumn(3, _ProgressDelegate(self.view))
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
            self._row_map = {}
            self.model.setRowCount(0)

    def _cancel_all(self):
        if self._manager:
            self._manager.cancel_all()

    def _find_row(self, jid):
        for r in range(self.model.rowCount()):
            it = self.model.item(r, 0)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == jid:
                return r
        return -1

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
            r = self._find_row(job.id)
            self._manager.jobs.remove(job)
            self._row_map.pop(job.id, None)
            if r >= 0:
                self.model.removeRow(r)
                # 删掉一行后其余任务的行号全变了，_row_map 还是旧的：照着表里
                # 现在的位置重建。不重建的话 _refresh 校验不过会在尾部另造一行，
                # 旧的那行从此冻住（正在传输的任务会留下一个进度不动的假行）
                self._row_map = {}
                for i in range(self.model.rowCount()):
                    it = self.model.item(i, 0)
                    if it is not None:
                        jid = it.data(Qt.ItemDataRole.UserRole)
                        if jid is not None:
                            self._row_map[jid] = i

    def _refresh(self):
        m = self._manager
        if m is None:
            self.lbl.setText("无传输任务")
            return
        for job in m.jobs:
            r = self._row_map.get(job.id)
            if r is None or r >= self.model.rowCount() or \
               self.model.item(r, 0).data(Qt.ItemDataRole.UserRole) != job.id:
                r = self.model.rowCount()
                self.model.insertRow(r)
                items = [QStandardItem() for _ in range(len(_COLS))]
                items[0].setData(job.id, Qt.ItemDataRole.UserRole)
                for c, it in enumerate(items):
                    self.model.setItem(r, c, it)
                self._row_map[job.id] = r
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
            ]
            for c, v in enumerate(vals):
                item = self.model.item(r, c)
                if item is None:
                    continue
                if c == 3:
                    item.setData(v, Qt.ItemDataRole.UserRole)
                    item.setData("", Qt.ItemDataRole.DisplayRole)
                else:
                    item.setData(str(v), Qt.ItemDataRole.DisplayRole)
        active = sum(1 for j in m.jobs if not j.finished)
        done = sum(1 for j in m.jobs if j.status == "完成")
        self.lbl.setText("任务 %d 个：进行中 %d，已完成 %d" % (len(m.jobs), active, done))
