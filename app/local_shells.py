# -*- coding: utf-8 -*-
"""本机能开的 shell（本地终端用）：检测 + 启动参数。

MobaXterm 的「Start local terminal」也是这个路子：列出本机检测到的 shell（Windows CMD、
Windows PowerShell、PowerShell 7、WSL 发行版、Bash），记住上次用的那个，下次一点就开。

每个 shell 是一条字典：
  id      'cmd' / 'powershell' / 'pwsh' / 'wsl:<发行版>' / 'bash:<bash.exe 所在目录>'
  title   下拉里显示的名字
  kind    'cmd' / 'powershell' / 'wsl' / 'bash'（决定怎么让它上报当前目录）
  path    主程序
  distro  WSL 发行版名（只有 wsl 有）

当前目录上报：让 shell 每次出提示符都发一段 OSC 9;9;"当前目录"（ConEmu / Windows Terminal
的约定），终端把它截下来交给左边的文件面板跟着走。
"""
import base64
import os
import shutil
import subprocess

_SYS32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
WSL_EXE = os.path.join(_SYS32, "wsl.exe")
_NO_WINDOW = 0x08000000              # CREATE_NO_WINDOW：检测的时候别闪黑框

# cmd：$E = Esc，$P = 当前目录。提示符照旧是「路径>」，只是前面多了一段目录上报
_CMD_PROMPT = '$E]9;9;"$P"$E\\$E[m$P$G'

# bash（WSL / Git Bash / MSYS2 / Cygwin）：每次出提示符先报目录，用正斜杠的 Windows 写法
_BASH_PROMPT_COMMAND = 'printf "\\033]9;9;%s\\007" "$(wslpath -m "$PWD" 2>/dev/null ' \
                       '|| cygpath -m "$PWD" 2>/dev/null)"'

# PowerShell：包一层 prompt。原来的 prompt 照常调（用户配置里的颜色、git 分支都不丢），
# 只是在它前面先报目录。Write-Host 不会进管道，不会影响上一个命令的输出
_PS_PROMPT = r"""
$global:__mobalite_prompt0 = (Get-Command prompt -ErrorAction SilentlyContinue).ScriptBlock
function global:prompt {
    $p = $executionContext.SessionState.Path.CurrentFileSystemLocation.ProviderPath
    try { Write-Host -NoNewline ([char]27 + ']9;9;' + $p + [char]7) } catch {}
    if ($global:__mobalite_prompt0) { & $global:__mobalite_prompt0 } else { "PS $p> " }
}
"""


def _encoded(script: str) -> str:
    """-EncodedCommand 要的是 UTF-16LE 的 base64：不用管命令行里怎么引号、中文会什么样。"""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _wsl_distros():
    """WSL 发行版名。没装 / 没启用 WSL 时 wsl.exe 照样存在，也照样输出（返回码 1，
    打印一段用法——中文用法里有一行行不带空格的句子，不能按「有没有空格」来认）。"""
    if not os.path.isfile(WSL_EXE):
        return []
    try:
        r = subprocess.run([WSL_EXE, "-l", "-q"], capture_output=True, timeout=8,
                           creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return []
    if r.returncode != 0:
        return []
    raw = r.stdout
    enc = "utf-16-le" if b"\x00" in raw[:200] else "utf-8"   # 新一些的版本输出成了 UTF-8
    try:
        text = raw.decode(enc, "replace")
    except (LookupError, ValueError):
        return []
    out = []
    for line in text.splitlines():
        name = line.strip().lstrip("\ufeff").strip()
        # 双保险：用法里的选项行 / 说明行不像发行版名
        if not name or name.startswith("-") or name.rstrip()[-1:] in (":", "\uff1a", "\u3002"):
            continue
        if name not in out:
            out.append(name)
    return out


def _bash_shells():
    """Git Bash / MSYS2 / Cygwin 的 bash.exe：装在常见位置才算（不去整个盘上搜）。"""
    roots = []
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"),
                 os.environ.get("ProgramFiles(x86)")):
        if base:
            roots.append(os.path.join(base, "Git", "bin", "bash.exe"))
            roots.append(os.path.join(base, "Git", "usr", "bin", "bash.exe"))
            roots.append(os.path.join(base, "msys64", "usr", "bin", "bash.exe"))
            roots.append(os.path.join(base, "cygwin64", "bin", "bash.exe"))
    if os.environ.get("LOCALAPPDATA"):
        roots.append(os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Git", "bin",
                                  "bash.exe"))
    out = []
    for path in roots:
        if not os.path.isfile(path):
            continue
        low = path.lower()
        if "msys" in low:
            title = "MSYS2 Bash"
        elif "cygwin" in low:
            title = "Cygwin Bash"
        else:
            title = "Git Bash"
        out.append({"id": "bash:" + os.path.dirname(path), "title": title, "kind": "bash",
                    "path": path})
    return out


