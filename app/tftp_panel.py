# -*- coding: utf-8 -*-
"""TFTP 面板：TFTP 没有目录列表，只能按文件名取 / 放文件。

上半截是下载（填服务器上的文件名），下半截是上传（选本地文件）。
传输走和 SFTP 一样的传输队列，进度显示在面板底部那一行。"""
import os
import posixpath

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QProgressBar, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons
from . import session_store
from . import theme
from .statusbar import ElideLabel
from .transfer import human_size

_RECENT_MAX = 12          # 记住最近取过的远程文件名（下拉里直接选）


class TftpPanel(QWidget):
    sig_status = Signal(str)           # -> 主窗口状态栏
    sig_dir_changed = Signal(str)      # 保存目录变了（主窗口存回会话记录）

    def __init__(self, session, manager, settings=None, parent=None):
        super().__init__(parent)
        self.session = session
        self.manager = manager
        self.settings = settings
        self.save_dir = session.params.get("tftp_dir") or session_store.DOWNLOAD_DIR
        self.target = "%s:%s" % (session.params.get("host"), session.params.get("port") or 69)
        self._icon_buttons = []
        self._build_ui()
        self._conn_timer = QTimer(self)
        self._conn_timer.setInterval(400)
        self._conn_timer.timeout.connect(self._poll_connected)
        self._conn_timer.start()
        self._tx_timer = QTimer(self)
        self._tx_timer.setInterval(300)
        self._tx_timer.timeout.connect(self._poll_transfers)
        self._tx_timer.start()
        self.manager.sig_done.connect(self._on_tx_done)

    # ---------- UI ----------
    def _tool(self, name, tip, slot=None):
        b = QToolButton()
        b.setObjectName("Flat")
        b.setIcon(icons.icon(name, theme.U("text2"), 16))
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFixedSize(26, 26)
        if slot is not None:
            b.clicked.connect(slot)
        self._icon_buttons.append([b, name])
        return b

    def _section(self, title):
        """小节标题（「下载」「上传」）：加粗 + 下面一条细线。"""
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(14, 12, 14, 2)
        lay.setSpacing(4)
        t = QLabel(title)
        t.setStyleSheet("font-weight:bold; color:%s;" % theme.U("text"))
        lay.addWidget(t)
        line = QWidget()
        line.setFixedHeight(1)
        line.setStyleSheet("background:%s;" % theme.U("border"))
        lay.addWidget(line)
        return box

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(10, 8, 10, 6)
        head.setSpacing(8)
        self.ico = QLabel()
        self.ico.setFixedSize(18, 18)
        name = QLabel("TFTP")
        name.setStyleSheet("font-weight:bold; font-size:13px; color:%s;" % theme.U("text"))
        self.lbl_target = ElideLabel(self.target)
        self.lbl_target.setObjectName("StatusDim")
        self.lbl_dot = QLabel("就绪")
        for w in (self.ico, name, self.lbl_target):
            head.addWidget(w)
        head.addStretch(1)
        head.addWidget(self.lbl_dot)
        lay.addLayout(head)

        lay.addWidget(self._section("下载　服务器 → 本机"))
        form_down = QFormLayout()
        form_down.setContentsMargins(14, 6, 14, 4)
        form_down.setSpacing(8)
        form_down.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.cb_recent = QComboBox()
        self.cb_recent.setEditable(True)
        self.cb_recent.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.cb_recent.lineEdit().setPlaceholderText("服务器上的文件名，如 startup-config")
        self.cb_recent.setMinimumHeight(30)
        self.cb_recent.lineEdit().returnPressed.connect(self._download)
        for n in self._recent():
            self.cb_recent.addItem(n)
        self.btn_download = QPushButton(" 下载")
        self.btn_download.setIconSize(QSize(16, 16))
        self.btn_download.setToolTip("从服务器取这个文件（回车同）")
        self.btn_download.clicked.connect(self._download)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.cb_recent, 1)
        row.addWidget(self.btn_download)
        form_down.addRow("远程文件名", row)
        self.ed_dir = QLineEdit(self.save_dir)
        self.ed_dir.setMinimumHeight(30)
        self.ed_dir.editingFinished.connect(self._dir_edited)
        self.btn_dir = QPushButton("浏览…")
        self.btn_dir.clicked.connect(self._browse_dir)
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(self.ed_dir, 1)
        row2.addWidget(self.btn_dir)
        form_down.addRow("保存到", row2)
        lay.addLayout(form_down)
        self._hint("下载的文件存成「保存目录\\文件名」，同名文件会被覆盖", lay)

        lay.addWidget(self._section("上传　本机 → 服务器"))
        form_up = QFormLayout()
        form_up.setContentsMargins(14, 6, 14, 4)
        form_up.setSpacing(8)
        form_up.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.ed_local = QLineEdit()
        self.ed_local.setPlaceholderText("要上传到服务器的本地文件")
        self.ed_local.setMinimumHeight(30)
        self.btn_pick = QPushButton("选择文件…")
        self.btn_pick.clicked.connect(self._pick_file)
        row3 = QHBoxLayout()
        row3.setSpacing(6)
        row3.addWidget(self.ed_local, 1)
        row3.addWidget(self.btn_pick)
        form_up.addRow("本地文件", row3)
        self.ed_remote = QLineEdit()
        self.ed_remote.setPlaceholderText("留空 = 与本地文件同名")
        self.ed_remote.setMinimumHeight(30)
        self.ed_remote.returnPressed.connect(self._upload)
        self.btn_upload = QPushButton(" 上传")
        self.btn_upload.setIconSize(QSize(16, 16))
        self.btn_upload.setToolTip("把本地文件放到服务器上（回车同）")
        self.btn_upload.clicked.connect(self._upload)
        row4 = QHBoxLayout()
        row4.setSpacing(6)
        row4.addWidget(self.ed_remote, 1)
        row4.addWidget(self.btn_upload)
        form_up.addRow("远程文件名", row4)
        lay.addLayout(form_up)
        self._hint("服务器多半只允许写它自己的上传目录，名字里不要带路径", lay)

        lay.addStretch(1)
        note = QLabel("网络设备上「把配置备份到 TFTP 服务器」那种用法，需要电脑这边运行 TFTP"
                      " 服务器；MoyeTerm 目前只做客户端（从设备取文件 / 往设备放文件）。")
        note.setWordWrap(True)
        note.setObjectName("Hint")
        note.setContentsMargins(14, 8, 14, 8)
        lay.addWidget(note)

        foot = QHBoxLayout()
        foot.setContentsMargins(10, 3, 8, 5)
        foot.setSpacing(8)
        self.lbl_info = ElideLabel("")
        self.lbl_info.setObjectName("StatusDim")
        self._prog_label = QLabel("")
        self._prog_bar = QProgressBar()
        self._prog_bar.setRange(0, 100)
        self._prog_bar.setFixedWidth(110)
        self._prog_bar.setFixedHeight(6)
        self._prog_bar.setTextVisible(False)
        self._prog_cancel = self._tool("x", "取消当前传输", self._cancel_current_transfer)
        for w in (self._prog_label, self._prog_bar, self._prog_cancel):
            w.hide()
        foot.addWidget(self.lbl_info, 1)
        for w in (self._prog_label, self._prog_bar, self._prog_cancel):
            foot.addWidget(w)
        lay.addLayout(foot)
        self.apply_theme()

    @staticmethod
    def _hint(text, lay):
        lbl = QLabel(text)
        lbl.setObjectName("Hint")
        lbl.setWordWrap(True)
        lbl.setContentsMargins(14, 0, 14, 4)
        lay.addWidget(lbl)
        return lbl

    def apply_theme(self):
        self.ico.setPixmap(icons.svg_pixmap("repeat", theme.U("text2"), 18))
        self.btn_download.setIcon(icons.icon("download", theme.U("accent_fg"), 16))
        self.btn_upload.setIcon(icons.icon("upload", theme.U("accent_fg"), 16))
        for b, name in self._icon_buttons:
            b.setIcon(icons.icon(name, theme.U("text2"), 16))
        self.lbl_target.setStyleSheet("color:%s;" % theme.U("text2"))
        self._paint_dot(True)
        self._prog_label.setStyleSheet("color:%s; padding:0;" % theme.U("text2"))

    def _paint_dot(self, on):
        self.lbl_dot.setText(("● 就绪" if on else "● 已断开"))
        self.lbl_dot.setStyleSheet("color:%s; font-size:11px;"
                                   % theme.U("led_green" if on else "led_gray"))

    # ---------- 状态 ----------
    def _poll_connected(self):
        ok = self.session.is_connected
        for b in (self.btn_download, self.btn_upload, self.btn_pick):
            b.setEnabled(ok)
        self._paint_dot(ok)
        if not ok:
            self._hide_progress()

    # ---------- 保存目录 / 最近用过的文件名 ----------
    def _set_dir(self, d):
        d = os.path.normpath(d) if d else session_store.DOWNLOAD_DIR
        if d == self.save_dir:
            return
        self.save_dir = d
        self.ed_dir.setText(d)
        self.sig_dir_changed.emit(d)

    def _dir_edited(self):
        self._set_dir(self.ed_dir.text().strip())

    def _browse_dir(self):
        d = QFileDialog.getExistingDirectory(self, "TFTP 下载的保存目录", self.save_dir)
        if d:
            self._set_dir(d)

    def _recent(self):
        r = self.settings.get("tftp_recent") if self.settings is not None else None
        return list(r or [])

    def _remember(self, name):
        """把刚取过的文件名挪到下拉最前面，并存进设置（下次开软件还在）。"""
        i = self.cb_recent.findText(name)
        if i >= 0:
            self.cb_recent.removeItem(i)
        self.cb_recent.insertItem(0, name)
        while self.cb_recent.count() > _RECENT_MAX:
            self.cb_recent.removeItem(self.cb_recent.count() - 1)
        if self.settings is not None:
            self.settings.set("tftp_recent",
                              [self.cb_recent.itemText(k) for k in range(self.cb_recent.count())])
            self.settings.save()

    # ---------- 取 / 放 ----------
    def _download(self):
        remote = self.cb_recent.currentText().strip().replace("\\", "/").lstrip("/")
        if not remote:
            self.cb_recent.setFocus()
            return
        local = os.path.join(self.save_dir, os.path.basename(remote.replace("/", "\\")))
        self._remember(remote)
        self.manager.enqueue("down", local, remote)
        self.session.log_line("↓ 下载  %s  →  %s" % (remote, local))
        self._set_info("正在取 %s …" % remote)

    def _pick_file(self):
        f, _ = QFileDialog.getOpenFileName(self, "选择要上传的文件", "",
                                           "所有文件 (*.*);;固件 / 配置 (*.bin *.img *.cfg *.txt)")
        if f:
            self.ed_local.setText(f)
            if not self.ed_remote.text().strip():
                self.ed_remote.setText(os.path.basename(f))

    def _upload(self):
        local = self.ed_local.text().strip()
        if not os.path.isfile(local):
            self.sig_status.emit("请先选择一个存在的本地文件")
            self.btn_pick.setFocus()
            return
        remote = (self.ed_remote.text().strip().replace("\\", "/").lstrip("/")
                  or posixpath.basename(local.replace("\\", "/")))
        self.manager.enqueue("up", local, remote)
        self.session.log_line("↑ 上传  %s  →  %s" % (local, remote))
        self._set_info("正在放 %s …" % remote)

    # ---------- 传输进度（底部进度行） ----------
    def _poll_transfers(self):
        active = [j for j in self.manager.jobs if not j.finished]
        if active:
            run = next((x for x in active if x.status == "传输中"), active[-1])
            self._prog_label.setText(("↑ " if run.kind == "up" else "↓ ") + run.name)
            if run.size:
                self._prog_bar.setRange(0, 100)
                self._prog_bar.setValue(int(run.done / run.size * 100))
            else:
                self._prog_bar.setRange(0, 0)   # 忙碌态（TFTP 取文件时不知道总大小）
            for w in (self._prog_label, self._prog_bar, self._prog_cancel):
                w.show()
        else:
            self._hide_progress()

    def _hide_progress(self):
        for w in (self._prog_label, self._prog_bar, self._prog_cancel):
            w.hide()

    def _cancel_current_transfer(self):
        jobs = [j for j in self.manager.jobs if not j.finished]
        if jobs:
            run = next((x for x in jobs if x.status == "传输中"), jobs[0])
            self.manager.cancel(run)
            self.sig_status.emit("已请求取消传输")

    def _on_tx_done(self, job):
        """传输队列里有一个任务结束了（信号从工作线程发出，Qt 会排到界面线程执行）。
        结果写在面板底部那一行；日志台里另有完整的一笔。"""
        what = "上传" if job.kind == "up" else "下载"
        if job.status == "完成":
            size = "（%s）" % human_size(job.size) if job.size else ""
            self._set_info("%s完成：%s%s" % (what, job.name, size))
        elif job.status.startswith("失败"):
            self._set_info("%s失败：%s" % (what, job.status[3:]), warn=True)
        else:
            self._set_info("%s已取消：%s" % (what, job.name))

    def _set_info(self, text, warn=False):
        self.lbl_info.setText(text)
        self.lbl_info.setStyleSheet("color:%s; padding-left:4px; padding-right:4px;"
                                    % theme.U("led_red" if warn else "text2"))

    def close_all_watchers(self):
        pass
