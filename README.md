# 脚本工作台

用 NiceGUI 管理 Windows CMD 命令、macOS Shell 命令、Node.js 文件和 Python 文件。选中脚本即可查看启动命令、工作目录、运行状态和实时日志。支持多个脚本同时运行。

## 启动

在 Windows 上双击 `dist\脚本工作台.exe`。从源码启动需要 Python 3.14 和 Microsoft Edge WebView2 Runtime。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe script_launcher.py
```

在 macOS 的终端里，从源码启动。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python script_launcher.py
```

运行 Node.js 或 Python 脚本时，系统需要对应的解释器和脚本依赖。可以指定项目的 Python 解释器，也可以留空让应用查找项目虚拟环境和 PATH。CMD 工作目录使用盘符路径。macOS 的 Shell 命令通过 `/bin/zsh` 执行。

## 日常操作

点「外观」可以在浅色和深色之间切换，选择预设、使用取色器或输入十六进制强调色，并将界面字号调为紧凑、标准或较大。保存后会立即应用，下次启动会继续使用。

- 点击「添加脚本」填写要保存的命令或文件。脚本文件、工作目录和 Python 解释器可通过系统对话框选择。
- 使用左侧搜索查找名称、命令、脚本路径或参数。搜索时自动展开命中的分组，清空后恢复原来的折叠状态。
- 在组标题添加脚本、重命名或删除分组。删除分组会把其中的脚本移到「未分组」。
- 拖动组标题左侧的手柄可以调整整个分组的顺序，也可以在分组菜单中上移或下移，或聚焦组名后按 Alt + ↑ 或 Alt + ↓。「未分组」固定在末尾，搜索时暂停排序。
- 拖动脚本名左侧的手柄可在组内排序。键盘可聚焦脚本名并按 Alt + ↑ 或 Alt + ↓。置顶项和普通项各自排序，清空搜索后可继续拖动。
- 点击脚本行的「⋯」或右键脚本名称，可以运行、停止、编辑、移动到分组或删除该脚本。右侧详情的「分组」下拉也可移动。
- 点「运行」启动脚本，点「停止」结束本次运行。Windows 用 Job 管理子进程，macOS 停止本次运行的进程组。
- 工作目录旁的「打开」直接使用默认工具，右侧箭头可以临时选择其他工具。初始默认是 Windows 资源管理器或 macOS 访达。顶部「配置」可设置默认工具、编辑或删除已识别的 VS Code，也能添加 Zed、Sublime Text 等工具。Windows 可预置 PowerShell。macOS 可添加 `.app` 或可执行文件。
- 日志保留最近一次运行的输出。点击高亮的 HTTP 或 HTTPS 链接会用默认浏览器打开。可复制日志，也可分别预览和设置正常输出与错误输出的编码。CMD 启动代码页和日志解码设置独立生效。
- Windows 关闭窗口时可将窗口隐藏到托盘。macOS 关闭窗口或按 Command-Q 时退出。如有任务正在运行，退出前会询问是否停止任务。

## macOS 管理员授权

在「编辑脚本」里为 Shell 命令勾选「以管理员权限运行」。例如旧命令 `sudo longnows r local` 可以点击「移除命令开头的 sudo」，保存为 `longnows r local`。此时整条 Shell 命令都会以管理员权限运行。复杂命令中的管道、重定向或内嵌 `sudo` 请在启用前逐项检查。

点击「运行」后，系统 `sudo` 需要验证时，工作台会打开原生密码窗口。验证成功后继续本次运行，取消则结束本次启动。工作台仅保存管理员运行选项。通过 Finder 打开用 Python 3.11 及以上版本构建的应用时，同一个工作台进程发起的管理员任务可按本机 `sudo` 策略复用短期授权缓存。若缓存已过期或系统要求重新验证，会再次弹窗。

有些命令依赖个人的 PATH 或 Shell 启动文件。管理员模式使用 `sudo` 提供的环境。遇到 `command not found`，可在终端用 `command -v longnows` 查到程序位置，再在配置中填写完整路径。文件与文件夹、完全磁盘访问等 macOS 隐私权限在系统设置中授予。

## 配置与迁移

Windows 配置保存在 `%LOCALAPPDATA%\NiceGuiScriptLauncher\scripts.json`。首次启动时，如果还没有新版配置，会读取 `%LOCALAPPDATA%\WxScriptLauncher\scripts.json` 并复制兼容的 v1–v3 配置。macOS 配置保存在 `~/Library/Application Support/NiceGuiScriptLauncher/scripts.json`。复制配置到另一系统后，脚本和分组仍可读取。运行前需要修改原系统的文件路径，并按需将 CMD 命令改成 Shell 命令，或反向调整。打开工具和默认项按系统保存。

可用 --config 指定测试配置文件。使用 --browser 会在终端打印一个仅供本次运行使用的本地浏览器地址，浏览器调试时可以手动填写路径。

## 验证与打包

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm NiceGuiScriptLauncher.spec
```

Windows 打包产物位于 `dist\脚本工作台.exe`。macOS 管理员授权组件需要 Xcode Command Line Tools（`xcode-select --install`）。在 macOS 安装 `requirements-build.txt` 并运行 `.venv/bin/python -m PyInstaller --noconfirm NiceGuiScriptLauncher.spec`，会同时编译授权组件并生成 `dist/脚本工作台.app`。若从源码使用管理员模式，先运行 `.venv/bin/python -m launcher.build_macos_helpers`。

macOS 打包后用 Finder 打开应用。配置一个管理员 Shell 命令 `/usr/bin/id -u`，确认首次授权后日志显示 `0`，立即再运行一次以检查本机的缓存策略。再测试授权取消，以及运行 `/bin/sleep 60` 后点击「停止」。

## 从哪里读代码

| 文件 | 职责 |
| --- | --- |
| script_launcher.py | 创建配置、服务、页面和桌面窗口 |
| launcher/ui/page.py | 组装页面，协调查找、选择和运行 |
| launcher/ui/sidebar.py | 脚本列表、搜索、分组和组内菜单 |
| launcher/ui/appearance.py | 外观表单、强调色对比度和主题应用 |
| launcher/ui/details.py | 详情、操作按钮和运行日志 |
| launcher/ui/dialogs.py | 脚本、分组与编码表单 |
| launcher/service.py | 配置事务、分组规则和运行任务管理 |
| launcher/process.py | 为当前系统选择任务执行后端 |
| launcher/process_windows.py、launcher/process_posix.py | 解析命令、读取子进程输出和停止任务 |
| launcher/directories.py、launcher/ui/directory_settings.py | 自定义打开工具、默认工具和配置界面 |
| launcher/logs.py | 识别编码、保留原始输出并重新解码 |
| launcher/config.py | 配置模型、校验、旧格式读取和原子保存 |
| launcher/desktop.py | 原生窗口、选择文件和目录、系统托盘 |
| launcher/local_server.py | 启动本地界面服务并校验窗口会话 |

从「运行」按钮开始，先读 ScriptRow._act，再看 LauncherPage.run_action、LauncherService.start 和 TaskRun。最后回到 LauncherPage._update，就能看到日志怎样从后台读取到界面。
