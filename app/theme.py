# -*- coding: utf-8 -*-
"""MoyeTerm 视觉系统：浅色/深色双主题的设计令牌 + 全局 QSS + 调色板。

浅色 = MobaXterm 出厂默认的观感（白底终端、经典 BB/55 ANSI 16 色、浅色侧栏），
深色 = 夜间模式（深底终端、亮化 ANSI 色）。界面骨架统一走 Fusion + 这里的 QSS，
不依赖系统原生样式，两套主题表现一致。
"""
import os
import string
import tempfile

from PySide6.QtGui import QColor, QPalette

MODE = "light"   # 当前生效主题：'light' / 'dark'

# 语法高亮：MobaXterm 的六个着色槽 + 命令行着色扩展。深浅两套主题用同一组颜色。
# 三个基准色是用户给定的：IP（magenta）#FF4DFF、青 #54CCEF、绿 #19ED93；
# 其余颜色保持原来的明度，饱和度提上来。
_SYNTAX = {
    "red": "#ff4d4d", "green": "#19ed93", "yellow": "#f7c331",
    "blue": "#4aa8ff", "magenta": "#ff4dff",     # IP 地址
    "cyan": "#54ccef", "url": "#54ccef",         # 链接
    # 命令行着色扩展沿用同一套颜色
    "cmd": "#19ed93", "danger": "#ff4d4d", "str": "#f7c331",
    "var": "#ff4dff", "opt": "#4aa8ff", "num": "#54ccef",
}

# ---------------- 浅色 ----------------
_LIGHT = {
    "term_bg":     "#ffffff",
    "term_fg":     "#1c1e21",
    "term_cursor": "#2f6fd0",
    "sel":         (51, 120, 220, 72),
    "dir_fg":      "#1d4ed8",
    "ansi": {
        "black": "#000000", "red": "#bb0000", "green": "#00bb00",
        "brown": "#bbbb00", "blue": "#0000bb", "magenta": "#bb00bb",
        "cyan": "#00bbbb", "white": "#bbbbbb",
        "brightblack": "#555555", "brightred": "#ff5555",
        "brightgreen": "#55ff55",
        # 亮黄是 PowerShell 给输入的命令文字发的颜色（PSReadLine 的 [93m），
        # 经典的 #ffff55 柠檬黄在白底上看不清，按用户要求改成近黑
        "brightbrown": "#1c1e21",
        "brightblue": "#5555ff", "brightmagenta": "#ff55ff",
        "brightcyan": "#55ffff", "brightwhite": "#ffffff",
    },
    "syntax": dict(_SYNTAX),      # 与夜间主题同一套颜色
    "side": {
        "bg": "#f7f8fa", "fg": "#1f2430", "dim": "#7a828e",
        "hover": "#eceff3", "sel": "#e2ecfc", "sel_text": "#10233f",
        "border": "#e3e5ea", "input": "#ffffff", "hover2": "#e3e7ec",
        "accent": "#2f6fd0",
    },
    "ui": {
        "window": "#f3f4f6", "panel": "#ffffff", "border": "#e3e5ea",
        "text": "#1f2430", "text2": "#5f6672", "disabled": "#9aa1ac",
        "toolbar": "#fafbfc", "hover": "#e9ecf1", "checked": "#dfe8f5",
        "accent": "#2f6fd0", "accent_hover": "#2a63ba", "accent_text": "#ffffff",
        "accent_fg": "#1d4ed8", "accent_soft": "#e4edfb",
        "tab_h": "#e9ecf1",
        "status": "#f3f4f6",
        "input_bg": "#ffffff", "view_bg": "#ffffff", "view_alt": "#f7f9fb",
        "view_sel": "#cfe0f7", "view_sel_fg": "#10233f",
        "head_bg": "#f5f6f8", "menu": "#ffffff", "menu_fg": "#1f2430",
        "handle": "#c9ced6", "handle_h": "#aeb5bf",
        "btn": "#ffffff", "btn_h": "#f0f3f7", "btn_p": "#e3e9f2",
        # 悬浮提示：白底深字 + 细边框；pill_* 是画在终端里的提示条（终端是白底，提示条用深色才压得住）
        "tip_bg": "#ffffff", "tip_fg": "#1f2430", "tip_border": "#c9ced6",
        "pill_bg": "#2b3038", "pill_fg": "#f1f3f5",
        "led_green": "#2fa84f", "led_amber": "#e0a200", "led_red": "#e0453a",
        "led_gray": "#b4bac4", "gauge_track": "#e6e9ee",
        # 传输队列进度格的填充色：浅色主题下 accent(#2f6fd0) 整格实心显得太深，
        # 换浅一档的蓝（2026-12-22 用户要求）；深色的 prog_fill = accent，观感不变
        "prog_fill": "#a6c8ef",
        "icon": "#3b4250",
    },
}

