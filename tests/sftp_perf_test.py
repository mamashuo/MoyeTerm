# -*- coding: utf-8 -*-
"""SFTP 切目录性能对比：旧实现（v2）vs 新实现（v3）。

A. 网络部分（需要能连上路由器）：旧 = 每次新开 SFTP 通道 + listdir_attr + 多余的 stat；
   新 = 复用常驻通道 + listdir_iter。
B. 界面部分（离屏 Qt，不需要网络）：旧 = 逐格 setItem + 代理动态排序 + 列宽自适应；
   新 = 整批填充 + 关动态排序 + 固定列宽。
   旧实现在大目录下慢到离谱，所以每一档放进子进程限时跑，超时就记「>N 秒未完成」。

运行：python tests/sftp_perf_test.py [host] [user] [key_path]
"""
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

DIRS = ["/root", "/etc", "/usr/lib/x86_64-linux-gnu", "/var/lib/dpkg/info"]
SIZES = (100, 500, 2000, 5635)
OLD_TIMEOUT = 180.0


def part_network(host, user, key):
    import paramiko
    from paramiko import SFTPClient
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(hostname=host, username=user, key_filename=key, timeout=15,
              allow_agent=True, look_for_keys=False)
    t = c.get_transport()

    def old_way(path):
        t0 = time.perf_counter()
        s = SFTPClient.from_transport(t)       # 开通道 + 子系统握手 + INIT
        t1 = time.perf_counter()
        ents = s.listdir_attr(path)            # OPENDIR + READDIR(+CLOSE)
        t2 = time.perf_counter()
        s.stat(path)                           # 多余的一次 STAT（结果没用）
        s.close()
        t3 = time.perf_counter()
        return ents, (t1 - t0) * 1000, (t2 - t1) * 1000, (t3 - t2) * 1000

    shared = SFTPClient.from_transport(t)
    shared.normalize(".")

    def new_way(path):
        t0 = time.perf_counter()
        ents = list(shared.listdir_iter(path))
        return ents, (time.perf_counter() - t0) * 1000

    print("== A. 网络部分（%s@%s）==" % (user, host), flush=True)
    print("%-28s %6s | %-36s | %s"
          % ("目录", "项数", "旧: 开通道 / 列表 / stat (ms)", "新: 常驻通道列表 (ms)"), flush=True)
    tot_old = tot_new = 0.0
    for d in DIRS:
        try:
            e_old, t_open, t_list, t_stat = old_way(d)
            _, t_new = new_way(d)
        except Exception as e:
            print("%-28s 跳过：%s" % (d, e), flush=True)
            continue
        # 各再跑两轮，取较稳的一轮
        for _ in range(2):
            e2, o1, o2, o3 = old_way(d)
            if o1 + o2 + o3 < t_open + t_list + t_stat:
                t_open, t_list, t_stat = o1, o2, o3
            _, n2 = new_way(d)
            t_new = min(t_new, n2)
        tot_old += t_open + t_list + t_stat
        tot_new += t_new
        print("%-28s %6d | %6.1f / %6.1f / %5.1f  = %6.1f | %6.1f"
              % (d, len(e_old), t_open, t_list, t_stat, t_open + t_list + t_stat, t_new),
              flush=True)
    print("合计：旧 %.1f ms → 新 %.1f ms" % (tot_old, tot_new), flush=True)
    shared.close()
    c.close()


# ---------------- B. 界面部分 ----------------

def _entries(n):
    out = []
    for i in range(n):
        is_dir = i % 7 == 0
        out.append(("dir%04d/" % i if is_dir else "file_%05d_checkpoint.py" % i,
                    "" if is_dir else "%d.1 KB" % (i % 900 + 1), "rwxr-xr-x", "11-25 09:40"))
    return out


def _ui(kind, n):
    """kind='old'/'new'，按各自的做法把 n 行填进视图，返回耗时 ms（含最后一次性布局）。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSortFilterProxyModel, Qt
    from PySide6.QtGui import QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QApplication, QHeaderView, QTreeView

    app = QApplication.instance() or QApplication([])

    class OldProxy(QSortFilterProxyModel):
        def lessThan(self, left, right):
            if left.column() == 0:
                dl, dr = left.data(Qt.ItemDataRole.UserRole), right.data(Qt.ItemDataRole.UserRole)
                if dl != dr:
                    return bool(dl)
                nl = (left.data(Qt.ItemDataRole.DisplayRole) or "").lower()
                nr = (right.data(Qt.ItemDataRole.DisplayRole) or "").lower()
                return nl < nr
            try:
                return (float(left.data(Qt.ItemDataRole.UserRole) or 0)
                        < float(right.data(Qt.ItemDataRole.UserRole) or 0))
            except (TypeError, ValueError):
                return False

    view = QTreeView()
    model = QStandardItemModel(0, 4)
    proxy = OldProxy() if kind == "old" else QSortFilterProxyModel()
    proxy.setDynamicSortFilter(kind == "old")      # 旧：边插边排；新：填完再排
    proxy.setSourceModel(model)
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    hh = view.header()
    hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    for i in (1, 2, 3):
        hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents if kind == "old"
                                else QHeaderView.ResizeMode.Interactive)
    view.resize(400, 600)
    view.show()
    ents = _entries(n)

    t0 = time.perf_counter()
    if kind == "old":
        model.setRowCount(0)
        for vals in ents:
            r = model.rowCount()
            for c, v in enumerate(vals):
                it = QStandardItem(str(v))
                it.setData(False, Qt.ItemDataRole.UserRole)
                if c == 0 and v.endswith("/"):
                    it.setData(True, Qt.ItemDataRole.UserRole)
                model.setItem(r, c, it)
    else:
        view.setUpdatesEnabled(False)
        try:
            model.setRowCount(0)
            root = model.invisibleRootItem()
            for vals in ents:
                root.appendRow([QStandardItem(v) for v in vals])
        finally:
            view.setUpdatesEnabled(True)
    app.processEvents()
    ms = (time.perf_counter() - t0) * 1000
    view.close()
    return ms


def part_ui():
    print("== B. 界面部分（离屏 Qt，填充耗时 ms）==", flush=True)
    print("%-8s %18s %12s" % ("行数", "旧: 逐格写入+动态排序", "新: 整批填充"), flush=True)
    for n in SIZES:
        t_new = min(_ui("new", n) for _ in range(3))
        try:
            r = subprocess.run([sys.executable, "-u", os.path.abspath(__file__),
                                "--old-populate", str(n)],
                               capture_output=True, text=True, timeout=OLD_TIMEOUT)
            line = [x for x in r.stdout.splitlines() if x.startswith("ms=")]
            t_old_txt = "%.0f" % float(line[0][3:]) if line else "失败：" + r.stderr[-200:]
        except subprocess.TimeoutExpired:
            t_old_txt = ">%d 秒未完成" % int(OLD_TIMEOUT)
        print("%-8d %18s %12.0f" % (n, t_old_txt, t_new), flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--old-populate":
        print("ms=%f" % _ui("old", int(sys.argv[2])), flush=True)
    else:
        if len(sys.argv) > 3:
            try:
                part_network(sys.argv[1], sys.argv[2], sys.argv[3])
            except Exception as e:
                print("网络部分跳过：%s" % e, flush=True)
        part_ui()
