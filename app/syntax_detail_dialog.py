# -*- coding: utf-8 -*-
"""语法高亮规则详情对话框：展示每套配置（含自定义关键字）的完整着色规则，
下方带可编辑的多行实时终端预览。"""
import html

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QPlainTextEdit, QPushButton, QTextBrowser,
                               QVBoxLayout, QWidget)

from . import icons
from . import syntax
from . import theme


def _contrast(color: QColor) -> str:
    y = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return "#ffffff" if y < 140 else "#111111"


class _MultiLinePreview(QWidget):
    """多行终端预览：直接用终端自己的 syntax.Definition.scan() 引擎着色。"""

    def __init__(self, family, pt, parent=None):
        super().__init__(parent)
        self._lines = []
        self._definition = None
        self._font = QFont(family or "Consolas")
        self._font.setPointSize(max(9, min(13, int(pt or 11))))
        self._bold = QFont(self._font)
        self._bold.setBold(True)
        self.setMinimumHeight(92)

    def set_definition(self, definition):
        self._definition = definition
        self.update()

    def set_text(self, text):
        self._lines = text.splitlines() if text else [""]
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.TERM_BG()))
        p.setPen(QColor(theme.U("border")))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))

        fm = QFontMetricsF(self._font)
        line_h = max(18.0, fm.height() + 3.0)
        y = 8.0
        pad_x = 12.0
        max_y = self.height() - 6.0

        p.setClipRect(self.rect().adjusted(2, 2, -2, -2))
        for line in self._lines:
            if y > max_y:
                break
            marks = self._definition.scan(line) if self._definition is not None else ()
            x = pad_x
            pos = 0
            base_y = y + fm.ascent()
            seq = list(marks) + [(len(line), len(line), None, 0)]
            for s, e, color, flags in seq:
                if s > pos:
                    seg = line[pos:s]
                    p.setFont(self._font)
                    p.setPen(QColor(theme.TERM_FG()))
                    p.drawText(QRectF(x, y, 10000.0, line_h),
                               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, seg)
                    x += fm.horizontalAdvance(seg)
                if color is None:
                    break
                seg = line[s:e]
                p.setFont(self._bold if flags & syntax.BOLD else self._font)
                p.setPen(QColor(theme.syntax_name(color)))
                p.drawText(QRectF(x, y, 10000.0, line_h),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, seg)
                w = fm.horizontalAdvance(seg)
                if flags & syntax.UNDERLINE:
                    p.drawLine(QPointF(x, base_y + 2.0), QPointF(x + w, base_y + 2.0))
                x += w
                pos = e
            y += line_h


