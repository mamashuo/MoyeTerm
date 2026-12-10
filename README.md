# MoyeTerm

**MobaXterm 风格的 Windows 终端客户端**——单文件 exe，免安装，开箱即用。

![MoyeTerm 主界面](docs/screenshot_main.png)

## 亮点

- **六种会话 + 本地终端**：SSH / SFTP / Telnet / FTP / TFTP / 串口（RS-232），外加 Windows 本地终端（ConPTY，自动识别 CMD / PowerShell / WSL 等 shell）
- **逐行语法高亮**：MobaXterm 同款机制，对终端里每一行（含历史与程序输出）实时着色——内置标准关键字、Unix Shell、网络配置（Cisco / 华为 VRP / 中兴 ZXR10）、命令行着色，规则可在「查看规则详情」里逐条核对，也支持自定义关键字并叠加到内置配置之上
- **会话管理**：保存主机/账号，密码与私钥口令经 Windows DPAPI 加密存储；SSH 支持密码与私钥两种认证、断开后手动一键重连
- **SFTP 文件面板**：远程文件浏览，带权限 / 属主列，删除进回收站，传输队列可视化
- **贴心细节**：深色 / 浅色双主题、状态栏日志记录指示器、网址单击即开、中文输入法兼容、查找栏、终端字体可调

## 快速开始

从 [Releases](https://github.com/mamashuo/MoyeTerm/releases) 下载 `MoyeTerm.exe`（单文件，约 55MB），双击运行；配置与数据保存在 exe 旁边的 `config` 目录里，删除目录即完全卸载。

### 从源码运行

```bash
pip install -r requirements.txt
python main.py
```

### 打包单文件 exe

```bash
pyinstaller --noconsole --onefile --name MoyeTerm --icon app.ico --clean main.py
```

## 技术栈

Python 3 · PySide6 · paramiko · pyte · pyserial

## License

[MIT](LICENSE)
