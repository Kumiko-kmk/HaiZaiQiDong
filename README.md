# 还在启动 · HaiZaiQiDong

[![Windows 测试与打包](https://github.com/Kumiko-kmk/HaiZaiQiDong/actions/workflows/windows.yml/badge.svg?branch=main)](https://github.com/Kumiko-kmk/HaiZaiQiDong/actions/workflows/windows.yml?query=branch%3Amain)
[![下载 Windows x64](https://img.shields.io/github/v/release/Kumiko-kmk/HaiZaiQiDong?label=Windows%20x64)](https://github.com/Kumiko-kmk/HaiZaiQiDong/releases/latest)

给《杀戮尖塔 2》画布用的 Windows 简笔画工具。选一张卡片，把悬浮线稿移到想画的位置，单击左键，程序就会用鼠标把图画出来。内置 20 个图案，也能手绘或导入自己的作品。

**[下载 Windows x64 发布版](https://github.com/Kumiko-kmk/HaiZaiQiDong/releases/latest)** · [使用最新版源码](#从源码运行) · [预设格式和示例](docs/PRESETS.md) · [反馈问题](https://github.com/Kumiko-kmk/HaiZaiQiDong/issues/new/choose)

| 绘制页 · 选图与预览 | 画布页 · 载入 SVG 后继续编辑 |
| --- | --- |
| ![按角色分类的卡片、查找按钮和预览入口](docs/images/preset-library.png) | ![画布载入仓库中的星光线稿，左侧为画笔、橡皮擦、撤销、重做和清空](docs/images/custom-canvas.png) |

## 第一次绘制

1. 在 Windows 10/11 x64 上完整解压发布页里的 `Windows-x64` 压缩包，保留 `_internal` 目录和同级文件，双击 `HaiZaiQiDong.exe`。运行打包版无需安装 Python。
2. 打开游戏画布，把工具窗口移到绘图区旁边。在「设置」中选择游戏用来画线的鼠标键，默认是**右键**。
3. 在「绘制」页滚轮选图，单击最前面的卡片进入预览。移动鼠标确定图案中心，用 `W` / `S` 缩放、`A` / `D` 旋转。
4. 确认整张图都在目标画布内，在工具窗口外**单击左键**开始。让程序控制鼠标直到画完。预览或绘制期间都可以**按物理右键取消**。

> **版本区别**　[已发布的 V1.1.0](https://github.com/Kumiko-kmk/HaiZaiQiDong/releases/tag/v2026.07.29) 启动时会请求管理员权限。下文和截图对应 `main`，默认以当前权限启动，新增了搜索、`Esc` 取消、JSON 导入导出和另存为等功能。想直接试用这些改动，可在 [main 的 Windows 构建](https://github.com/Kumiko-kmk/HaiZaiQiDong/actions/workflows/windows.yml?query=branch%3Amain+event%3Apush) 中打开一次成功运行，登录 GitHub 并下载页面底部的 `HaiZaiQiDong-Windows-x64`。构建产物保留 14 天。

## 操作速查

| 所在位置 | 操作 | 效果 |
| --- | --- | --- |
| 绘制页 | 滚轮、`↑` / `↓`、右侧分类 | 切换卡片。点后面的卡片只会选中它 |
| 绘制页 | `Ctrl+F` | 按名称、标签或 ID 查找，上下键选择，回车选中 |
| 选中卡片 | `Enter`、预览按钮或单击当前卡片 | 打开跟随鼠标的悬浮线稿 |
| 预览中 | `W` / `S`、`A` / `D` | 缩放范围 50%–200%，每次旋转 5° |
| 预览中 | 在面板外按下并松开左键 | 从松开处定位，用设置中指定的鼠标键画线 |
| 预览或绘制中 | 物理右键、`Esc` 或面板上的「取消」 | 退出预览或中止绘制。目标画布上已画出的部分会保留 |
| 画布页 | `B` / `E` | 切换画笔和橡皮擦 |
| 画布页 | `Ctrl+Z`、`Ctrl+Y` 或 `Ctrl+Shift+Z` | 撤销、重做。清空画布和载入 SVG 也可以撤销 |
| 画布页 | `Ctrl+S` | 保存新预设。编辑原图时可以选择「保存更改」或「另存为」 |

## 使用自己的图案

- **手绘**　在「画布」页按住左键画线，松开结束一笔。保存后会自动选中新卡片，单击预览即可使用。
- **SVG**　点「导入 SVG」，可以先试试[仓库自带的线稿](presets/data/lineart_star_scene.svg)。载入后仍是草稿，确认效果再保存。建议先把文字和引用的图形转换为路径。
- **JSON**　在「画布 → 管理预设」中导入、编辑、重命名、导出或删除。导入时遇到相同 ID 会保留旧文件并提示。可用[小山示例](docs/examples/mountain.json)练习导入。
- **编辑已有预设**　点「更改」载入原图，想保留原件就选「另存为」。在编辑中清空画布或导入 SVG，会改为保存新预设。切换页面会保留草稿，退出前请保存。

| 管理自定义预设 | 设置绘制键、置顶和配色 |
| --- | --- |
| ![导入 JSON、编辑、改名、导出和删除](docs/images/preset-manager.png) | ![置顶、左右键和五种预览配色](docs/images/settings.png) |

## 数据和备份

按 `Win+R`，输入 `%APPDATA%\HaiZaiQiDong`。**备份作品时复制整个 `presets\custom` 目录**，其中包含 JSON 和 `_previews` 下的缩略图。也可以用「导出」单独分享一个 JSON。

缩略图会跟随笔画内容更新。旧版只按 ID 命名的缩略图会保留在原处，卡片会用 JSON 中的笔画生成预览。

| 相对路径 | 内容 |
| --- | --- |
| `presets\custom\` | 手绘预设、已保存的 SVG 和导入的 JSON |
| `presets\data\` | 打包版同步的内置预设，升级时可能更新，请勿在此保存自己的作品 |
| `presets\backups\` | 新版打包程序同步内置预设时，先备份有差异或已下架的旧文件。需要恢复时可复制到其他目录，检查 ID 后用「导入 JSON」载入 |
| `settings.json` | 窗口置顶、绘制键和主题配色 |
| `logs\drawing-history.jsonl` | 绘制历史。界面显示最近 200 次，含状态、用时等信息 |
| `logs\runtime.log` | 启动、预览和输入异常的诊断日志 |

首次运行时，如果新数据目录尚不存在，程序会尝试复制旧的 `%APPDATA%\MouseSketchDrawer` 目录。遇到损坏或重复的预设会跳过并记录原因，源文件会保留。

## 常见问题

**窗口空白或打不开**　检查是否完整解压，以及是否安装了 [Microsoft Edge WebView2 运行库](https://developer.microsoft.com/microsoft-edge/webview2/)。使用新构建时要保留 EXE 旁的 `HaiZaiQiDong.exe.config`。请通过可信来源获取程序，遵循系统安全提示。

**能看到预览，落笔却没反应**　先核对目标窗口是否接受鼠标绘制，以及「绘制方式」是否选对。Windows 可能阻止普通进程向高权限窗口发送输入，推荐让两个程序都以普通权限运行。若目标确实需要管理员权限，确认来源后可以右键 EXE 选择「以管理员身份运行」，或用 `--admin` 启动。

**位置或大小不合适**　先按右键取消。把工具窗口移出绘图区，用线稿检查边界。首次尝试可在空白画布上使用简单图形。「历史」中悬停一条记录可看具体时间、绘制键和失败原因。

**需要反馈**　请提供版本、Windows 显示缩放比例和复现步骤。日志可能包含本机路径、图案名称和屏幕坐标，公开前请删去私人信息。

## 从源码运行

在 Windows 上安装 Git 和带 Tcl/Tk、pip 的 64 位 CPython。已在 3.10 至 3.15 上运行桌面测试，推荐使用负责打包验证的 3.12。在 PowerShell 中执行以下命令。

```powershell
git clone https://github.com/Kumiko-kmk/HaiZaiQiDong.git
cd HaiZaiQiDong
.\run.bat
```

首次运行会联网创建 `.venv` 并安装依赖。后续启动会检查版本。可用环境变量 `MOUSE_SKETCH_PYTHON` 指定创建虚拟环境的 Python 路径。

```powershell
.\.venv\Scripts\python.exe -m tests.run
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\build.ps1
```

构建结果在 `dist\HaiZaiQiDong\`，分发时保留整个文件夹。参见[测试说明](tests/README.md)了解浏览器、原生窗口和打包检查。

---

本项目是非官方玩家工具，与 Mega Crit 无隶属关系。程序使用全局输入监听和 Windows 鼠标输入，不读取游戏存档，也不向游戏进程注入代码。请在允许自动绘图的场景中使用。游戏名称和相关素材归各自权利人所有。