# ---------------- 深色（纯黑底） ----------------
# 终端底色是纯黑：不要 MobaXterm 那种 #1C1C1C 的灰黑，也不要带蓝的深灰。
# 彩色按用户给的三个基准定：IP（magenta）#FF4DFF、青 #54CCEF、绿 #19ED93；
# 其余颜色保持原来的明度，饱和度提上来，在纯黑上才够亮。
_DARK = {
    "term_bg":     "#000000",
    "term_fg":     "#e4e7ec",
    "term_cursor": "#4aa8ff",
    "sel":         (60, 130, 230, 110),
    "dir_fg":      "#4aa8ff",
    "ansi": {
        "black": "#41454e", "red": "#ff5f56",
        "green": "#19ed93", "brown": "#f2c744", "blue": "#4aa8ff", "magenta": "#ff4dff",
        "cyan": "#54ccef", "white": "#d6dbe3",
        "brightblack": "#6b7280", "brightred": "#ff7b7b",
        "brightgreen": "#5cf7b7", "brightbrown": "#ffdc5e",
        "brightblue": "#8acdff", "brightmagenta": "#ff8aff",
        "brightcyan": "#8ae2ff", "brightwhite": "#ffffff",
    },
    "syntax": dict(_SYNTAX),
    # 界面骨架压到接近黑：窗口 / 状态栏最深，面板略浅，输入框比面板再深一点
    "side": {
        "bg": "#0b0b0d", "fg": "#e1e4ea", "dim": "#8b929c",
        "hover": "#17171b", "sel": "#1d2b40", "sel_text": "#ffffff",
        "border": "#222226", "input": "#0a0a0d", "hover2": "#202026",
        "accent": "#5a9bd8",
    },
    "ui": {
        "window": "#0b0b0d", "panel": "#101013", "border": "#26262b",
        "text": "#e1e4ea", "text2": "#9aa2ad", "disabled": "#747b87",
        "toolbar": "#0e0e11", "hover": "#1a1a1f", "checked": "#232a36",
        "accent": "#5a9bd8", "accent_hover": "#6faae2", "accent_text": "#ffffff",
        "accent_fg": "#7ec2ff", "accent_soft": "#1b2638",
        "tab_h": "#17171b",
        "status": "#0b0b0d",
        "input_bg": "#0a0a0d", "view_bg": "#101013", "view_alt": "#151519",
        "view_sel": "#2a4f8f", "view_sel_fg": "#ffffff",
        "head_bg": "#131316", "menu": "#141417", "menu_fg": "#e1e4ea",
        "handle": "#2c2c33", "handle_h": "#3c3c45",
        "btn": "#1a1a1f", "btn_h": "#222228", "btn_p": "#292930",
        "tip_bg": "#1a1a1f", "tip_fg": "#e6e9ed", "tip_border": "#3c3c45",
        "pill_bg": "#1a1a1f", "pill_fg": "#e6e9ed",
        "led_green": "#22d986", "led_amber": "#f5c231", "led_red": "#ff5252",
        "led_gray": "#5b626b", "gauge_track": "#232328",
        "prog_fill": "#5a9bd8",    # 深色的进度填充 = accent，观感不变（浅色才改浅）
        "icon": "#c3cad4",
    },
}

_PALETTES = {"light": _LIGHT, "dark": _DARK}

TERM_PAD_X = 6
TERM_PAD_Y = 4


def set_mode(mode: str):
    global MODE
    MODE = "dark" if mode == "dark" else "light"


def get_mode() -> str:
    return MODE


def P(key: str):
    """取终端/语法/侧栏面板色。"""
    return _PALETTES[MODE][key]


def U(key: str) -> str:
    """取界面骨架色（返回十六进制字符串）。"""
    return _PALETTES[MODE]["ui"][key]


def S(key: str) -> str:
    """取侧栏配色。"""
    return _PALETTES[MODE]["side"][key]


def TERM_BG() -> str:
    return P("term_bg")


def TERM_FG() -> str:
    return P("term_fg")


def TERM_CURSOR() -> str:
    return P("term_cursor")


def TERM_SEL():
    return P("sel")


def ansi_color(name: str):
    return P("ansi").get(name, name)