class SyntaxDetailDialog(QDialog):
    """查看每套语法高亮配置的详细规则，支持切换浏览与实时预览。"""

    def __init__(self, settings, initial_key=None, parent=None, on_edit_custom=None, allow_edit=True):
        super().__init__(parent)
        self.setWindowTitle("语法高亮规则详情")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumSize(780, 580)
        self.settings = settings
        self._on_edit_custom = on_edit_custom

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        # ---- 顶部切换栏 ----
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("高亮配置"))
        self.cmb_key = QComboBox()
        self.cmb_key.setMinimumWidth(190)
        self.cmb_key.setMinimumHeight(30)
        top.addWidget(self.cmb_key)

        self.lbl_meta = QLabel("")
        self.lbl_meta.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_meta.setStyleSheet("color:%s;" % theme.U("text2"))
        top.addWidget(self.lbl_meta, 1)

        self.b_edit = QPushButton(" 编辑自定义关键字…")
        self.b_edit.setIcon(icons.icon("edit", theme.U("text2"), 16))
        self.b_edit.setToolTip("打开自定义关键字编辑器，修改后这里自动刷新")
        self.b_edit.clicked.connect(self._edit_custom)
        if not allow_edit:
            self.b_edit.hide()
        top.addWidget(self.b_edit)
        lay.addLayout(top)

        # ---- 概览说明 ----
        self.lbl_desc = QLabel("")
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_desc.setStyleSheet("color:%s;" % theme.U("text2"))
        lay.addWidget(self.lbl_desc)

        # ---- 规则详表 ----
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setReadOnly(True)
        self.browser.setStyleSheet(
            "QTextBrowser { background:%s; color:%s; border:1px solid %s; border-radius:6px; padding:4px; }"
            % (theme.U("view_bg"), theme.U("text"), theme.U("border")))
        lay.addWidget(self.browser, 1)

        # ---- 底部实时预览（左：可编辑文本；右：真实终端渲染） ----
        lbl_pv = QLabel("实时预览（可直接修改左侧文本，右侧按当前配置实时着色）")
        lbl_pv.setTextFormat(Qt.TextFormat.PlainText)
        lbl_pv.setStyleSheet("color:%s;" % theme.U("text2"))
        lay.addWidget(lbl_pv)

        prow = QHBoxLayout()
        prow.setSpacing(10)
        self.ed_sample = QPlainTextEdit()
        f_ed = QFont(settings.get("font_family") or "Consolas")
        f_ed.setPointSize(max(9, min(11, int(settings.get("font_pt") or 10))))
        self.ed_sample.setFont(f_ed)
        self.ed_sample.setFixedHeight(104)
        self.ed_sample.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        prow.addWidget(self.ed_sample, 1)

        self.preview = _MultiLinePreview(settings.get("font_family"), settings.get("font_pt"))
        self.preview.setFixedHeight(104)
        prow.addWidget(self.preview, 1)
        lay.addLayout(prow)

        # ---- 底部按钮 ----
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._reload_combo(initial_key or settings.get("syntax") or syntax.DEFAULT)
        self.cmb_key.currentIndexChanged.connect(self._on_key_changed)
        self.ed_sample.textChanged.connect(lambda: self.preview.set_text(self.ed_sample.toPlainText()))
        self._render_current()

    def current_key(self):
        return self.cmb_key.currentData()

    def select_key(self, key):
        idx = self.cmb_key.findData(key)
        if idx >= 0:
            self.cmb_key.setCurrentIndex(idx)

    def _reload_combo(self, select_key):
        syntax.refresh_custom()
        self.cmb_key.blockSignals(True)
        self.cmb_key.clear()
        for key, title, _desc in syntax.ORDER:
            self.cmb_key.addItem(title, key)
        idx = self.cmb_key.findData(select_key)
        if idx < 0:                      # 旧配置里已下线的 key：与终端一致回落到默认，别显示「关闭」
            idx = self.cmb_key.findData(syntax.DEFAULT)
        self.cmb_key.setCurrentIndex(max(0, idx))
        self.cmb_key.blockSignals(False)

    def _on_key_changed(self, *_):
        self._render_current()

    def _edit_custom(self):
        if self._on_edit_custom is not None:
            self._on_edit_custom()
        else:
            from .custom_syntax_dialog import CustomSyntaxDialog
            CustomSyntaxDialog(self.settings, self).exec()
        cur = self.current_key()
        self._reload_combo(cur)
        self._render_current()

    def _render_current(self):
        key = self.current_key()
        info = syntax.describe_rules(key)

        meta_parts = []
        if info["ci"] is True:
            meta_parts.append("不区分大小写")
        elif info["ci"] is False:
            meta_parts.append("区分大小写")
        if info["base"]:
            meta_parts.append("叠加在「%s」之上" % info["base"])
        n_groups = len(info["groups"])
        if n_groups:
            meta_parts.append("共 %d 组规则" % n_groups)
        self.lbl_meta.setText(" · ".join(meta_parts))
        self.lbl_desc.setText("%s\n%s" % (info["desc"], info["note"]))

        self.browser.setHtml(self._build_html(info))

        defn = None if key == "off" else syntax.get(key)
        self.preview.set_definition(defn)
        self.ed_sample.blockSignals(True)
        self.ed_sample.setPlainText(info["sample"])
        self.ed_sample.blockSignals(False)
        self.preview.set_text(info["sample"])

    def _build_html(self, info):
        border = theme.U("border")
        text = theme.U("text")
        text2 = theme.U("text2")
        head_bg = theme.U("head_bg")
        row_a = theme.U("view_bg")
        row_b = theme.U("view_alt")

        groups = info["groups"]
        if not groups:
            msg = ("当前为「关闭」状态，不执行任何关键字着色。"
                   if info["key"] == "off"
                   else "还没有自定义规则。点击右上角「编辑自定义关键字…」即可添加。")
            return (
                "<div style='padding:18px; color:%s; font-size:13px;'>%s</div>"
                % (text2, html.escape(msg))
            )

        rows = []
        for idx, g in enumerate(groups):
            bg = row_a if idx % 2 == 0 else row_b
            qc = QColor(theme.syntax_name(g["color"]))
            badge_bg = qc.name()
            badge_fg = _contrast(qc)
            badge_style = (
                "display:inline-block; padding:2px 8px; border-radius:4px;"
                " background:%s; color:%s; font-size:12px;"
                % (badge_bg, badge_fg)
            )
            if g["flags"] & syntax.BOLD:
                badge_style += " font-weight:bold;"
            if g["flags"] & syntax.UNDERLINE:
                badge_style += " text-decoration:underline;"
            badge = "<span style='%s'>%s</span>" % (badge_style, html.escape(g["color_label"]))

            kind_txt = html.escape(g["kind"])
            if g["count"] > 1:
                kind_txt += " <span style='color:%s;'>(%d)</span>" % (text2, g["count"])

            # 多行内容（如正则说明 + 原模式）：第二行等宽浅色展示
            lines = g["items"].split("\n")
            body = html.escape(lines[0])
            if len(lines) > 1:
                extra = "<br>".join(
                    "<span style='font-family:Consolas,monospace; font-size:11px; color:%s;'>%s</span>"
                    % (text2, html.escape(ln))
                    for ln in lines[1:]
                )
                body += "<br>" + extra

            rows.append(
                "<tr style='background:%s;'>"
                "<td style='padding:7px 8px; border-bottom:1px solid %s; white-space:nowrap; vertical-align:top;'>%s</td>"
                "<td style='padding:7px 10px; border-bottom:1px solid %s; white-space:nowrap; vertical-align:top; color:%s;'>%s</td>"
                "<td style='padding:7px 10px; border-bottom:1px solid %s; vertical-align:top; color:%s; line-height:1.45;'>%s</td>"
                "</tr>"
                % (bg, border, badge, border, text2, kind_txt, border, text, body)
            )

        return (
            "<table width='100%%' cellspacing='0' cellpadding='0' "
            "style='border-collapse:collapse; font-size:12.5px;'>"
            "<tr style='background:%s; color:%s;'>"
            "<th align='left' style='padding:6px 8px; border-bottom:1px solid %s; width:74px;'>颜色</th>"
            "<th align='left' style='padding:6px 10px; border-bottom:1px solid %s; width:150px;'>规则类型</th>"
            "<th align='left' style='padding:6px 10px; border-bottom:1px solid %s;'>匹配内容</th>"
            "</tr>%s</table>"
            % (head_bg, text2, border, border, border, "".join(rows))
        )
