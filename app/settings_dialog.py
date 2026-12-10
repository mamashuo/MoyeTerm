# -*- coding: utf-8 -*-
"""设置对话框：主题 / 终端字体（带预览）/ 语法高亮定义（含自定义关键字）/ 输入法开关。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFontComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QSpinBox, QPushButton, QVBoxLayout)

from . import icons
from . import syntax
from . import theme

_THEME_LABELS = [("auto", "跟随系统（随 Windows 深浅色自动切换）"),
                 ("light", "浅色 · 白天"), ("dark", "夜间 · 深色")]
_SAMPLE = "ls -la /etc | grep -c root\necho \"$HOME\"  # 注释"


def _plain(lbl):
    """说明文字一律按纯文本显示：带 <、& 的内容不会被当成富文本。"""
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    return lbl


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None, on_edit_keywords=None, on_view_syntax=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumWidth(600)
        self.settings = settings
        self._on_edit_keywords = on_edit_keywords
        self._on_view_syntax = on_view_syntax

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(14)

        # ---- 外观 ----
        box1 = QGroupBox("外观")
        form = QFormLayout(box1)
        form.setContentsMargins(16, 14, 16, 12)
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.cmb_theme = QComboBox()
        for _val, label in _THEME_LABELS:
            self.cmb_theme.addItem(label)
        cur = settings.get("theme") or "auto"
        self.cmb_theme.setCurrentIndex(
            next((i for i, (v, _l) in enumerate(_THEME_LABELS) if v == cur), 0))
        self.cmb_theme.setMinimumHeight(30)
        form.addRow("界面主题", self.cmb_theme)

        # 字体和字号并排一行：左边下拉选字族，右边数字框加减字号
        self.fcb_font = QFontComboBox()
        self.fcb_font.setFontFilters(QFontComboBox.FontFilter.MonospacedFonts)
        self.fcb_font.setCurrentFont(QFont(settings.get("font_family") or "Consolas"))
        self.fcb_font.setMinimumHeight(30)
        self.fcb_font.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.spn_pt = QSpinBox()
        self.spn_pt.setRange(6, 32)
        self.spn_pt.setValue(int(settings.get("font_pt") or 11))
        self.spn_pt.setSuffix(" pt")
        self.spn_pt.setMinimumHeight(30)
        self.spn_pt.setFixedWidth(92)
        self.spn_pt.setButtonSymbols(QSpinBox.ButtonSymbols.UpDownArrows)
        self.spn_pt.setToolTip("字号 6 ~ 32，右边的 ▲▼ 加减")
        frow = QHBoxLayout()
        frow.setSpacing(8)
        frow.addWidget(self.fcb_font, 1)
        frow.addWidget(self.spn_pt)
        form.addRow("终端字体", frow)
        self.lbl_preview = QLabel(_SAMPLE)
        self.lbl_preview.setMinimumHeight(62)
        form.addRow("预览", self.lbl_preview)
        self.fcb_font.currentFontChanged.connect(lambda _f: self._update_preview())
        self.spn_pt.valueChanged.connect(lambda _v: self._update_preview())
        lay.addWidget(box1)

        # ---- 终端 ----
        box2 = QGroupBox("终端")
        form2 = QFormLayout(box2)
        form2.setContentsMargins(16, 14, 16, 12)
        form2.setSpacing(8)
        form2.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form2.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.cmb_syntax = QComboBox()
        for key, title, _desc in syntax.ORDER:
            self.cmb_syntax.addItem(title, key)
        cur_syn = settings.get("syntax") or syntax.DEFAULT
        self.cmb_syntax.setCurrentIndex(self._syn_index(cur_syn))
        self.cmb_syntax.setMinimumHeight(30)
        self.b_syn_detail = QPushButton(" 查看详情…")
        self.b_syn_detail.setIcon(icons.icon("eye", theme.U("text2"), 16))
        self.b_syn_detail.setToolTip("查看每套语法高亮配置的全部关键字、短语和正则规则，并支持实时预览")
        self.b_syn_detail.clicked.connect(self._view_syntax)
        self.b_keywords = QPushButton(" 编辑关键字…")
        self.b_keywords.setIcon(icons.icon("edit", theme.U("text2"), 16))
        self.b_keywords.setToolTip("自定义关键字和颜色（选「自定义关键字」时生效，也可以叠加在内置定义上）")
        self.b_keywords.clicked.connect(self._edit_keywords)
        srow = QHBoxLayout()
        srow.setSpacing(8)
        srow.addWidget(self.cmb_syntax, 1)
        srow.addWidget(self.b_syn_detail)
        srow.addWidget(self.b_keywords)
        form2.addRow("语法高亮", srow)
        self.lbl_syn_desc = QLabel("")
        self.lbl_syn_desc.setWordWrap(True)
        self.lbl_syn_desc.setStyleSheet("color:%s;" % theme.U("text2"))
        form2.addRow("", self.lbl_syn_desc)
        self.cmb_syntax.currentIndexChanged.connect(self._update_syn_desc)

        self.chk_ime = QCheckBox("使用输入法（中文输入）")
        self.chk_ime.setChecked(bool(settings.get("ime")))
        self.chk_ime.setToolTip(
            "关掉后按键不经过输入法直接发出（系统输入法停在中文模式时敲字母照样直出）。\n"
            "随时可以在终端里按 Ctrl+Shift+I 切换。")
        form2.addRow("", self.chk_ime)
        lay.addWidget(box2)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._update_preview()
        self._update_syn_desc()

    def _syn_index(self, key):
        """下拉里选哪一项。旧配置存着已下线的 key（如 perl）时回落到默认定义，
        与终端 set_syntax 的处理一致——不能落到第 0 项「关闭」，那会和实际着色不符。"""
        idx = self.cmb_syntax.findData(key)
        if idx < 0:
            idx = self.cmb_syntax.findData(syntax.DEFAULT)
        return max(0, idx)

    def _view_syntax(self):
        key = self.cmb_syntax.currentData()
        if self._on_view_syntax is not None:
            self._on_view_syntax(key)
        else:
            from .syntax_detail_dialog import SyntaxDetailDialog
            SyntaxDetailDialog(self.settings, key, self,
                               on_edit_custom=self._on_edit_keywords).exec()
        self._reload_syntax()

    def _edit_keywords(self):
        self.cmb_syntax.setCurrentIndex(self.cmb_syntax.findData("custom"))
        if self._on_edit_keywords is not None:
            self._on_edit_keywords()
            self._reload_syntax()

    def _reload_syntax(self):
        """关键字编辑对话框关掉后刷新下拉里的说明（规则条数、叠加对象可能变了）。"""
        syntax.refresh_custom()
        cur = self.cmb_syntax.currentData()
        self.cmb_syntax.blockSignals(True)
        self.cmb_syntax.clear()
        for key, title, _desc in syntax.ORDER:
            self.cmb_syntax.addItem(title, key)
        self.cmb_syntax.setCurrentIndex(self._syn_index(cur))
        self.cmb_syntax.blockSignals(False)
        self._update_syn_desc()

    def _update_preview(self):
        fam = self.fcb_font.currentFont().family()
        self.lbl_preview.setStyleSheet(
            "font-family:'%s'; font-size:%dpt; color:%s; background:%s;"
            "border:1px solid %s; border-radius:5px; padding:8px 10px;"
            % (fam, self.spn_pt.value(), theme.TERM_FG(), theme.TERM_BG(),
               theme.U("border")))

    def _update_syn_desc(self, *_):
        d = syntax.get(self.cmb_syntax.currentData())
        _plain(self.lbl_syn_desc).setText(
            d.desc if d is not None else "不着色，终端按远端原样显示")

    def result_values(self):
        return {
            "theme": _THEME_LABELS[self.cmb_theme.currentIndex()][0],
            "font_family": self.fcb_font.currentFont().family(),
            "font_pt": int(self.spn_pt.value()),
            "syntax": self.cmb_syntax.currentData(),
            "ime": self.chk_ime.isChecked(),
        }
