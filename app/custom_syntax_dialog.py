# -*- coding: utf-8 -*-
"""自定义关键字编辑对话框：表格维护关键字 / 颜色 / 匹配方式 / 粗体 / 下划线，
下方用真实的着色引擎实时预览，确定后写入 config/syntax_custom.json 并立即生效。"""
import json
import re

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMenu, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from . import icons
from . import syntax
from . import syntax_custom
from . import theme

_COLS = ("关键字 / 正则", "颜色", "匹配方式", "粗体", "下划线")
# 示例文本要把三条示例规则（timeout 黄 / killed 红 / retry 青）都点亮
_SAMPLE = "request timeout, will retry in 5s … the worker was killed by OOM"


def _contrast(color: QColor) -> str:
    y = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return "#ffffff" if y < 140 else "#111111"


def _color_label(color: str) -> str:
    for key, label in syntax_custom.PALETTE:
        if key == color:
            return label
    return color


class _Preview(QWidget):
    """一行示例文本，按当前规则着色（用的就是终端那套着色引擎）。"""

    def __init__(self, family, pt, parent=None):
        super().__init__(parent)
        self._text = ""
        self._marks = ()
        self._definition = None
        self._font = QFont(family or "Consolas")
        self._font.setPointSize(int(pt or 11))
        self._bold = QFont(self._font)
        self._bold.setBold(True)
        self.setMinimumHeight(58)

    def set_definition(self, definition):
        self._definition = definition
        self._refresh()

    def set_text(self, text):
        self._text = text
        self._refresh()

    def _refresh(self):
        self._marks = self._definition.scan(self._text) if self._definition is not None else ()
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.TERM_BG()))
        p.setPen(QColor(theme.U("border")))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        fm = QFontMetricsF(self._font)
        text = self._text
        base_y = (self.height() + fm.ascent() - fm.descent()) / 2.0
        x = 16.0
        pos = 0
        marks = list(self._marks) + [(len(text), len(text), None, 0)]
        for s, e, color, flags in marks:
            if s > pos:                                   # 命中之间的普通文字
                seg = text[pos:s]
                p.setFont(self._font)
                p.setPen(QColor(theme.TERM_FG()))
                p.drawText(QRectF(x, 0, 10000.0, self.height()),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, seg)
                x += fm.horizontalAdvance(seg)
            if color is None:
                break
            seg = text[s:e]
            p.setFont(self._bold if flags & 2 else self._font)
            p.setPen(QColor(theme.syntax_name(color)))
            p.drawText(QRectF(x, 0, 10000.0, self.height()),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, seg)
            if flags & 1:
                # PySide6 6.12 里 drawLine(QRectF) 调不通，用两点式
                p.drawLine(QPointF(x, base_y + 2.0), QPointF(x + fm.horizontalAdvance(seg), base_y + 2.0))
            x += fm.horizontalAdvance(seg)
            pos = e


class CustomSyntaxDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("自定义关键字")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumSize(780, 600)
        self.settings = settings
        cfg = syntax_custom.load()
        self._base = cfg.get("base") or "off"
        self._rules = [dict(r) for r in cfg.get("rules") or []]

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("叠加到"))
        self.cmb_base = QComboBox()
        self.cmb_base.addItem("不叠加（只用下面的关键字）", "off")
        for key, title, _desc in syntax.ORDER:
            if key not in ("off", "custom"):
                self.cmb_base.addItem("内置「%s」之上" % title, key)
        idx = self.cmb_base.findData(self._base)
        self.cmb_base.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_base.setMinimumWidth(230)
        top.addWidget(self.cmb_base)
        self.b_view_base = QPushButton(" 查看规则…")
        self.b_view_base.setIcon(icons.icon("eye", theme.U("text2"), 16))
        self.b_view_base.setToolTip("查看所选内置配置（及各套语法高亮配置）的详细规则")
        self.b_view_base.clicked.connect(self._view_base)
        top.addWidget(self.b_view_base)
        self.chk_ci = QCheckBox("不区分大小写")
        self.chk_ci.setChecked(bool(cfg.get("ci", True)))
        top.addWidget(self.chk_ci)
        top.addStretch(1)
        lay.addLayout(top)

        hint = QLabel("每行一条规则。「整词」只匹配独立出现的词（可以写多个词，词之间空格数不限）；"
                      "「子串」出现在哪都算；「正则」按 Python 正则表达式匹配。"
                      "自定义规则优先于内置定义。")
        hint.setWordWrap(True)
        hint.setTextFormat(Qt.TextFormat.PlainText)
        hint.setStyleSheet("color:%s;" % theme.U("text2"))
        lay.addWidget(hint)

        mid = QHBoxLayout()
        mid.setSpacing(10)
        self.table = QTableWidget(0, len(_COLS))
        self.table.setHorizontalHeaderLabels(_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 96)
        self.table.setColumnWidth(2, 100)
        self.table.setColumnWidth(3, 56)
        self.table.setColumnWidth(4, 64)
        self.table.itemChanged.connect(self._on_item_changed)
        mid.addWidget(self.table, 1)

        side = QVBoxLayout()
        side.setSpacing(6)
        self.b_add = self._btn("plus", "添加", self._add)
        self.b_del = self._btn("trash", "删除", self._delete)
        self.b_up = self._btn("chevron-up", "上移", lambda: self._move(-1))
        self.b_down = self._btn("chevron-down", "下移", lambda: self._move(1))
        side.addWidget(self.b_add)
        side.addWidget(self.b_del)
        side.addWidget(self.b_up)
        side.addWidget(self.b_down)
        side.addSpacing(10)
        self.b_import = self._btn("download", "导入…", self._import)
        self.b_export = self._btn("upload", "导出…", self._export)
        side.addWidget(self.b_import)
        side.addWidget(self.b_export)
        side.addStretch(1)
        mid.addLayout(side)
        lay.addLayout(mid, 1)

        prow = QHBoxLayout()
        prow.setSpacing(8)
        prow.addWidget(QLabel("预览文本"))
        self.ed_sample = QLineEdit(_SAMPLE)
        prow.addWidget(self.ed_sample, 1)
        lay.addLayout(prow)
        self.preview = _Preview(settings.get("font_family"), settings.get("font_pt"))
        lay.addWidget(self.preview)

        self.lbl_msg = QLabel("")
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(self.lbl_msg)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("确定并启用")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.b_reset = QPushButton("恢复示例")
        self.b_reset.clicked.connect(self._reset)
        row = QHBoxLayout()
        row.addWidget(self.b_reset)
        row.addStretch(1)
        row.addWidget(bb)
        lay.addLayout(row)

        self.ed_sample.textChanged.connect(self.preview.set_text)
        self.cmb_base.currentIndexChanged.connect(self._changed)
        self.chk_ci.toggled.connect(self._changed)
        self._rebuild()

    # ---------- 构建 ----------
    def _btn(self, icon, text, slot):
        b = QPushButton(" " + text)
        b.setIcon(icons.icon(icon, theme.U("text2"), 16))
        b.clicked.connect(slot)
        return b

    def _rebuild(self):
        t = self.table
        t.blockSignals(True)
        t.setRowCount(0)
        t.setRowCount(len(self._rules))
        for r, rule in enumerate(self._rules):
            it = QTableWidgetItem(rule.get("text") or "")
            t.setItem(r, 0, it)
            t.setCellWidget(r, 1, self._color_button(r))
            cmb = QComboBox()
            for kind, label in syntax_custom.KINDS:
                cmb.addItem(label, kind)
            cmb.setCurrentIndex(max(0, cmb.findData(rule.get("match") or "word")))
            cmb.currentIndexChanged.connect(lambda _i, r=r: self._set_kind(r))
            t.setCellWidget(r, 2, cmb)
            for col, key in ((3, "bold"), (4, "underline")):
                it = QTableWidgetItem("")
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if rule.get(key)
                                 else Qt.CheckState.Unchecked)
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                t.setItem(r, col, it)
        t.blockSignals(False)
        self.preview.set_text(self.ed_sample.text())
        self._changed()

    def _color_button(self, r):
        color = self._rules[r].get("color") or "red"
        b = QPushButton(_color_label(color))
        b.setToolTip("点击选颜色：自带配色直接选，末尾还有「自定义颜色…」")
        self._paint_color_button(b, color)
        b.clicked.connect(lambda _c=False, r=r: self._show_color_menu(r))
        return b

    @staticmethod
    def _paint_color_button(b, color):
        qc = QColor(theme.syntax_name(color))
        b.setStyleSheet("background:%s; color:%s; border:1px solid %s; border-radius:4px;"
                        " padding:2px 6px; font-weight:bold;"
                        % (qc.name(), _contrast(qc), theme.U("border")))

    # ---------- 编辑 ----------
    def _add(self):
        self._rules.append({"text": "", "color": "red", "match": "word"})
        self._rebuild()
        r = len(self._rules) - 1
        self.table.selectRow(r)
        self.table.editItem(self.table.item(r, 0))

    def _delete(self):
        r = self.table.currentRow()
        if 0 <= r < len(self._rules):
            self._rules.pop(r)
            self._rebuild()

    def _move(self, d):
        r = self.table.currentRow()
        n = r + d
        if 0 <= r < len(self._rules) and 0 <= n < len(self._rules):
            self._rules[r], self._rules[n] = self._rules[n], self._rules[r]
            self._rebuild()
            self.table.selectRow(n)

    def _on_item_changed(self, item):
        r, c = item.row(), item.column()
        if r >= len(self._rules):
            return
        if c == 0:
            self._rules[r]["text"] = item.text()
        elif c == 3:
            self._rules[r]["bold"] = item.checkState() == Qt.CheckState.Checked
        elif c == 4:
            self._rules[r]["underline"] = item.checkState() == Qt.CheckState.Checked
        else:
            return
        self._changed()

    def _set_kind(self, r):
        if r < len(self._rules):
            self._rules[r]["match"] = self.table.cellWidget(r, 2).currentData()
            self._changed()

    # ---------- 颜色 ----------
    def _color_items(self):
        """点颜色按钮弹出的色板：自带的配色全列上（跟主题深浅走的名字槽 + 固定色）。"""
        return list(syntax_custom.PALETTE)

    def _show_color_menu(self, r):
        m = QMenu(self)
        for key, label in self._color_items():
            pm = QPixmap(14, 14)
            pm.fill(QColor(theme.syntax_name(key)))
            a = m.addAction(QIcon(pm), label)
            a.triggered.connect(lambda _c=False, k=key: self._set_color(r, k))
        m.addSeparator()
        a_c = m.addAction(icons.icon("edit", theme.U("text2"), 16), "自定义颜色…")
        a_c.triggered.connect(lambda _c=False: self._pick_custom_color(r))
        btn = self.table.cellWidget(r, 1)
        m.exec(btn.mapToGlobal(QPoint(0, btn.height())))

    def _set_color(self, r, name):
        if not (0 <= r < len(self._rules)):
            return
        self._rules[r]["color"] = name
        b = self.table.cellWidget(r, 1)
        b.setText(_color_label(name))
        self._paint_color_button(b, name)
        self._changed()

    def _pick_custom_color(self, r):
        cur = self._rules[r].get("color") or "red"
        for i, (key, _label) in enumerate(syntax_custom.PALETTE[:16]):
            QColorDialog.setCustomColor(i, QColor(theme.syntax_name(key)))
        col = QColorDialog.getColor(QColor(theme.syntax_name(cur)), self, "关键字颜色")
        if not col.isValid():
            return
        name = col.name().lower()
        for key, _label in syntax_custom.PALETTE:
            if key.startswith("#") and key.lower() == name:
                name = key
        self._set_color(r, name)

    def _import(self):
        path, _f = QFileDialog.getOpenFileName(self, "导入关键字", "", "关键字规则 (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            self.lbl_msg.setText("导入失败：%s" % e)
            return
        rules = data.get("rules") if isinstance(data, dict) else data
        if not isinstance(rules, list):
            self.lbl_msg.setText("导入失败：文件里没有 rules 列表")
            return
        for r in rules:
            if isinstance(r, dict) and str(r.get("text") or "").strip():
                self._rules.append({
                    "text": str(r["text"]), "color": str(r.get("color") or "red"),
                    "match": r.get("match") or "word", "bold": bool(r.get("bold")),
                    "underline": bool(r.get("underline")),
                })
        self._rebuild()

    def _export(self):
        path, _f = QFileDialog.getSaveFileName(self, "导出关键字", "keywords.json",
                                               "关键字规则 (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._collect(), f, ensure_ascii=False, indent=2)
        except OSError as e:
            self.lbl_msg.setText("导出失败：%s" % e)

    def _reset(self):
        self._rules = [dict(r) for r in syntax_custom.DEFAULT["rules"]]
        self.cmb_base.setCurrentIndex(self.cmb_base.findData(syntax_custom.DEFAULT["base"]))
        self._rebuild()

    def _view_base(self):
        from .syntax_detail_dialog import SyntaxDetailDialog
        key = self.cmb_base.currentData()
        if not key or key == "off":
            key = "keywords"
        SyntaxDetailDialog(self.settings, key, self, allow_edit=False).exec()

    # ---------- 校验 / 预览 ----------
    def _collect(self):
        return {"base": self.cmb_base.currentData() or "off",
                "ci": self.chk_ci.isChecked(),
                "rules": [dict(r) for r in self._rules if str(r.get("text") or "").strip()]}

    def _changed(self, *_):
        cfg = self._collect()
        bad = ""
        for i, rule in enumerate(cfg["rules"]):
            try:
                syntax_custom.compile_rule(rule, cfg["ci"])
            except re.error as e:
                bad = "第 %d 行的正则有误：%s" % (i + 1, e)
                break
            except ValueError as e:
                bad = "第 %d 行：%s" % (i + 1, e)
                break
        self.lbl_msg.setText(bad)
        self.lbl_msg.setStyleSheet("color:%s;" % theme.U("led_red"))
        if not bad:
            self.preview.set_definition(syntax_custom.build(cfg))

    def accept(self):
        if self.lbl_msg.text():
            return                      # 有错不许关：先把报错的那行改对
        syntax_custom.save(self._collect())
        syntax.refresh_custom()
        super().accept()
