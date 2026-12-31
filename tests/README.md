# 如何验证「还在启动」

推荐在 Windows 10/11 x64、CPython 3.12 和 Microsoft Edge WebView2 运行库下验证完整流程。在仓库根目录打开 PowerShell。首次准备环境只需运行安装脚本，无需启动主程序。

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\setup.ps1
.\.venv\Scripts\python.exe -m tests.run
```

## 分层检查

| 命令或入口 | 覆盖范围 |
| --- | --- |
| `python -m tests.run unit` | 曲线、SVG、输入路由、撤销、文件校验、设置与历史等单模块行为 |
| `python -m tests.run integration` | 由真实业务组件完成选图、预览、落点、绘制和历史记录，用记录器代替鼠标 |
| `python -m tests.run` | 上述两组。Windows 还会短暂创建真实 Tk 浮窗，其他平台会跳过系统专属用例 |
| `python -m unittest -v tests.browser.workflows` | Chromium 操作实际网页，调用 Python 桥接接口和临时预设库，模拟系统文件对话框、监听器与鼠标 |
| `python -m tests.windows_webview` | 独立进程打开真实 WebView2 和 Tk 预览，再取消并关闭。全局输入与绘制控制器均由测试替身接管 |
| [Windows 工作流](../.github/workflows/windows.yml) | 逐版本安装、校验依赖和运行测试。3.12 还要打包、启动并正常退出 EXE，运行原生界面与浏览器检查 |

表中的 `python` 均指项目虚拟环境。`tests.run` 也接受 `-q`。非 Windows 机器可以用带 Tk 的 Python 安装 `pynput`、`pywebview` 和 `packaging` 运行可移植测试，无需安装 Windows 专用的 Python.NET。

### 浏览器回归

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\tests\browser\requirements.txt
.\.venv\Scripts\python.exe -m playwright install --only-shell chromium
.\.venv\Scripts\python.exe -m unittest -v tests.browser.workflows
```

已有可用的 Edge 或 Chromium 时，可把 `CHROMIUM_PATH` 指向浏览器可执行文件，跳过浏览器下载。测试在回环地址的临时端口提供 `web` 静态资源。预设和设置只写入临时目录。

检查布局时，对照[默认窗口 480 × 297](../docs/images/preset-library.png)和[最小窗口 384 × 237](../docs/images/compact-window.png)。确认最前方的卡片、分类、搜索、预览和关闭按钮都可以操作，载入画布后再调整窗口大小，检查图案比例和橡皮擦落点。

### 原生窗口和打包

```powershell
.\.venv\Scripts\python.exe -m tests.windows_webview
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\build.ps1
```

CI 中的 `windows_bundle.ps1` 会从另一个工作目录启动实际构建的 EXE。它使用隔离的 `APPDATA`，检查加载记录和进程退出码。程序会正常启动全局监听器，测试不选择落点、不发送鼠标输入。该脚本只在 Windows Actions 运行器上执行。

## 发布前的手工验证

自动化测试不能判断游戏是否接受鼠标输入。请在允许绘制的空白画布上单独验证以下操作。

1. 选一个简单图案，切换左右绘制键，确认预览和实际线条重合。
2. 在 100% 和 125% 以上缩放下移动面板，确认点面板不会落笔。若有副屏，再检查主屏左侧的负坐标。
3. 预览时分别尝试 `W/S`、`A/D`、物理右键和 `Esc`。绘制中取消后应抬笔，下一次选择应可用。
4. 导入 SVG，编辑并另存一份，导出 JSON。重启后检查预设、配色、置顶和历史。勿用唯一一份作品测试删除。

新增回归用例请优先复用 [tests.support](support.py) 或 [浏览器测试基类](browser/harness.py)。单元和集成测试应隔离真实输入与用户文件。提交问题前请移除日志中的私人路径和坐标。
