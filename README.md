# BUPT 云邮作业桌面看板

此产物为完完全全的vibe coding产物，仍处在产品验证期，尚待完善功能。欢迎提建议 ~~这反重力额度怎么给这么少，****，完全不够蹬~~

@特别鸣谢：Antigravity, Gemini 4 Hydrogen.

轻量级 Windows 桌面端北邮云邮（`ucloud.bupt.edu.cn`）待办作业看板。 ~~相信把此软件挂在桌面上的你一定不会忘记代办的~~

采用 **Python + Edge WebView2 (`pywebview`) + Win32 原生无边框窗口** 架构，配合浏览器扩展 / 油猴脚本自动同步登录态，无需重量级无头浏览器即可实现与显示器原生刷新率同步的高帧率缩放、置顶便签与临近截止提醒。

## 界面预览

| 作业看板（深色置顶模式） | 设置中心 |
| :---: | :---: |
| <img src="docs/screenshots/board-dark.jpg" width="320" alt="作业看板主界面" /> | <img src="docs/screenshots/settings-dark.jpg" width="320" alt="设置界面" /> |

| 原地展开文本要求 | 附件直接查看与下载 | 作业图片内联预览 |
| :---: | :---: | :---: |
| <img src="docs/screenshots/board-expand-text.jpg" width="240" alt="原地展开作业要求" /> | <img src="docs/screenshots/board-expand-attachment.jpg" width="240" alt="附件直接查看与下载" /> | <img src="docs/screenshots/board-expand-image.jpg" width="240" alt="作业图片内联预览" /> |

## 核心特性

- **原生级流畅交互体验**：
  - 基于 Microsoft Edge WebView2 GPU 合成渲染与 Win32 原生 `WM_NCCALCSIZE` / `WM_NCLBUTTONDOWN` 边界消息，支持自由拖动、**跨多显示器**移动以及八向边缘顺滑拉伸；拉宽窗口时字体与排版比例随视口自动缩放。
  - 内置 `HarmonyOS Sans SC` 字体，全局统一 `8px` 小圆角矩形控件，支持「跟随系统 / 浅色 / 深色」主题瞬时切换与看板不透明度实时调节。
- **高效作业浏览与管理**：
  - 自动关联云邮课程名称，按截止时间紧迫程度分级标识。
  - 点击卡片原地展开文本要求（无需整页刷新），支持内联图片预览（单击调用系统默认看图软件打开）与作业附件直接查看 / 另存下载。
- **多种登录与自动续期方式（按需二选一或共存）**：
  - **北邮统一认证本地加密自动续期（推荐，免浏览器插件）**：在设置页可选填入北邮学号与统一认证密码，使用 Windows 原生 `DPAPI` 加密保存在本机（仅当前 Windows 账户可解密，绝不上传第三方服务器）。令牌过期时后台先通过 `refresh_token` 快速刷新，必要时自动静默完成 CAS 登录并重试当前请求，无需保持浏览器打开即可实现真正长效永续。
  - **Firefox 浏览器扩展插件版（已验证）**：支持下载 Release 中的 Mozilla 签名 `.xpi` 永久安装，提供后台静默标签页自动续期能力。续期原理依赖 **Firefox 处于打开状态**，且依赖**北邮统一认证（CAS）会话尚未彻底过期**。
  - **篡改猴脚本（Tampermonkey，兼容 Edge / Chrome / Firefox）**：安装后永久生效，访问云邮时自动同步 `authorization` / `blade-auth` 到本地 `127.0.0.1:28765`。
  - 若未配置本地自动续期且统一认证（`auth.bupt.edu.cn`）也已失效，仅推送 1 次 Windows 桌面通知，点击直接打开云邮重新登录。
- **托盘驻留与桌面提醒**：
  - 支持系统托盘左键一键呼出/收起、全局快捷键 `Ctrl + Alt + H` 切换显示、托盘右键微信风格大按钮菜单（设置 / 退出）与看板右上角「置顶 / 最小化 / 关闭」。
  - 可自定义多个提前提醒时间节点（如 `48h, 24h, 6h, 1h`、`30m`、`2d`），支持新作业发布提醒与 Windows 开机静默自启。

## 快速开始（源码运行）

### 1. 环境准备

