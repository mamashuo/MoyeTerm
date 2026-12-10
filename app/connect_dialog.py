# -*- coding: utf-8 -*-
"""新建/编辑会话对话框：顶部选协议（SSH / Telnet / FTP / TFTP / 串口），下面的字段跟着协议换。
返回 (持久化记录, 运行时口令字典)。老的会话记录没有 protocol 字段，一律当 SSH。"""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QToolButton, QVBoxLayout,
                               QWidget)

from . import icons
from . import protocols
from . import theme
from .secure_store import protect_str
from .serial_session import available_ports

# 本地回显：Telnet 的规矩是服务器不发 WILL ECHO 就由客户端自己回显
_ECHO_MODES = [("auto", "自动（服务器不回显时自己回显）"), ("on", "总是开"), ("off", "总是关")]
_ENCODINGS = ["utf-8", "gbk", "gb2312", "big5", "gb18030", "shift_jis", "euc-kr", "latin-1"]
# 串口帧格式：写法同 MobaXterm 的 Advanced Serial settings
_PARITY = [("N", "无（None）"), ("E", "偶校验（Even）"), ("O", "奇校验（Odd）"),
           ("M", "标记（Mark）"), ("S", "空格（Space）")]
_FLOW = [("none", "无（None）"), ("xonxoff", "XON / XOFF（软件流控）"), ("rtscts", "RTS / CTS（硬件流控）")]

_NOTES = {
    "ssh": "",
    "telnet": "Telnet 不加密，账号和密码都是明文传输，只适合内网设备或老旧系统。"
              "用户名 / 密码留空则不自动登录，看到提示后手动输入。",
    "ftp": "连上后左边浏览服务器的目录（双击下载或编辑、拖入文件上传），右边显示服务器的应答。"
           "老设备或中文 Windows 服务器上文件名乱码时，把服务器编码换成 GBK。",
    "tftp": "TFTP 没有账号、也没有目录列表：只能按文件名把服务器上的文件取下来，"
            "或者把本地文件上传成指定的名字。",
    "serial": "串口连的是本机的 COM 口（USB 转串口也算）：交换机 Console、开发板调试口都用它。"
              "参数同 MobaXterm：波特率、数据位、停止位、校验位、流控。",
}