def detect_shells() -> list:
    """本机能开的 shell，固定顺序：CMD、Windows PowerShell、PowerShell 7、WSL 发行版、Bash。"""
    out = []
    comspec = os.environ.get("ComSpec") or os.path.join(_SYS32, "cmd.exe")
    if os.path.isfile(comspec):
        out.append({"id": "cmd", "title": "Windows CMD", "kind": "cmd", "path": comspec})
    winps = os.path.join(_SYS32, "WindowsPowerShell", "v1.0", "powershell.exe")
    if os.path.isfile(winps):
        out.append({"id": "powershell", "title": "Windows PowerShell", "kind": "powershell",
                    "path": winps})
    pwsh = shutil.which("pwsh")
    if pwsh:
        out.append({"id": "pwsh", "title": "PowerShell 7", "kind": "powershell",
                    "path": pwsh})
    for d in _wsl_distros():
        out.append({"id": "wsl:" + d, "title": "WSL - " + d, "kind": "wsl", "path": WSL_EXE,
                    "distro": d})
    out.extend(_bash_shells())
    return out


def shell_by_id(shells, sid):
    for sh in shells:
        if sh["id"] == sid:
            return sh
    return None


def pick(shells, pref=None):
    """要开的 shell：上次用的（pref）还在就它；不在了用 Windows PowerShell；
    连它也没有就用能找到的第一个。都没有返回 None。"""
    if not shells:
        return None
    return shell_by_id(shells, pref) \
        or shell_by_id(shells, "powershell") or shells[0]


def default_shell():
    """没人指定时用的那个 shell（Windows PowerShell 优先）；一个都没有返回 None。"""
    return pick(detect_shells(), None)


def launch(shell, cwd=None):
    """-> (argv, 要覆盖的环境变量)。工作目录起在 cwd（缺省是用户目录）。"""
    kind, path = shell["kind"], shell["path"]
    if kind == "cmd":
        return [path], {"PROMPT": _CMD_PROMPT}
    if kind == "powershell":
        return ([path, "-NoLogo", "-NoExit", "-EncodedCommand", _encoded(_PS_PROMPT)], {})
    if kind == "wsl":
        # WSLENV：列在里面的环境变量会原样带进发行版（PROMPT_COMMAND 是 bash 的钩子）。
        # 项可以带标志后缀（PROMPT_COMMAND/u），按基础名判断有没有
        cur = os.environ.get("WSLENV", "")
        names = [n for n in cur.split(";") if n]
        if not any(n.split("/")[0].split(":")[0] == "PROMPT_COMMAND" for n in names):
            names.append("PROMPT_COMMAND")
        env = {"WSLENV": ";".join(names), "PROMPT_COMMAND": _BASH_PROMPT_COMMAND}
        return ([path, "--cd", "~", "-d", shell["distro"]], env)
    # bash：--login 读登录配置（Git Bash 的快捷方式就是这么起的），-i 交互
    return ([path, "--login", "-i"], {"PROMPT_COMMAND": _BASH_PROMPT_COMMAND})