def syntax_name(kind: str) -> str:
    """语法高亮颜色（十六进制字符串）。自定义关键字可以直接给 #rrggbb。"""
    return kind if kind.startswith("#") else P("syntax").get(kind, "#888888")


def syntax_color(kind: str) -> QColor:
    return QColor(syntax_name(kind))


def dir_color() -> QColor:
    return QColor(P("dir_fg"))


def make_palette() -> QPalette:
    """给 Fusion 用调色板：兜住 QSS 没覆盖到的原生绘制（禁用态、下拉箭头、占位符等）。"""
    u = _PALETTES[MODE]["ui"]

    def c(k):
        return QColor(u[k])

    R = QPalette.ColorRole
    pal = QPalette()
    pal.setColor(R.Window, c("window"))
    pal.setColor(R.WindowText, c("text"))
    pal.setColor(R.Base, c("panel"))
    pal.setColor(R.AlternateBase, c("view_alt"))
    pal.setColor(R.Text, c("text"))
    pal.setColor(R.Button, c("btn"))
    pal.setColor(R.ButtonText, c("text"))
    pal.setColor(R.Highlight, c("accent"))
    pal.setColor(R.HighlightedText, c("accent_text"))
    pal.setColor(R.ToolTipBase, c("tip_bg"))
    pal.setColor(R.ToolTipText, c("tip_fg"))
    pal.setColor(R.PlaceholderText, c("disabled"))
    pal.setColor(R.Mid, c("border"))
    pal.setColor(R.Dark, c("handle"))
    pal.setColor(R.Light, c("panel"))
    pal.setColor(R.Link, c("accent_fg"))
    dis = QPalette.ColorGroup.Disabled
    for role in (R.Text, R.ButtonText, R.WindowText):
        pal.setColor(dis, role, c("disabled"))
    pal.setColor(dis, R.Button, c("btn"))
    pal.setColor(dis, R.Base, c("view_alt"))
    return pal