- Windows 10 / 11（需已安装 Microsoft Edge WebView2 Runtime，Windows 11 默认自带）
- Python 3.11+

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. 启动桌面看板

直接双击 `start.cmd`，或在终端运行：

```powershell
.\.venv\Scripts\pythonw.exe main.py
```

### 3. 安装浏览器同步辅助

- **Firefox 浏览器扩展插件版（已验证，支持后台静默续期）**
  1. **永久安装（推荐）**：从本仓库的 GitHub Releases 下载已由 Mozilla 官方签名的 `.xpi` 安装包，直接拖入 Firefox 窗口（或在 `about:addons` 中选择「从文件安装附加组件」）确认即可永久生效，无需用户自行注册签名。
  2. **源码临时调试**：如需本地修改调试，可在 Firefox 地址栏打开 `about:debugging#/runtime/this-firefox`，点击「**临时载入附加组件...**」→ 选择 `firefox-extension/manifest.json`。
  3. **自动续期原理**：插件每分钟轮询本机桌面端状态，当云邮短令牌失效时在后台静默打开并自动关闭云邮标签页以换取新令牌。该机制依赖 **Firefox 处于打开状态**，且依赖**北邮统一认证（CAS）会话尚未彻底过期**——也就是说云邮短令牌过期时它能全自动无感续期，只有当学校 CAS 自身强制登出时才需要手动重新登录一次。
- **篡改猴脚本（Tampermonkey，兼容 Edge / Chrome / Firefox）**
  1. 在浏览器安装 **Tampermonkey（篡改猴）**（或 Violentmonkey）扩展。
  2. 导入或新建脚本并粘贴仓库中 `userscript/bupt-ucloud-sync.user.js` 的内容并保存。

安装后在浏览器中打开一次 [https://ucloud.bupt.edu.cn/](https://ucloud.bupt.edu.cn/) 并登录，桌面端会自动拉取待办作业并刷新看板。

## 打包为单文件 EXE

如需分享给未安装 Python 的朋友，可使用 PyInstaller 构建单文件可执行程序：

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\pyinstaller.exe --clean --noconfirm .\bupt_homework_desktop.spec
```

构建完成后产物位于 `dist/云邮作业看板.exe`。打包后的程序将只读静态资源打入内部，所有个人登录凭证、配置及缓存会自动隔离保存在本机 `%LOCALAPPDATA%\BUPTHomeworkDesktop\data`（也可在 `.exe` 同级目录创建空文件 `.portable` 启用便携模式）。

## 项目结构

```text
bupt-homework-desktop/
├── main.py                     # 应用入口与生命周期调度
├── bupt_homework_desktop.spec  # PyInstaller 单文件打包配置
├── requirements.txt            # Python 依赖声明
├── start.cmd                   # Windows 静默启动脚本
├── app/
│   ├── app_paths.py            # 源码/打包资源目录与用户数据目录隔离
│   ├── cas_auth.py             # 北邮统一认证 CAS 自动登录与 Windows DPAPI 加密
│   ├── config_store.py         # 配置、鉴权状态与缓存持久化
│   ├── ucloud_client.py        # 云邮 API 拉取与附件/图片缓存
│   ├── monitor_service.py      # 后台轮询与临近截止提醒调度
│   ├── local_server.py         # 127.0.0.1:28765 浏览器同步服务
│   ├── ui_assets_server.py     # 本地静态资源与字体 HTTP 服务
│   ├── ui_popup.py             # WebView2 作业看板窗口与 JS Bridge
│   ├── ui_settings.py          # WebView2 设置窗口
│   ├── ui_tray_menu.py         # WinForms 托盘图标与右键菜单
│   ├── win32_window.py         # Win32 无边框拉伸/拖动/DWM/多屏适配
│   ├── windows_integration.py  # Windows 通知、开机自启与全局热键
│   └── web/                    # HTML / CSS / JS 前端界面
├── assets/                     # 应用图标与 HarmonyOS Sans SC 字体
├── firefox-extension/          # Firefox 同步与静默续期扩展
├── userscript/                 # Tampermonkey / Violentmonkey 油猴脚本
├── docs/screenshots/           # 界面演示截图
└── tests/                      # 核心单元测试
```

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，仅供校内个人学习与课程作业效率辅助使用。
