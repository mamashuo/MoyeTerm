# -*- coding: utf-8 -*-
"""本地文件面板：本地终端标签页左边的那一栏。

面板和远程的 SFTP 面板是同一个（SftpPanel），这里只换掉会不一样的几处：
  * 路径是 Windows 的写法（C:\\Users\\x、\\\\server\\share），盘符根就是最上一层
  * 双击文件 = 用关联的程序直接打开本机上的这一份（不下载副本、不回传）
  * 删除 = 移到回收站（能还原），面板里不做永久删除
  * 「上传 / 下载」在这里是「复制到这儿 / 复制到别处」
  * 终端里 cd 了，面板跟着走（follow）
"""
import os

from PySide6.QtWidgets import QMessageBox

from . import local_fs
from .ssh_session import run_async
from .sftp_panel import ROLE_ISDIR, ROLE_PATH, SftpPanel


class LocalPanel(SftpPanel):
    ROOT = "C:/"
    HINT = "本地终端打开后显示它所在的目录"
    HINT_OFF = "本地终端已经退出 —— 重新打开后（终端里按 R，或点「重新连接」）显示它所在的目录"
    # 面板始终跟着 shell 走：重新打开的 shell 起在用户目录，不回到断开前浏览的地方
    RESTORE_LAST = False
    TEXT = dict(SftpPanel.TEXT, **{
        "path_ph": "本地路径，回车跳转", "root_tip": "回到盘符根目录",
        "up_files": "复制文件到此…", "up_dir": "复制文件夹到此…", "copy_to": "复制到…",
        "edit": "打开", "copy_path": "复制路径",
        "pick_up": "选择要复制的文件", "pick_updir": "选择要复制的文件夹",
        "enq_up": "已加入 %d 个复制任务", "drop": "已加入 %d 个复制任务 → %s",
        "updir": "复制文件夹：已加入 %d 个文件", "down_to": "复制到哪个目录",
        "save_as": "复制到", "downdir": "复制文件夹：已加入 %d 个文件",
        "walk_fail": "遍历文件夹失败：%s",
    })

    def __init__(self, session, manager, settings=None, parent=None):
        super().__init__(session, manager, settings, parent, label="本地文件")

    # ---------- 路径：Windows 的写法 ----------
    def _norm_path(self, path):
        return local_fs.normalize(path)

    def _is_root(self, path):
        return local_fs.is_root(path)

    def root_path(self):
        return local_fs.drive_root(self.cwd)

    def _parent_of(self, path):
        return local_fs.parent(path)

    def _join(self, path, name):
        return local_fs.join(path, name)

    def _display(self, path):
        return local_fs.to_win(path)

    def _copy_text(self, path):
        # 贴到 cmd / PowerShell 里就能用，所以给反斜杠的写法
        return local_fs.to_win(path)

    def cd_home(self):
        self.cd(local_fs.home())

    def follow(self, path):
        """终端里的 shell 报了它所在的目录：面板跟着走（已经在那儿就不动）。"""
        if not self.session.is_connected:
            return
        try:
            path = self._norm_path(path)
        except (ValueError, OSError):
            return
        if path != self._target:
            self.cd(path)

    # ---------- 打开 / 删除 ----------
    def edit_file(self, rpath):
        """双击文件：用关联的程序打开本机上的这一份（和资源管理器里双击一样），
        没有下载副本、也不会回传。"""
        win = local_fs.to_win(rpath)
        try:
            os.startfile(win)
            self.sig_status.emit("已打开：%s" % win)
        except OSError:
            # 这个扩展名没有关联程序：让系统弹「你要如何打开这个文件？」
            try:
                os.startfile(win, "openas")
            except OSError as e:
                self.sig_status.emit("无法打开：%s" % e)

    def delete_selected(self):
        """把选中的项移到回收站（能还原），完成后自动刷新。"""
        items = [it for it in self._sel_items()
                 if it is not None and not str(it.text()).startswith("..")]
        if not items:
            return
        paths = [local_fs.to_win(it.data(ROLE_PATH)) for it in items]
        nfiles = sum(1 for it in items if not it.data(ROLE_ISDIR))
        names = "、".join(os.path.basename(p) for p in paths[:5])
        if len(paths) > 5:
            names += " 等"
        if QMessageBox.question(
                self, "删除确认",
                "把这 %d 项（文件 %d、文件夹 %d）移到回收站？\n%s"
                % (len(paths), nfiles, len(paths) - nfiles, names),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return

        def job():
            if not local_fs.recycle(paths):
                raise OSError("系统没能把它们移到回收站（网络位置、可移动磁盘上可能没有回收站）")

        def done(_r):
            self.cd(self.cwd, force=True)
            self.sig_status.emit("已移到回收站：%d 项" % len(paths))

        def fail(e):
            self.cd(self.cwd, force=True)
            self.sig_status.emit("删除失败：%s" % e)

        run_async(job, on_done=done, on_fail=fail)