_APP_QSS = string.Template("""
* {
    font-family: "Microsoft YaHei UI", "Segoe UI", "Noto Sans CJK SC", sans-serif;
    font-size: 12px;
}
QMainWindow, QDialog { background: $window; color: $text; }
QWidget { color: $text; }
QWidget#Card { background: $panel; border: 1px solid $border; border-radius: 6px; }
QLabel#Hint { color: $disabled; }
QLabel#StatusDim { color: $text2; padding: 0 6px; }

QSplitter::handle { background: $border; }
QSplitter::handle:horizontal { width: 1px; }
QSplitter::handle:vertical { height: 3px; }

QMenuBar { background: $window; color: $text; padding: 3px 6px; border-bottom: 1px solid $border; }
QMenuBar::item { padding: 4px 9px; border-radius: 4px; background: transparent; }
QMenuBar::item:selected { background: $hover; }
QMenu { background: $menu; border: 1px solid $border; color: $menu_fg; padding: 5px 0; }
QMenu::item { padding: 6px 26px 6px 12px; border-radius: 4px; margin: 0 5px; }
QMenu::item:selected { background: $hover; color: $text; }
QMenu::item:disabled { color: $disabled; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }
QMenu::icon { padding-left: 8px; }

QToolBar {
    background: $toolbar;
    border-bottom: 1px solid $border;
    padding: 5px 8px; spacing: 2px;
}
QToolBar QToolButton {
    padding: 5px 9px 5px 8px; border: 1px solid transparent; border-radius: 5px;
    color: $text; background: transparent;
}
QToolBar QToolButton:hover { background: $hover; }
QToolBar QToolButton:pressed { background: $checked; }
QToolBar QToolButton:checked { background: $checked; border-color: $border; color: $accent_fg; }
QToolBar::separator { background: $border; width: 1px; margin: 5px 8px; }

QTabWidget::pane { border: 1px solid $border; background: $panel; top: -1px; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent; color: $text2;
    border: 1px solid transparent; border-bottom: none;
    padding: 5px 6px 5px 8px; margin: 5px 1px 0 1px;
    border-top-left-radius: 6px; border-top-right-radius: 6px;
}
QTabBar::tab:hover:!selected { background: $tab_h; }
QTabBar::tab:selected { background: $panel; border-color: $border; color: $text; }
QTabBar QToolButton {
    border: none; border-radius: 3px; background: transparent; padding: 2px; margin-left: 2px;
}
QTabBar QToolButton:hover { background: $hover; }
QWidget#TabCorner { background: transparent; }
QWidget#TabCorner QToolButton {
    border: 1px solid transparent; border-radius: 5px; background: transparent;
    color: $text2; padding: 4px; margin: 3px 6px 2px 6px;
}
QWidget#TabCorner QToolButton:hover { background: $hover; color: $text; }

QStatusBar { background: $status; border-top: 1px solid $border; color: $text; }
QStatusBar::item { border: none; }
QStatusBar QLabel { padding: 0 4px; }
QFrame#StatusSep { background: $border; max-width: 1px; min-width: 1px; margin: 5px 4px; }
QToolButton#LogChip {
    padding: 1px 4px 1px 7px; border: 1px solid $border; border-radius: 10px;
    color: $text2; background: transparent; font-size: 11px;
}
QToolButton#LogChip:hover { background: $hover; color: $text; }
QToolButton#LogChip::menu-button { border: none; width: 16px; }

QLineEdit, QSpinBox, QComboBox {
    background: $input_bg; color: $text;
    border: 1px solid $border; border-radius: 5px;
    padding: 5px 8px; selection-background-color: $accent;
}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover { border-color: $handle; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: $accent; }
QLineEdit:disabled { color: $disabled; }
QLineEdit#PathEdit { padding-left: 26px; font-family: "Consolas", "Cascadia Mono", monospace; }
QLineEdit#TabRename { padding: 1px 3px; border-radius: 3px; }

/* 下拉框 / 数字框：右侧必须有看得见的箭头。这几个子控件一旦写进样式表，
   Qt 就不再画 Fusion 自带的箭头，得自己给图。 */
QComboBox { padding-right: 30px; }
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 26px; border: none; background: transparent;
}
QComboBox::drop-down:hover { background: $hover; border-top-right-radius: 4px; border-bottom-right-radius: 4px; }
QComboBox::down-arrow { image: url($arrow_down); width: 14px; height: 14px; }
QComboBox QAbstractItemView {
    background: $menu; color: $menu_fg; border: 1px solid $border;
    selection-background-color: $hover; selection-color: $text; padding: 4px; outline: 0;
}
QComboBox QAbstractItemView::item { min-height: 26px; padding: 0 6px; }
QSpinBox { padding-right: 26px; }
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border; width: 22px; border: none; background: transparent; margin: 1px;
}
QSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 4px; }
QSpinBox::down-button { subcontrol-position: bottom right; border-bottom-right-radius: 4px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $hover; }
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed { background: $checked; }
QSpinBox::up-arrow { image: url($arrow_up); width: 12px; height: 12px; }
QSpinBox::down-arrow { image: url($arrow_down); width: 12px; height: 12px; }

QCheckBox { spacing: 7px; color: $text; }
QCheckBox::indicator {
    width: 15px; height: 15px; border: 1px solid $handle; border-radius: 3px;
    background: $input_bg;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked {
    background: $accent; border-color: $accent;
    image: url($check_mark);
}

QTreeView, QTableView, QListWidget {
    background: $view_bg; alternate-background-color: $view_alt;
    border: none; color: $text; outline: 0;
    selection-background-color: $view_sel; selection-color: $view_sel_fg;
}
QTreeView::item { height: 25px; padding: 0 4px; border: none; }
QListView::item { border: none; }
QTreeView::branch { border: none; background: transparent; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section {
    background: $head_bg; color: $text2; border: none;
    border-bottom: 1px solid $border; border-right: 1px solid $border;
    padding: 5px 8px; font-weight: bold;
}
/* 排序箭头必须换成自己的图标：基样式画这支箭头时硬编码成黑色，深色主题里
   黑对黑（对比度 1.1:1）等于隐形；换成和表头文字同色的 chevron 后两个主题都清楚 */
QHeaderView::up-arrow { image: url($sort_up); width: 12px; height: 12px; }
QHeaderView::down-arrow { image: url($sort_down); width: 12px; height: 12px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $handle; min-height: 30px; border-radius: 3px; }
QScrollBar::handle:vertical:hover { background: $handle_h; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $handle; min-width: 30px; border-radius: 3px; }
QScrollBar::handle:horizontal:hover { background: $handle_h; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QPushButton {
    background: $btn; color: $text;
    border: 1px solid $border; border-radius: 5px;
    padding: 5px 16px; min-height: 17px;
}
QPushButton:hover { background: $btn_h; border-color: $handle; }
QPushButton:pressed { background: $btn_p; }
QPushButton:disabled { color: $disabled; }
QPushButton#Primary { background: $accent; color: $accent_text; border: none; font-weight: bold; }
QPushButton#Primary:hover { background: $accent_hover; }
QPushButton#Primary:pressed { background: $accent; }
QPushButton#Primary:disabled { background: $handle; }
QToolButton#Flat {
    border: 1px solid transparent; border-radius: 4px; background: transparent; padding: 3px;
}
QToolButton#Flat:hover { background: $hover; }
QToolButton#Flat:checked { background: $checked; border-color: $border; color: $accent_fg; }
QToolButton:disabled { color: $disabled; }
/* 会话对话框顶部的协议选择：一排分段按钮，选中的那条用强调色 */
QToolButton#ProtoSeg {
    background: $btn; color: $text2; border: 1px solid $border; border-radius: 6px;
    padding: 7px 16px; font-weight: bold;
}
QToolButton#ProtoSeg:hover { background: $btn_h; color: $text; }
QToolButton#ProtoSeg:checked { background: $accent; border-color: $accent; color: $accent_text; }

QGroupBox {
    border: 1px solid $border; border-radius: 6px; margin-top: 12px;
    padding: 12px 10px 8px 10px; font-weight: bold;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: $text2; }

QDockWidget { titlebar-close-icon: none; titlebar-normal-icon: none; color: $text; }
QDockWidget::title {
    background: $head_bg; border-bottom: 1px solid $border;
    padding: 4px 10px; color: $text2;
}
/* 带格式的富文本提示走 Qt 自带的 QToolTip；纯文字的都被 tooltip.py 截去自己画了 */
QToolTip { background: $tip_bg; color: $tip_fg; border: 1px solid $tip_border; padding: 3px 6px; }

QProgressBar {
    background: $gauge_track; border: none; border-radius: 2px;
    height: 5px; text-align: center; color: transparent;
}
QProgressBar::chunk { background: $accent; border-radius: 2px; }
QProgressDialog QLabel { color: $text; min-width: 260px; }
""")


