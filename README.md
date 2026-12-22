# MoyeTerm

**MobaXterm 风格的 Windows 终端客户端**——单文件 exe，免安装，开箱即用。

原来自己用的 MobaXterm，虽然体验不错，但是用不到的功能太多，太臃肿。另外由于它商用不免费，单位软件正版化又查得严，我就用 AI 按自己的需求手搓了一个。刚开始用的 GLM5.4，但是烧 token 太厉害，舍不得了，最后几轮修 bug 用的 GLM 5.3 flash，总共用了六七亿 token。我平常会登录服务器、网络设备等，偶尔会用串口去调个设备，觉得目前功能已经够用了。

因为我不是专业做软件的，GitHub 也不熟练，所以大家如果要修改的话，直接把这个仓库链接给 AI，让它自己改就行，不用给我推补丁。本作品使用 MIT 许可证，大家随便怎么用，只要保留原有的版权声明和许可声明即可。

关于名称：我原来想的是做个 moba 的复刻版，于是想起名 moma，但是发现中国移动有个 token 平台叫 moma，于是最终改成了 moye，纯粹图一乐。

![MoyeTerm 主界面（夜间主题）](docs/screenshot_main.png)

![MoyeTerm 主界面（浅色主题）](docs/screenshot_light.png)

## 亮点

- **六种会话 + 本地终端**：SSH / SFTP / Telnet / FTP / TFTP / 串口（RS-232），外加 Windows 本地终端（ConPTY，自动识别 CMD / PowerShell / WSL 等 shell）
- **逐行语法高亮**：MobaXterm 同款机制，对终端里每一行（含历史与程序输出）实时着色——内置标准关键字、Unix Shell、网络配置（Cisco / 华为 VRP / 中兴 ZXR10）、命令行着色，规则可在「查看规则详情」里逐条核对，也支持自定义关键字并叠加到内置配置之上
- **会话管理**：保存主机/账号，密码与私钥口令经 Windows DPAPI 加密存储；SSH 支持密码与私钥两种认证、断开后手动一键重连
- **SFTP 文件面板**：远程文件浏览，带权限 / 属主列，删除进回收站，传输队列可视化
- **右键操作菜单**：终端界面支持右键操作菜单——清屏、查找、复制粘贴、切换语法高亮、查看规则详情、自定义关键字，随手可用
- **随时开启日志记录**：一键开始 / 停止记录终端输出，状态栏常驻红点指示器，停止记录后按钮保留，日志文件随时打开、定位、复制路径
- **贴心细节**：深色 / 浅色双主题、网址单击即开、中文输入法兼容、查找栏、终端字体可调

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

## 更新记录

历史改动见 [CHANGELOG.md](CHANGELOG.md)。