class ConnectDialog(QDialog):
    def __init__(self, parent=None, rec=None):
        super().__init__(parent)
        rec = dict(rec or {})
        self._rec_id = rec.get("id")
        self._orig = rec                # 编辑前的记录（有的事项不在对话框里，保存时要原样带走）
        editing = bool(rec.get("id"))
        self._proto = protocols.of(rec)
        self.setWindowTitle("编辑会话" if editing else "新建会话")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumWidth(500)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(icons.logo(44))
        col = QVBoxLayout()
        col.setSpacing(2)
        title = QLabel("编辑会话" if editing else "新建会话")
        title.setStyleSheet("font-size:16px; font-weight:bold; color:%s;" % theme.U("text"))
        sub = QLabel("连接信息 · 可选保存密码（Windows DPAPI 加密，仅本机当前用户可解）")
        sub.setStyleSheet("color:%s;" % theme.U("text2"))
        sub.setWordWrap(True)
        col.addWidget(title)
        col.addWidget(sub)
        head.addWidget(logo)
        head.addLayout(col, 1)
        lay.addLayout(head)

        # 协议：一排分段按钮
        seg = QHBoxLayout()
        seg.setSpacing(6)
        self._seg = {}
        for p, ptitle, _desc, _port, _user in protocols.PROTOCOLS:
            b = QToolButton()
            b.setObjectName("ProtoSeg")
            b.setText(ptitle)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setIconSize(QSize(16, 16))
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, p=p: self.set_protocol(p))
            seg.addWidget(b)
            self._seg[p] = b
        seg.addStretch(1)
        lay.addLayout(seg)
        self.lbl_proto = QLabel("")
        self.lbl_proto.setObjectName("Hint")
        self.lbl_proto.setWordWrap(True)
        lay.addWidget(self.lbl_proto)

        # 表单卡片
        card = QWidget()
        card.setObjectName("Card")
        self.form = QFormLayout(card)
        form = self.form
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def edit(placeholder="", password=False, height=30):
            e = QLineEdit()
            if password:
                e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setPlaceholderText(placeholder)
            e.setMinimumHeight(height)
            return e

        self.ed_name = edit("显示名称，如「软路由」；留空则用主机名")
        self.ed_host = edit("IP 或域名")
        self.ed_port = QLineEdit()
        self.ed_port.setValidator(QIntValidator(1, 65535, self))
        self.ed_port.setFixedWidth(110)
        host_row = QHBoxLayout()
        host_row.setSpacing(8)
        host_row.addWidget(self.ed_host, 1)
        host_row.addWidget(QLabel("端口"))
        host_row.addWidget(self.ed_port)

        self.lbl_user = QLabel("用户名")
        self.ed_user = edit()
        self.lbl_pw = QLabel("密码")
        self.ed_password = edit("留空 = 已保存的密码不变", password=True)
        self.chk_save_pw = QCheckBox("记住密码")

        self.lbl_auth = QLabel("认证方式")
        self.cb_auth = QComboBox()
        self.cb_auth.addItems(["密码", "私钥文件"])
        self.cb_auth.currentIndexChanged.connect(self._update_rows)
        self.lbl_key = QLabel("私钥文件")
        self.ed_key = edit(r"如 C:\Users\you\.ssh\id_rsa")
        self.btn_browse = QPushButton("浏览…")
        self.btn_browse.clicked.connect(
            lambda: self._browse(self.ed_key, "选择私钥文件", "所有文件 (*.*);;密钥 (*.pem *.key *.rsa)"))
        self._key_row = QHBoxLayout()
        self._key_row.setSpacing(6)
        self._key_row.addWidget(self.ed_key, 1)
        self._key_row.addWidget(self.btn_browse)
        self.lbl_kp = QLabel("密钥口令")
        self.ed_key_pass = edit("私钥没有口令就留空", password=True)
        self.chk_save_kp = QCheckBox("记住密钥口令")
        # 同 MobaXterm 的 SSH 设置「Compression」：压缩 SSH 通道里传的数据，慢速连接 / 广域网有用
        self.chk_compress = QCheckBox("压缩（慢速连接 / 广域网时开启）")
        self.chk_compress.setToolTip(
            "压缩 SSH 通道里传输的数据，网速慢时能快一些；服务器不支持压缩就自动不压")

        self.lbl_echo = QLabel("本地回显")
        self.cb_echo = QComboBox()
        for _k, text in _ECHO_MODES:
            self.cb_echo.addItem(text)
        self.cb_echo.setCurrentIndex(0)

        self.lbl_net = QLabel("连接方式")
        self.chk_pasv = QCheckBox("被动模式")
        self.chk_pasv.setChecked(True)
        self.chk_tls = QCheckBox("FTPS（TLS 加密，不校验证书）")
        self._net_row = QHBoxLayout()
        self._net_row.setSpacing(18)
        self._net_row.addWidget(self.chk_pasv)
        self._net_row.addWidget(self.chk_tls)
        self._net_row.addStretch(1)
        self.lbl_enc = QLabel("服务器编码")
        self.cb_enc = QComboBox()
        self.cb_enc.addItems(_ENCODINGS)
        self.cb_enc.setCurrentText("utf-8")
        self.cb_enc.setEditable(True)

        self.lbl_dir = QLabel("保存目录")
        self.ed_dir = edit(r"留空 = 软件目录下的 downloads")
        self.btn_dir = QPushButton("浏览…")
        self.btn_dir.clicked.connect(
            lambda: self._browse(self.ed_dir, "选择 TFTP 下载的保存目录", "", directory=True))
        self._dir_row = QHBoxLayout()
        self._dir_row.setSpacing(6)
        self._dir_row.addWidget(self.ed_dir, 1)
        self._dir_row.addWidget(self.btn_dir)

        # 串口：口名下拉（列出本机的串口，也可以直接填）+ 刷新按钮
        self.lbl_host = QLabel("主机")
        self.lbl_sport = QLabel("串口")
        self.cb_sport = QComboBox()
        self.cb_sport.setEditable(True)
        self.cb_sport.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.cb_sport.lineEdit().setPlaceholderText("选一个串口，或直接填 COM 口名")
        self.cb_sport.setMinimumHeight(30)
        self.btn_sport = QToolButton()
        self.btn_sport.setObjectName("Flat")
        self.btn_sport.setToolTip("重新找本机的串口（刚插上的设备点这里）")
        self.btn_sport.setIcon(icons.icon("refresh", theme.U("text2"), 16))
        self.btn_sport.clicked.connect(self._refresh_ports)
        self._sport_row = QHBoxLayout()
        self._sport_row.setSpacing(6)
        self._sport_row.addWidget(self.cb_sport, 1)
        self._sport_row.addWidget(self.btn_sport)
        self.lbl_baud = QLabel("波特率")
        self.cb_baud = QComboBox()
        self.cb_baud.addItems([str(b) for b in protocols.BAUD_RATES])
        self.cb_baud.setEditable(True)
        self.cb_baud.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.cb_baud.lineEdit().setValidator(QIntValidator(50, 4000000, self))
        self.cb_baud.setFixedWidth(130)
        # 数据位 / 停止位 / 校验位 / 流控排在同一行，对话框不至于被串口撑得很长
        self.lbl_bits = QLabel("数据位")
        self.cb_bits = QComboBox()
        self.cb_bits.addItems(["8", "7", "6", "5"])
        self.lbl_stop = QLabel("停止位")
        self.cb_stop = QComboBox()
        self.cb_stop.addItems(["1", "1.5", "2"])
        self.lbl_par = QLabel("校验位")
        self.cb_par = QComboBox()
        for k, text in _PARITY:
            self.cb_par.addItem(text, k)
        self.lbl_flow = QLabel("流控")
        self.cb_flow = QComboBox()
        for k, text in _FLOW:
            self.cb_flow.addItem(text, k)
        self._frame_row = QHBoxLayout()
        self._frame_row.setSpacing(8)
        for lbl, cb in ((self.lbl_bits, self.cb_bits), (self.lbl_stop, self.cb_stop),
                        (self.lbl_par, self.cb_par), (self.lbl_flow, self.cb_flow)):
            self._frame_row.addWidget(lbl)
            self._frame_row.addWidget(cb)
        self._frame_row.addStretch(1)
        self.chk_crlf = QCheckBox("每行 LF 自动补回车（设备只发 \\n 时，输出才不会变成楼梯）")
        self._frame_lbl = QLabel("帧格式")

        form.addRow("名称", self.ed_name)
        form.addRow(self.lbl_host, host_row)
        form.addRow(self.lbl_user, self.ed_user)
        form.addRow(self.lbl_auth, self.cb_auth)
        form.addRow(self.lbl_pw, self.ed_password)
        form.addRow("", self.chk_save_pw)
        form.addRow(self.lbl_key, self._key_row)
        form.addRow(self.lbl_kp, self.ed_key_pass)
        form.addRow("", self.chk_save_kp)
        form.addRow("", self.chk_compress)
        form.addRow(self.lbl_echo, self.cb_echo)
        form.addRow(self.lbl_net, self._net_row)
        form.addRow(self.lbl_enc, self.cb_enc)
        form.addRow(self.lbl_dir, self._dir_row)
        form.addRow(self.lbl_sport, self._sport_row)
        form.addRow(self.lbl_baud, self.cb_baud)
        form.addRow(self._frame_lbl, self._frame_row)
        form.addRow("", self.chk_crlf)
        lay.addWidget(card)

        self.lbl_note = QLabel("")
        self.lbl_note.setObjectName("Hint")
        self.lbl_note.setWordWrap(True)
        self.lbl_note.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(self.lbl_note)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("保存" if editing else "保存并连接")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._load(rec)
        self.set_protocol(self._proto)
        if editing:
            self.ed_name.setFocus()
        else:
            self.ed_host.setFocus()

    # ---------- 字段 ----------
    def _load(self, rec):
        proto = protocols.of(rec)
        self.ed_name.setText(rec.get("name", ""))
        self.ed_host.setText(rec.get("host", ""))
        self.ed_port.setText(str(rec.get("port") or protocols.default_port(proto)))
        self.ed_user.setText(rec.get("username") or protocols.default_user(proto))
        self.cb_auth.setCurrentIndex(0 if rec.get("auth", "password") == "password" else 1)
        self.chk_save_pw.setChecked(bool(rec.get("save_password")))
        self.ed_key.setText(rec.get("key_path", ""))
        self.chk_save_kp.setChecked(bool(rec.get("save_key_pass")))
        modes = [k for k, _t in _ECHO_MODES]
        echo = rec.get("telnet_echo") or "auto"
        self.cb_echo.setCurrentIndex(modes.index(echo) if echo in modes else 0)
        self.chk_pasv.setChecked(rec.get("ftp_passive", True) is not False)
        self.chk_tls.setChecked(bool(rec.get("ftp_tls")))
        enc = rec.get("ftp_encoding") or "utf-8"
        if self.cb_enc.findText(enc) < 0:
            self.cb_enc.addItem(enc)
        self.cb_enc.setCurrentText(enc)
        self.ed_dir.setText(rec.get("tftp_dir", ""))
        self.chk_compress.setChecked(bool(rec.get("ssh_compress")))
        cfg = protocols.serial_config(rec)
        self.cb_sport.setCurrentText(rec.get("host", ""))
        self._set_baud(cfg["baud"])
        self.cb_bits.setCurrentText(str(cfg["bytes"]))
        self.cb_stop.setCurrentText(("%g" % cfg["stopbits"]))
        self.cb_par.setCurrentIndex(max(0, [k for k, _t in _PARITY].index(cfg["parity"])))
        self.cb_flow.setCurrentIndex(max(0, [k for k, _t in _FLOW].index(cfg["flow"])))
        self.chk_crlf.setChecked(cfg["crlf"])
        if not rec.get("name") and rec.get("host"):
            self.ed_name.setText(rec["host"])

    def _set_baud(self, baud):
        text = str(int(baud))
        if self.cb_baud.findText(text) < 0:
            self.cb_baud.addItem(text)
        self.cb_baud.setCurrentText(text)

    def _refresh_ports(self):
        """重新列一遍本机的串口（MobaXterm 的写法：COM3 (设备描述)），已经填着的口名不丢。"""
        cur = self.cb_sport.currentText().strip()
        self.cb_sport.clear()
        for dev, desc in available_ports():
            self.cb_sport.addItem("%s (%s)" % (dev, desc) if desc and desc != dev else dev, dev)
        if cur:
            self.cb_sport.setCurrentText(cur)

    def _browse(self, target, title, filter_, directory=False):
        if directory:
            d = QFileDialog.getExistingDirectory(self, title)
            if d:
                target.setText(d)
            return
        f, _ = QFileDialog.getOpenFileName(self, title, "", filter_)
        if f:
            target.setText(f)

    def set_protocol(self, p):
        old = self._proto
        self._proto = p
        for k, b in self._seg.items():
            b.setChecked(k == p)
        # 端口：还是上一个协议的默认端口，就跟着换成新协议的
        if self.ed_port.text().strip() == str(protocols.default_port(old)):
            self.ed_port.setText(str(protocols.default_port(p)))
        # 用户名：空着、或者还是上一个协议的默认值，就换成新协议的默认值
        #（Telnet 没有默认值：空 = 不自动登录）
        if self.ed_user.text().strip() in ("", protocols.default_user(old)):
            self.ed_user.setText(protocols.default_user(p))
        if p == "serial":
            # 串口的「端口」位是波特率：跟端口框保持一致；顺便把本机的串口列一遍
            self._set_baud(self.ed_port.text().strip() or protocols.default_port(p))
            self._refresh_ports()
        self._update_rows()

    def _vis(self, *args):
        on = bool(args[-1])
        for w in args[:-1]:
            self.form.setRowVisible(w, on)
            if isinstance(w, QWidget):
                w.setVisible(on)

    def _update_rows(self, *_):
        p = self._proto
        ssh, telnet, ftp, tftp, se = (p == "ssh", p == "telnet", p == "ftp", p == "tftp",
                                      p == "serial")
        key_auth = ssh and self.cb_auth.currentIndex() == 1
        self._vis(self.lbl_auth, self.cb_auth, ssh)
        self._vis(self.chk_compress, ssh)
        self._vis(self.lbl_key, self._key_row, self.lbl_kp, self.ed_key_pass,
                  self.chk_save_kp, key_auth)
        self._vis(self.lbl_host, not se)      # 串口没有主机：那一行换成「串口」
        self._vis(self.lbl_sport, self._sport_row, self.lbl_baud, self.cb_baud,
                  self._frame_lbl, self._frame_row, self.chk_crlf, se)
        self._vis(self.lbl_user, self.ed_user, not tftp and not se)
        self._vis(self.lbl_pw, self.ed_password, self.chk_save_pw,
                  not tftp and not se and not key_auth)
        self._vis(self.lbl_echo, self.cb_echo, telnet)
        self._vis(self.lbl_net, self._net_row, ftp)
        self._vis(self.lbl_enc, self.cb_enc, ftp)
        self._vis(self.lbl_dir, self._dir_row, tftp)
        if telnet:                      # 标签保持简短，说明放进占位文字
            self.ed_user.setPlaceholderText("可选：填了，出现登录提示时自动输入")
            self.ed_password.setPlaceholderText("可选：自动登录用；留空 = 已保存的密码不变")
        else:
            self.ed_user.setPlaceholderText("")
            self.ed_password.setPlaceholderText("留空 = 已保存的密码不变")
        self.lbl_proto.setText(protocols.INFO[p]["desc"])
        self.lbl_note.setText(_NOTES[p])
        for k, b in self._seg.items():                              # 选中的按钮图标用白色
            b.setIcon(icons.icon(protocols.protocol_glyph(k),
                                 theme.U("accent_text") if k == p else theme.U("text2"), 16))
        if self.isVisible():
            self.adjustSize()

    def _accept(self):
        if self._proto == "serial":
            # 串口：口名不能空，波特率要是数字
            if not self.serial_port_name():
                self.cb_sport.setFocus()
                return
            if not self.cb_baud.currentText().strip().isdigit():
                self.cb_baud.setFocus()
                return
        elif not self.ed_host.text().strip():
            self.ed_host.setFocus()
            return
        try:
            port = int(self.ed_port.text().strip())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            if self._proto != "serial":     # 别的协议才检查端口；串口这里框里是波特率
                self.ed_port.setFocus()
                return
        self.accept()

    def serial_port_name(self) -> str:
        """选的是列表里的项就取它的口名，自己填的就取填的文字。"""
        cb = self.cb_sport
        if cb.currentIndex() >= 0 and cb.itemText(cb.currentIndex()) == cb.currentText():
            return str(cb.currentData())
        return cb.currentText().strip()

    def result_record(self):
        """返回 (持久化记录 dict, 运行时口令字典)。运行时口令不落盘。"""
        p = self._proto
        user = self.ed_user.text().strip()
        rec = {
            "id": self._rec_id,
            "protocol": p,
            "name": self.ed_name.text().strip() or self.ed_host.text().strip(),
            "host": self.ed_host.text().strip(),
            "port": int(self.ed_port.text().strip() or protocols.default_port(p)),
            "username": user,
            "auth": "password",
            "key_path": "",
            "save_password": False,
            "save_key_pass": False,
        }
        runtime = {"password": "", "key_passphrase": ""}
        if p == "serial":
            # 串口记录：host 是口名，port 是波特率（地址写出来就是 serial://COM3:115200）
            sport = self.serial_port_name()
            rec.update(username="", host=sport, port=int(self.cb_baud.currentText()),
                       name=self.ed_name.text().strip() or sport,
                       serial_databits=int(self.cb_bits.currentText()),
                       serial_stopbits=float(self.cb_stop.currentText()),
                       serial_parity=_PARITY[self.cb_par.currentIndex()][0],
                       serial_flow=_FLOW[self.cb_flow.currentIndex()][0],
                       serial_crlf=self.chk_crlf.isChecked())
            if "serial_echo" in self._orig:     # 本地回显是右键菜单里改的，编辑会话时原样留着
                rec["serial_echo"] = self._orig["serial_echo"]
            return rec, runtime
        if p == "tftp":
            rec["username"] = ""
            rec["tftp_dir"] = self.ed_dir.text().strip()
        elif p == "telnet":
            rec["telnet_echo"] = _ECHO_MODES[self.cb_echo.currentIndex()][0]
            rec["save_password"] = self.chk_save_pw.isChecked()
        elif p == "ftp":
            rec["username"] = user or "anonymous"
            rec["save_password"] = self.chk_save_pw.isChecked()
            rec["ftp_passive"] = self.chk_pasv.isChecked()
            rec["ftp_tls"] = self.chk_tls.isChecked()
            rec["ftp_encoding"] = (self.cb_enc.currentText().strip().lower() or "utf-8")
        else:
            key = self.cb_auth.currentIndex() == 1
            rec["username"] = user or "root"
            rec["auth"] = "key" if key else "password"
            rec["key_path"] = self.ed_key.text().strip() if key else ""
            rec["save_password"] = (not key) and self.chk_save_pw.isChecked()
            rec["save_key_pass"] = key and self.chk_save_kp.isChecked()
            rec["ssh_compress"] = self.chk_compress.isChecked()
            if key:
                kp = self.ed_key_pass.text()
                runtime["key_passphrase"] = kp
                if rec["save_key_pass"] and kp:
                    rec["key_pass_enc"] = protect_str(kp)
        if p != "tftp" and rec["auth"] == "password":
            pw = self.ed_password.text()
            runtime["password"] = pw
            if rec["save_password"] and pw:
                rec["password_enc"] = protect_str(pw)
        return rec, runtime