def qss_icon(name, color, size=14, stroke=1.9):
    """把线性图标存成 PNG（1x + @2x 各一份），返回给样式表 url() 用的路径。"""
    from . import icons
    d = os.path.join(tempfile.gettempdir(), "moyeterm-qss")
    st = str(stroke).replace(".", "_")
    stem = "%s_%s_%d_%s" % (name, color.lstrip("#"), size, st)
    p1 = os.path.join(d, stem + ".png")
    p2 = os.path.join(d, stem + "@2x.png")
    try:
        if not (os.path.exists(p1) and os.path.exists(p2)):
            os.makedirs(d, exist_ok=True)
            icons.svg_image(name, color, size, 1.0, stroke=stroke).save(p1)
            icons.svg_image(name, color, size, 2.0, stroke=stroke).save(p2)
    except OSError:
        pass
    return p1.replace("\\", "/")


def make_app_qss() -> str:
    vals = dict(_PALETTES[MODE]["ui"])
    vals["arrow_down"] = qss_icon("chevron-down", vals["text2"], 14)
    vals["arrow_up"] = qss_icon("chevron-up", vals["text2"], 12)
    vals["check_mark"] = qss_icon("check", vals["accent_text"], 13, stroke=3.0)
    vals["sort_up"] = qss_icon("chevron-up", vals["text2"], 12)
    vals["sort_down"] = qss_icon("chevron-down", vals["text2"], 12)
    return _APP_QSS.substitute(vals)


_SIDE_QSS = string.Template("""
QWidget#SideBar { background: $bg; border: none; border-right: 1px solid $border; }
QLabel#SideHeader { color: $fg; font-size: 15px; font-weight: bold; padding: 2px 2px 2px 4px; }
QLabel#SideTitle { color: $dim; padding: 6px 6px 3px 6px; }
QLineEdit#SideQuick, QLineEdit#SideSearch {
    background: $input; color: $fg;
    border: 1px solid $border; border-radius: 6px; padding: 5px 6px;
    selection-background-color: $accent;
}
QLineEdit#SideQuick:focus, QLineEdit#SideSearch:focus { border-color: $accent; }
QListWidget#SideList { background: $bg; border: none; outline: 0; }
QListWidget#SideList::item { border: none; }
QToolButton#SideIcon {
    background: transparent; color: $dim; border: none; border-radius: 4px; padding: 3px;
}
QToolButton#SideIcon:hover { background: $hover2; color: $fg; }
QPushButton#SideNew {
    background: $accent; color: white; border: none; border-radius: 6px;
    padding: 7px 10px; font-weight: bold;
}
""")


def make_side_qss() -> str:
    return _SIDE_QSS.substitute(_PALETTES[MODE]["side"])
