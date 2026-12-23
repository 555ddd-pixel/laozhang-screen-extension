# 老张的屏幕拓展工具 — 把手机 / 平板变成电脑的无线副屏 / 扩展屏

一套完整可运行的「手机当副屏 / 扩展屏」软件：**电脑端服务 + 网页端（PWA）+ Android 原生 App + iOS 原生 App**，
支持 **WiFi 局域网、扫二维码、USB 有线** 三种连接方式、**同网自动发现免扫码**，支持 **触控 / 键盘反向控制电脑**，
并内置虚拟显示器驱动，可把平板变成 Windows 真正的**独立扩展屏（第二桌面）**。

![电脑端桌面窗口](docs/screenshots/gui.png)

<p><img src="docs/screenshots/panel.png" width="720" alt="网页控制台（左侧边栏 + 连接手机页）"></p>

<p><img src="docs/screenshots/panel-bg.png" width="720" alt="控制台 · 背景图页"></p>

<p><img src="docs/screenshots/panel-remote.png" width="720" alt="控制台 · 远程访问页"></p>

<p><img src="docs/screenshots/panel-guide.png" width="720" alt="控制台 · 使用说明页（分步引导 + 跳转按钮）"></p>

<p><img src="docs/screenshots/gui-guide.png" width="520" alt="桌面窗口 · 使用说明弹窗"></p>

<p><img src="docs/screenshots/mobile.png" width="720" alt="手机端页面（背景图 + 半透明毛玻璃）"></p>

> 1.5.5 新增：**老版本检测与自动更新**——启动后自动检查新版，**蓝奏云优先下载**（国内速度快，失败自动回退 GitHub 镜像），校验 sha256 后自动替换 exe 并以原参数重启；设备在线时延后到空闲再更新。桌面窗口左侧新增「检查更新」，网页控制台新增「版本更新」页，仓库根目录 `update.json` 为在线更新清单。
>
> 1.5.4 新增：**画面叠加电脑鼠标光标**——扩展屏 / 镜像推流中不再看不到鼠标，光标形状（箭头、手型、I 型等）与热点位置真实还原，按所在显示器叠加（光标在主屏时扩展屏画面不误画）；触摸反向控制时也能看到落点。
>
> 1.5.3 新增：**打开软件自动请求 UAC 管理员权限 + 启动后台自动安装内置虚拟显示器驱动**（解决部分电脑无法当成扩展屏：普通权限装不上驱动、等一会儿才出现扩展屏、切换无反馈等），桌面窗口与网页控制台自动识别新出现的扩展屏。
>
> 1.4.0 新增：**可换背景图（默认内置背景，可从相册/文件换图，支持 GIF 动图）** + **内容透明化**（整窗不透明，卡片为半透明玻璃层，完整露出背景图）。
>
> 1.5.2 新增：**软件内置「使用说明」分步引导**（控制台侧边栏 / 桌面窗口侧边栏 / 手机页「说明」按钮 / Android 与 iOS 连接面板「使用说明」），跟着步骤一步步完成扫码连接与异地远程访问。
>
> 1.5.1：控制台与桌面窗口改为**左侧边栏导航**，把「连接手机 / 画面与性能 / 背景图 / 远程访问 / 实时状态」拆成独立页面（不再全堆在一页）。
>
> 1.5.0 新增：**断线自动返回连接页**（不再卡在最后一帧远程桌面）+ **外网远程访问**（异地手机/另一台电脑浏览器也能控制本机，支持 Cloudflare 隧道 / 路由器 UPnP）。

> 原名 SecondScreen / 副屏；协议标识（`app: second-screen`、mDNS `_secondscreen._tcp`）与本机数据目录 `%LOCALAPPDATA%\SecondScreen` 保持不变，以兼容旧版 App 和已保存的偏好。

```
┌──────────────── 电脑端 (Windows / macOS / Linux) ────────────────┐
│  mss 抓屏 ──> JPEG(自适应画质) ──> WebSocket 二进制帧             │
│  输入注入线程 <── JSON 触控/键盘事件 (SendInput)                  │
│  HTTP: / (手机端页面)  /panel (电脑端控制台)  /qr.png  /ws        │
│  adb reverse: 手机 127.0.0.1:9471 ──USB线──> 电脑 9471          │
└───────────────────────────────────────────────────────────────┘
            ▲ WiFi 局域网 / 扫码              ▲ USB 数据线(adb reverse)
   ┌────────┴────────┐              ┌─────────┴──────────┐
   │ 手机浏览器 / PWA │              │ Android App (Kotlin)│
   │ Android & iOS   │              │ iOS App (Swift)     │
   └─────────────────┘              └────────────────────┘
```

---

## 一、目录结构

```
laozhang-screen-extension/
├─ 启动电脑端.bat            Windows 一键启动（优先启动 exe）
├─ build_exe.bat             重新打包电脑端 exe（PyInstaller）
├─ update.json              在线更新清单（主源=蓝奏云分享链接 + 提取码，mirrors=GitHub raw 镜像）
├─ start_pc.sh               macOS / Linux 启动脚本
├─ dist/                     编译成品
│  ├─ 老张的屏幕拓展工具.exe
│  │                                   电脑端桌面程序（单文件 v1.5.5，内嵌 adb + 虚拟显示器驱动）
│  ├─ 老张的屏幕拓展工具-1.5.5-release.apk  Android App（Release 签名，最新）
│  └─ 老张的屏幕拓展工具-1.5.5-debug.apk    Android App（Debug）
├─ pc/                       电脑端（Python）
│  ├─ app.py                 桌面程序入口（GUI + 服务一体，打包入口）
│  ├─ server.py              HTTP + WebSocket 服务、协议、输入事件分发
│  ├─ gui.py                 tkinter 原生界面（二维码/设置/USB/状态）
│  ├─ assets/icon.ico        应用图标
│  ├─ version_info.txt       exe 版本信息
│  ├─ requirements.txt       aiohttp / mss / Pillow / qrcode / zeroconf
│  ├─ drivers/vdd/           虚拟显示器驱动（MttVDD.inf/.dll/.cat + vdd_settings.xml）
│  ├─ core/
│  │  ├─ capture.py          抓屏 + 缩放 + JPEG 编码（双线程流水线，可选 DXGI）
│  │  ├─ injector.py         SendInput 鼠标/键盘注入（ctypes 零依赖）
│  │  ├─ discovery.py        UDP 9472 广播 + mDNS 发布（同网自动发现）
│  │  ├─ vdisplay.py         虚拟显示器（扩展屏）安装/切换/刷新率
│  │  ├─ adb_bridge.py       adb reverse USB 隧道（优先用 exe 内嵌 adb）
│  │  ├─ updater.py          老版本检测 / 蓝奏云解析下载（含 acw_sc__v2 应答）/ 校验 / 自动替换重启
│  │  └─ netutil.py          局域网 IP、端口、二维码
│  └─ web/
│     ├─ index.html / app.js / style.css / manifest / icon  手机端 PWA
│     └─ panel.html / panel.js                             电脑端网页控制台
├─ android/                  Android 原生工程（Kotlin，Gradle）
├─ ios/                      iOS 原生工程（Swift，XcodeGen project.yml）
├─ tools/                    发布脚本（lanzou_upload.py 蓝奏云上传 / release_update.py 生成并校验 update.json）
├─ docs/screenshots/        电脑端窗口 / 网页控制台截图
└─ tests/
   ├─ smoke_test.py          端到端测试（真实起服务 + WS 收帧 + 注入）
   ├─ extended_test.py       扩展屏（虚拟显示器）端到端测试
   ├─ exe_110_test.py        打包后 exe 端到端验收
   ├─ updater_test.py        更新器测试（mock 蓝奏云 + 清单解析 + 回退 + 状态机；SS_LZ_URL 可测真实链接）
   ├─ cdp_shot.py            Edge/Chrome 无头 + CDP 截图验证 UI
   └─ win_shot.py            截取桌面窗口（自测 GUI 用）
```

## 二、电脑端启动（60 秒）

**Windows 推荐：双击 `启动电脑端.bat`，或直接双击 `dist\老张的屏幕拓展工具.exe`。** 免装 Python、免联网，弹出原生桌面窗口。

桌面窗口包含：

- **左侧**：手机扫码二维码（300px，可点地址复制）、当前 WiFi 地址与口令、网络地址下拉切换、**同一局域网自动发现并连接（免扫码）**复选框、**USB 有线连接区块**（一键「建立 USB 隧道」，成功后自动弹出 USB 专用二维码小窗）。
- **右侧**：采集屏幕（带「主屏/扩展屏」标记）、输出宽度、帧率（默认「自动（跟随设备上限）」）、画质滑块、自动画质、允许反向控制，以及「切为扩展模式 / 打开显示设置」入口，实时生效；下方实时状态（在线设备 / 采集帧率 / 目标帧率 / 画面尺寸 / 编码耗时 / 发送帧率）。
- **启动时**自动用内嵌 adb 检测已授权的 USB 设备：有设备则自动建立 `adb reverse` 并弹出 USB 二维码，没有则显示提示，不影响 WiFi。
- 关闭窗口即停止推流、释放端口、清理 USB 隧道并退出。

> 首次运行 Windows 防火墙会弹窗（显示「老张的屏幕拓展工具」），请点 **允许**，否则手机连不上电脑。
> 首次运行如出现 SmartScreen 提示（exe 未购买代码签名），点「更多信息 → 仍要运行」。
> 运行日志在 `%LOCALAPPDATA%\SecondScreen\app.log`。

**源码 / macOS / Linux 启动：**

```bash
cd pc
pip install -r requirements.txt
python app.py          # 需要带 tkinter 的 Python（本机用 py -3.14 app.py）
# 或纯命令行 + 浏览器控制台（不依赖 tkinter）：
python server.py --open-panel
```

常用参数（exe 与源码通用）：

```bash
老张的屏幕拓展工具.exe --port 9471 --token ABC123 --fps 30 --quality 70
# --no-usb 启动时不自动检测 USB；--token 固定口令；--port 0=自动选空闲端口
# --no-update 启动时不自动检查/安装更新；--check-update 只检查更新并输出 JSON（有新版时返回码 2）
# --version 显示版本号后退出
```

> 仓库还保留网页版本机控制台 `http://127.0.0.1:9471/panel?token=XXXXXX`（与桌面窗口功能一致，通过 `server.py --open-panel` 使用；桌面 exe 已内置窗口，无需浏览器）。

## 三、手机端使用

### 方式 A：网页端 / PWA（推荐，Android + iOS 都能直接用，零安装）

1. 手机相机 / 微信扫一扫 **电脑控制台上的二维码** → 浏览器打开 `http://电脑IP:9471/?token=XXXXXX`（口令已带在链接里，自动连接）。
2. 横屏即用。Android Chrome 菜单「添加到主屏幕」、iOS Safari 分享「添加到主屏幕」后，就像独立 App 一样全屏运行。
3. 支持：单指=左键（点按/拖动）、长按 0.55s=右键、双指=滚轮、工具栏 `键盘/右键/Ctrl/Alt/Shift/Esc/Tab/Enter`、中文输入法（只发送上屏文字，拼音不会漏进电脑）。

> 手机与电脑必须同一局域网。连不上时先检查电脑防火墙，再确认用的是控制台「网络地址」里那个 IP（多网卡/VPN 时换一个试试）。

### 方式 B：Android 原生 App（Kotlin）— 已编译，可直接安装

**已编译好的安装包（本机实测构建）：**

- `dist/老张的屏幕拓展工具-1.5.5-release.apk`（Release 签名版，推荐）
- `dist/老张的屏幕拓展工具-1.5.5-debug.apk`（Debug 版，带调试信息）

安装：`adb install -r dist/老张的屏幕拓展工具-1.5.5-release.apk`，或把 APK 传到手机点开安装（需允许「安装未知来源应用」）。

自己重新编译（本机已验证通过）：

```bash
cd android
./gradlew assembleDebug      # 或 ./gradlew assembleRelease
# 环境：JDK 17+（本机 JDK 21）、Android SDK 34（platforms;android-34、build-tools;34.0.0）
# local.properties 里的 sdk.dir 指向本机 SDK，换机器时改成自己的路径或用 ANDROID_HOME
```

Release 签名信息：keystore 在 `android/keystore/release.keystore`，别名 `secondscreen`，store/key 口令均为 `secondscreen123`；
重新签名可用 `apksigner sign --ks android/keystore/release.keystore ...`（正式发布请换成自己的密钥）。

功能与网页端一致，另外：

- 工具栏「连接」→ 可**扫码**（ZXing）或手输地址+口令；
- App 内置同样的协议：`ws://host:port/ws?token=...`；
- 退出后台/断线后可点「连接」重连，上次的地址与口令会记住。

### 方式 C：iOS 原生 App（Swift）— 需 macOS / Xcode 编译

iOS 二进制必须由苹果的 Xcode + iOS SDK 链接生成，Windows 无法产出 `.app/.ipa`（这是平台限制，不是代码问题）。
本机已用 Swift 6.4.4 编译器对 `ios/SecondScreen/*.swift` 全部 7 个文件做了 `swiftc -parse` 语法校验，0 错误。

在 Mac 上编译（任选一种）：

```bash
# A. 一条命令：生成工程 + 编模拟器版（无需签名）
cd ios && chmod +x build_ios.sh && ./build_ios.sh --sim-only
# 编真机版（Bundle ID 如冲突改成自己的，TEAM_ID 为 Apple 开发者团队 ID）
TEAM_ID=你的TeamID ./build_ios.sh

# B. 手动
brew install xcodegen
cd ios && xcodegen generate
open SecondScreen.xcodeproj   # 选模拟器或真机 Run；真机需在 Signing 选自己的账号
```

没有 Mac：把仓库推到 GitHub，`.github/workflows/ios-build.yml` 会在 `macos-14` 上自动编译并产出未签名
`SecondScreen-unsigned.ipa`（在 Actions → 对应运行 → Artifacts 下载），用爱思助手 / Sideloadly / AltStore 重签即可装真机。

App 支持扫码（AVFoundation）与手输地址；注意 iOS 真机需在 `Signing` 里选自己的开发者账号。
不想折腾签名的话，直接用 **方式 A（Safari PWA）** 体验完全一样。

### 三种连接方式对照

| 方式 | 适用 | 步骤 | 地址 |
|---|---|---|---|
| WiFi / 扫码 | Android、iOS | 手机与电脑同一 WiFi，扫二维码 | `http://电脑IP:9471/?token=...` |
| USB 有线（Android） | Android | 手机开「开发者选项 → USB 调试」，数据线插电脑，手机点“允许”，在控制台点 **建立 USB 隧道**，再扫弹出的 **USB 二维码** | `http://127.0.0.1:9471/?token=...` |
| USB 有线（iPhone） | iOS | 用数据线连接并在 iPhone 上开启 **个人热点**（弹窗选“仅USB”），Windows 会出现一个 USB 网卡，控制台「网络地址」里会多出该 IP，选中后重新扫码 | `http://新IP:9471/?token=...` |

USB 有线（Android）说明：电脑端调用 `adb reverse tcp:9471 tcp:9471`，把手机本机的 `127.0.0.1:9471` 通过线缆转发到电脑的 9471 端口，所以不依赖 WiFi、延迟更稳。
需要电脑上有 `adb`（Android SDK platform-tools，或 `pip install adb` 后不包含二进制；推荐装 SDK platform-tools）。没有 adb 时控制台会明确提示，不影响 WiFi 使用。

## 四、触控手势与反向控制

| 手机操作 | 电脑效果 |
|---|---|
| 单指按下/移动/抬起 | 鼠标左键按下 / 拖动 / 松开（点一下就是单击） |
| 长按 0.55 秒不动 | 右键单击（带轻微震动反馈） |
| 双指上下滑动 | 鼠标滚轮（每 26dp 一格，单次最多 6 格） |
| 工具栏「右键」 | 在最后触点位置右键单击 |
| 工具栏「键盘」 | 呼出输入法：英文/数字直发，中文等输入法只发上屏文字；退格、回车、Tab、Esc 生效 |
| Ctrl / Alt / Shift 按钮 | 粘滞键：按一下保持按下，再按一下松开（断开连接自动释放） |
| 控制台取消勾选「允许手机触控」 | 只投屏，不接收任何反向控制 |

注入实现：Windows 用 `ctypes` 直接调 `SendInput`（`KEYEVENTF_UNICODE` 发文字，绝对坐标支持多屏/DPI），实测指针定位误差 ≤1px。

## 五、画质与性能

控制台（或 `--fps/--quality/--width`）可实时调整，无需重连：

- **输出宽度** 854 / 1024 / **1280 推荐** / 1600 / 1920 / 2560（按比例，整数倍缩放自动走 `Image.reduce`，最快）
- **帧率** **自动（跟随设备上限，默认）** / 30 / 45 / 60 / 90 / 120 / 144：选「自动」时 `fps=0`，目标帧率 = min(电脑屏幕刷新率, 接入设备上报的 `maxFps`)，无设备连接时按电脑屏幕刷新率跑
- **画质** 20–95（默认 70，1280×720 约 95KB/帧、30fps ≈ 2.8MB/s）
- **自动画质**：发送队列积压或流水线丢帧时自动压低画质 1.5 秒保帧率，稳定后缓慢恢复
- **采集后端**：默认 `mss`（GDI）；若装了 `dxcam`（`pip install dxcam`）会自动改用 DXGI Desktop Duplication，帧率更高
- 流水线：抓屏线程 + 编码线程解耦，单槽位只保留最新帧，**编码/网络跟不上时丢弃旧帧，延迟不累积**

本机（1920×1080 虚拟机，纯 CPU 软件渲染）实测：`mss` 抓屏 ~20ms，1280×720 BOX 缩放+JPEG ~10ms，流水线稳定 **30fps**；960×540 编码仅 ~3ms。

## 六、通信协议（自描述，便于二次开发）

- `GET /`：手机端页面；`GET /panel`：电脑端控制台；`GET /qr.png?ip=..|?usb=1`：二维码 PNG；`GET /status`：JSON 状态
- 背景图：`GET /bg`（当前背景，按文件头返回 `image/jpeg|png|gif|webp|bmp`，`?v=` 为版本号可缓存）、`POST /api/bg`（请求体=图片原始字节，≤64MB，头部校验格式，原子写入 `%LOCALAPPDATA%\SecondScreen\background`）、`DELETE /api/bg`（恢复内置默认背景）；`/status` 的 `bg:{custom,version,url}` 供各端轮询版本自动刷新
- `POST /api/settings`：`{monitor,width,fps,quality,auto_quality,input,ip,discovery,auto_pair}`（`fps=0` 为自动）
- 远程访问（外网）：`GET /api/remote` 查询状态；`POST /api/remote`：`{enabled, mode?: "auto"|"cloudflare"|"upnp"}` 开启/关闭；开启成功后 `remote:{enabled,active,busy,mode,kind,url,baseUrl,error,message,tokenRequired}` 写入 `/status`，`GET /qr.png?remote=1&token=...` 生成远程地址二维码。**远程访问激活期间，除 `/`、`/bg`、`/static/*` 外的全部接口（`/status`、`/panel`、`/qr.png`、`/api/*`、`/ws`）都要求口令**（`?token=` 或请求头 `X-SS-Token`），1 分钟内失败超过 20 次返回 429；关闭后恢复局域网免口令模式。
- `POST /api/display-mode`：`{mode: "extend"|"clone"|"internal"|"external"}`。`extend` 会自动保证虚拟显示器可用（未安装时自动装驱动）、切扩展并**自动把采集源切到扩展屏**，返回 `{ok,installed,refreshHz,selectedMonitor,extendedIndex,monitors,params}`；其他模式若当前采的是非主屏则自动回主屏
- `POST /api/usb`：执行 `adb reverse` 并返回结果
- `GET /ws?token=XXXXXX`（token 错误返回 403）：
  - 服务器 → 客户端：**二进制帧 = 单张 JPEG**；文本帧 `{"t":"meta","w":1280,"h":720,"input":true}`、`{"t":"pong","ts":...}`
  - 客户端 → 服务器（文本 JSON）：
    - `{"t":"m","a":"down|move|up|click|wheel|hwheel","x":0..1,"y":0..1,"b":"left|right|middle","d":滚轮格数}`
    - `{"t":"k","a":"tap|down|up","k":"enter|esc|tab|backspace|ctrl..."}`
    - `{"t":"text","text":"上屏文字"}`、`{"t":"mod","name":"ctrl","down":true}`、`{"t":"hot","k":"c","mods":["ctrl"]}`、`{"t":"release"}`
    - `{"t":"hello","maxFps":120,"device":"OPPO Pad","screenW":..,"screenH":..}` → 上报设备刷新率上限，服务器回 `{"t":"hello","ok":true,"fps":<目标>,"displayHz":165}`
    - `{"t":"ping","ts":毫秒}` → 服务器回 `pong` 用来算往返延迟
- 自动发现：UDP 9472 广播 `{"app":"second-screen","t":"discover"}` → 电脑应答 `{"t":"announce","port":9471,"ips":[..],"pair":true,"token":"..","name":"..","ver":"1.5.3"}`；同时以 mDNS 服务类型 `_secondscreen._tcp.local.` 发布（TXT: port/ver/pair/token）

## 七、测试与验证

```bash
# 1) 端到端：真实启动 server.py，HTTP/静态资源/鉴权/收帧/注入/ping 全链路
python tests/smoke_test.py

# 2) 用本机 Edge/Chrome 无头 + CDP 真实打开页面（需服务端在 9480 端口、口令 WEBTST）
python pc/server.py --no-gui --no-usb --port 9480 --token WEBTST
python tests/cdp_shot.py 9480 WEBTST tests/web_shot.png 844 390      # 手机端页面
python tests/cdp_shot.py 9480 WEBTST tests/panel_shot.png 1280 900 panel  # 电脑端控制台
```

本次交付的实测结果：`smoke_test.py` **13/13 通过**（30fps、JPEG 可解码、403 鉴权、路径穿越拦截等）；
无头浏览器实测手机端 `已连接 / 30fps / 2ms`、画面非黑像素 98.8%；控制台二维码、设置、USB 提示均正常；
SendInput 鼠标移动实测误差 ≤1px。

**1.0.0 桌面 exe 实测（旧版 `SecondScreen.exe`，31,654,355 字节，SHA-256 `f940bf43…99f4d`）：**

- 冷启动（单文件解包）约 3–5 秒，本次实测 2.86 秒内 HTTP/WS 服务就绪；窗口 940×716 居中、自绘图标、全部控件可见。
- 运行中 `/status`、`/qr.png`、`/`、`/panel`、`/static/*` 全部 200；错误口令 WS 返回 403；正确口令收到 `meta` + 1280×720 JPEG 帧（Pillow 可解码）、ping/pong 正常；连接期间在线数 1、断开归 0。
- 内嵌 adb 自动检测到真机（OPPO Pad Air2）并成功建立 `adb reverse tcp:9486 tcp:9486`，自动弹出 USB 二维码窗口；关闭窗口后 0.26 秒端口释放、弹窗关闭、`adb reverse --list` 清空。
- 源码回退（`py -3.14 pc/app.py`）同样通过；`tests/smoke_test.py` 13/13 回归通过。

**1.1.0 桌面 exe 实测（旧版 `SecondScreen.exe`，32,700,885 字节，SHA-256 `1e82b92d…7c001e`）：**

- 新增 `tests/exe_110_test.py` **23/23 通过**：`/status` 返回 `version=1.1.0 / displayHz=165 / target_fps=165 自动`；UDP 9472 `discover → announce`（port/token/name/ver 齐全）；mDNS 浏览到 `DESKTOP-69PU2VK-9491._secondscreen._tcp.local.`（TXT 含 port/ver/pair/token，说明 zeroconf 已打进 exe）；WS `hello(maxFps=60)` 回 `fps:60` 且 `/status` 立刻显示 `clientCap=60,target=60`，`hello(maxFps=144)` → `min(165,144)=144`，断开后回 165；固定 36fps → `target=36 自动=false`，改回 0 → 165；关闭发现后 UDP 无应答、重开恢复；`/api/display-mode` 非法参数 400；`/`、`/panel`、`/qr.png` 均 200。
- 修复：`Zeroconf().register_service()` 阻塞 ~1.7s+ 曾拖慢 exe 启动（采集器晚于 HTTP 就绪，导致首个 `hello` 得到 `fps:0`），已改为后台线程异步发布 mDNS；`target_fps/auto_fps` 统计改为设置变更时立即同步，无客户端时也准确。

## 八、常见问题

| 现象 | 处理 |
|---|---|
| 手机扫码后一直“连接中/重连” | 电脑防火墙未放行 Python；或手机与电脑不在同一网段（访客 WiFi/AP 隔离）；或选错 IP（控制台换一个网络地址重扫） |
| 提示口令错误 | 控制台右上角的口令在每次重启后会变（除非 `--token` 固定），重新扫最新二维码即可 |
| 点「建立 USB 隧道」提示未找到 adb | 安装 Android SDK platform-tools 并把 `adb.exe` 所在目录加入 PATH；手机需开启 USB 调试并点“允许” |
| iPhone 有线连不上 | iOS 不支持 adb reverse：用「USB 个人热点」方式，选控制台里新出现的 USB 网卡 IP |
| 控制台打不开 / 没弹窗 | 直接访问 `http://127.0.0.1:9471/panel?token=口令`（口令见命令行输出） |
| 画面卡顿 | 降低输出宽度或画质；保持“自动画质”开启；装 `dxcam` 启用 DXGI 采集 |
| macOS/Linux 反向控制无效 | 输入注入默认只完整实现 Windows；其他系统 `pip install pynput` 可启用降级注入 |

## 九、已知边界

- 视频编码用 JPEG 帧而非 H.264/WebRTC：实现简单、跨端一致、延迟低，但同画质下带宽高于 H.264（30fps 720p 约 3MB/s，5GHz WiFi 足够）。
- 电脑端桌面 exe 由 PyInstaller 单文件打包（Python 3.14 + tkinter，内含 aiohttp/mss/Pillow/qrcode/web 资源/图标/adb 三件套）；
  未做代码签名，首次运行可能触发 SmartScreen，属正常现象；重新打包运行 `build_exe.bat` 即可（产物覆盖 `dist\老张的屏幕拓展工具.exe`）。
  源码运行时需要带 tkinter 的 Python（本机为 `py -3.14`）；主环境 `python`（3.13）无 tkinter，走网页版控制台。
- 原生窗口的入口位于 `pc/app.py`（GUI + 服务一体），`pc/server.py --no-gui` 仍可作纯服务端使用。
- Android 原生工程已在本机实际编译通过（Gradle 8.7 + AGP 8.5.2 + Kotlin 1.9.24 + JDK 21 + compileSdk 34）：
  `assembleDebug`、`assembleRelease`、`lintVitalRelease` 均成功，APK 已通过 `apksigner verify`（v2/v3）与 `aapt2 dump badging` 校验；
  仅在未插真机的情况下未做真机安装运行验证。
- iOS 原生工程受平台限制无法在 Windows 上链接：本机仅完成 Swift 6.4.4 `-parse` 语法校验（0 错误）与人工 API 审查；
  需在 macOS 用 `ios/build_ios.sh` / Xcode 编译，或推送 GitHub 用内置 Actions 产出未签名 ipa。协议层与网页端完全一致。
- 未实现音频转发、剪贴板双向同步。虚拟显示器驱动已内置（见第十一节）：点「一键开启扩展屏」即可自动安装并切为扩展桌面，无需另装 IddSampleDriver / Spacedesk。

## 十、1.1.0 新增功能

1. **扩展屏**：新增 `/api/display-mode` 与界面入口（控制台「切为扩展模式」+「打开显示设置」，桌面窗口同理）。系统有第二块显示器（外接屏或虚拟显示器驱动）时，切到扩展模式后在「采集屏幕」里选择带「扩展屏」后缀的显示器即可；单屏机器会给出明确提示并保持镜像。
2. **自动帧率**：`--fps 0`（默认）与界面「自动（跟随设备上限）」。电脑端用 `EnumDisplaySettingsW` 读主屏刷新率（本机 165Hz），客户端通过 `hello.maxFps` 上报设备刷新率（Android `Display.Mode` 最高刷新率并 `preferredDisplayModeId` 切换、iOS `UIScreen.main.maximumFramesPerSecond`、网页 rAF 采样估算），目标帧率取两者较小值；设备断开后自动回到屏幕刷新率。
3. **同一局域网自动发现**：电脑端同时开 UDP 9472 应答/广播与 mDNS `_secondscreen._tcp`（需 `zeroconf`，未安装时 mDNS 自动跳过）；Android `DiscoveryManager`、iOS `LANDiscovery`（Bonjour）以及网页端都会自动搜索，发现后一键免扫码连接（电脑端「同一局域网自动发现并连接（免扫码）」可关闭，`--no-discovery` 亦可）。控制台/桌面窗口都会显示发现开关与状态。

## 十一、1.2.0：平板当真正的扩展屏（独立第二桌面）

1.1.0 只能镜像是因为 Windows 的“扩展桌面”必须有第二块显示器。1.2.0 内置开源虚拟显示器驱动 **Virtual Display Driver（VDD by MTT，`pc/drivers/vdd/`）**，点一次按钮即可把平板变成真正的扩展屏：

- **一键开启**：1.5.3 起打开软件时会自动请求 UAC 管理员权限并在后台安装好内置虚拟显示器驱动（无需等点击）；桌面窗口点「一键开启扩展屏」（单屏时显示）/「切为扩展模式」，或控制台点同名按钮。流程：检测虚拟显示器 → 没有则自动安装驱动（SetupAPI 安装到 `C://VirtualDisplayDriver`，需管理员）→ `DisplaySwitch /extend` → 等第二桌面出现 → **自动把采集源切到扩展屏** → 把虚拟屏刷新率提到 120Hz（支持 1920×1080 / 2560×1440 / 3840×2160 各档）→ 触控注入坐标同步切到扩展屏区域。
- **效果**：平板连上后看到的是从主屏向右延伸出的独立第二桌面（本机布局 1920×1080 主屏 + 1920×1080 虚拟扩展屏 = 3840×1080），不再是复制主屏；把窗口拖到平板那块屏，或用 `Win+Shift+←/→` 把窗口移过去；`Win+P` 可随时切回复制/扩展。
- **记住选择**：`%LOCALAPPDATA%\SecondScreen\prefs.json` 保存上次选的显示器 `unique_id`，重启后自动沿用扩展屏；无偏好时如果系统已经是扩展状态，默认采集扩展屏。
- **自动帧率**：读的是**被采集那块屏**的刷新率（主屏 165Hz / 虚拟扩展屏 120Hz），与设备 `hello.maxFps` 取小；虚拟屏 120Hz 时 120Hz 平板跑 120fps、60Hz 平板自动降到 60fps。
- **无管理员权限**或驱动被禁用时会给出明确提示，不影响扫码/镜像使用。
- 重新安装/卸载：驱动文件在 `C://VirtualDisplayDriver`，设备管理器「显示适配器」里的 **Virtual Display Driver** 可停用/卸载；虚拟屏分辨率/刷新率/数量改 `vdd_settings.xml` 后重启设备生效。

### 1.2.0 测试结果

- `tests/extended_test.py`（新建）**20/20 通过**：clone→extend 切换、扩展屏索引与 `virtual` 标记、自动切采集源、虚拟屏 120Hz、`hello` 回报 `displayHz=120 / fps=120`、`target_fps=120`、**像素级验证画面来自扩展桌面**（扩展屏放绿窗→帧内对应像素为绿；主屏放红窗→扩展屏帧内无红）、重启沿用扩展屏、clone 自动回主屏；并从零验证了 `install_vdd()` 自动装驱动（约 3 秒完成安装+扩展+120Hz）。
- `tests/exe_110_test.py`（1.2.0 exe）**23/23 通过**；`tests/smoke_test.py` 13/13 通过。
- 截图：`docs/screenshots/gui.png`（桌面窗口显示「屏幕 2 · 扩展屏 · 虚拟显示器」、提示「扩展屏已启用（虚拟显示器）→ 平板显示独立第二桌面」）、`docs/screenshots/panel.png`（控制台同款提示）。

## 十二、1.3.0：改名为「老张的屏幕拓展工具」并开源到 GitHub

- 软件整体更名为 **老张的屏幕拓展工具**：桌面窗口标题与 exe 文件名、网页端/控制台标题、Android 应用名（`strings.xml`）、iOS 显示名（`CFBundleDisplayName`）、版本信息资源、启动脚本与日志前缀（`[屏幕拓展]`）全部更新，版本号统一为 1.3.0。
- 保持兼容：WebSocket 协议、局域网发现报文里的 `app: "second-screen"`、mDNS 服务类型 `_secondscreen._tcp`、包名 `com.secondscreen`、本机数据目录 `%LOCALAPPDATA%\SecondScreen` 均未改，因此已装的旧版 Android App 仍可连接新版电脑端，已保存的扩展屏偏好也继续有效。
- 仓库地址：<https://github.com/555ddd-pixel/laozhang-screen-extension>（GitHub Actions `ios-build.yml` 可在 macOS 上自动构建未签名 ipa）。
- Release 成品：<https://github.com/555ddd-pixel/laozhang-screen-extension/releases/tag/v1.3.0>（`LaoZhang-Screen-Extension-1.3.0-Windows.exe`、`...-Android-release.apk`、`...-Android-debug.apk`；仓库 `dist/` 内为中文文件名同名文件）。
- 1.3.0 实测：`tests/exe_110_test.py` **23/23 通过**（新 exe 名、`version=1.3.0`、UDP/mDNS 发现、自动帧率 120Hz、发现开关、display-mode 校验）；`tests/extended_test.py` **20/20 通过**；`tests/smoke_test.py` **13/13 通过**；Android Release APK 重新签名（v2+v3），`aapt2 dump badging` 显示 `versionName='1.3.0' versionCode='3' application-label:'老张的屏幕拓展工具'`；桌面窗口与网页控制台截图见 `docs/screenshots/`。


## 十三、1.4.0：可换背景图（支持 GIF 动图）+ 内容透明玻璃卡片

1. **默认背景**：内置 `bg_default.jpg`（1024×1024，来自 Wallpaper Engine 创意工坊图标；`pc/assets/`、`pc/web/`、`android/.../drawable/`、`ios/SecondScreen/` 各一份），首次启动即显示，无需任何配置。
2. **换背景 / 动图**：电脑桌面窗口右上角「更换背景图 / 恢复默认」；网页控制台与手机页「更换背景图（支持 GIF 动图）」（自选图标或连接卡片底部入口）；Android 工具栏「背景」→ 从相册选图片/动图（`OpenDocument` `image/*`，API 28+ 用 `ImageDecoder` 得到 `AnimatedImageDrawable` 自动播放 GIF/WebP，自定义图复制到 `filesDir/custom_bg`）；iOS 工具栏「背景」→ 相册选图（GIF 由 `UIImage.images` 逐帧 + `CGImageSource` 帧时长播放，存 `Documents/custom_bg`）。
   - 背景按 **cover 居中裁剪铺满**，窗口缩放/横竖屏切换自动重算；支持 jpg / png / gif / webp / bmp，上限 64MB，非图片数据服务端返回 400。
   - 网页端自定义背景同时在浏览器 IndexedDB 缓存一份（换图后无需再上传，离线 PWA 也能显示），并与电脑端 `/bg` 版本号联动自动刷新。
   - 电脑端/Android 端检测到 `/status.bg.version` 变化（或本地重载）时自动热切换背景，不用重启。
3. **内容透明化（玻璃卡片）**：整窗不再整体透明，改为「背景图 + 半透明白色玻璃层」——桌面窗口用 Pillow 把卡片/子面板/按钮渲染为 RGBA 圆角玻璃（白色透明度由 `glass_alpha` 控制，默认 0.55，范围 0.20–0.90，高斯模糊投影），文字与控件在其上，**背景图完整显示**；点右上角「内容透明」弹滑块与预设（很透 25 / 半透 40 / 默认 55 / 不透明 90），写入 `prefs.json` 的 `glass_alpha` 持久化。网页端 `.card` 改为毛玻璃（`backdrop-filter: blur` + rgba），Android 连接面板 `#C712151B`、iOS 面板 alpha 0.8 同步更通透。
4. **1.4.0 实测**：
   - `tests/exe_110_test.py` **30/30 通过**（含新增 5 项：`/bg` 默认 534,096 字节 `image/jpeg`、`status.bg.custom=false`、POST GIF 后 `custom=true` 且 `/bg` 返回 `image/gif` 43 字节原样、DELETE 恢复默认、非图片数据 400；日志出现 `[背景] 已加载默认背景 / 已更新自定义背景图 / 已恢复默认背景图`）。
   - `tests/extended_test.py` **20/20 通过**、`tests/smoke_test.py` **13/13 通过**。
   - 桌面端截图验证（`docs/screenshots/gui.png` 默认 55% 玻璃；另测 25% 玻璃 + 4 帧 GIF 动图背景逐帧播放日志 `（动图 4 帧）`）；网页端 `/` 与 `/panel` 截图见 `docs/screenshots/mobile.png`、`docs/screenshots/panel.png`（面板显示「更换背景图（支持 GIF 动图） 当前：默认背景」）。
   - Android：`assembleDebug`、`assembleRelease`、`lintVitalRelease` 成功，Release APK 已用 `apksigner` 重签（v2+v3 校验通过），`aapt2 dump badging` 显示 `versionName='1.4.0' versionCode='4'`；iOS 端在 Windows 上无法编译，代码按现有结构新增 `Backgrounds.swift` 并接入 `ScreenView`/`ViewController`，需在 macOS 上 `./build_ios.sh` 验证。


## 十四、1.5.0：断线返回连接页 + 外网远程访问（电脑 / 手机任意浏览器）

### 1. 断线不再卡在远程桌面
- 问题原因：各端断开后仍保留最后一帧画面，且状态文字在画面下方被遮住、连接面板不自动弹出，看起来像「卡在电脑桌面」。
- 修复：
  - **网页端**：断线立即隐藏画面（露出背景图），弹出连接表单与口令/地址；手动断开直接回到连接表单；服务端异常断开时提示「连接已断开，正在自动重连…」，可点「停止重连」留在连接页，后台静默重连成功自动恢复画面；丢弃断线后在途的解码帧。
  - **Android**：`ScreenView.clearFrame()` 释放末帧并丢弃在途帧，断开/失败自动弹出连接面板（可重新搜索/扫码/连接），手动断开同样返回。
  - **iOS**：`ScreenView.clearFrame()` + `frameGen` 丢弃在途帧，`.disconnected` / `.failed` / 手动断开均回到连接面板并露出背景。
  - 截图为网页端手动断开后的连接页（背景图完整显示）：`docs/screenshots/mobile-disconnected.png`。

### 2. 外网远程访问（异地控制本机）
入口：**电脑桌面窗口顶栏「远程访问」** 或 **控制台（`/panel`）「远程访问（外网控制本机）」卡片**。
- 三种方式：
  - `auto`（默认）：优先 Cloudflare 快速隧道，失败自动回退 UPnP；
  - `cloudflare`：`cloudflared tunnel --no-autoupdate --url http://127.0.0.1:<port>`，得到 `https://xxx.trycloudflare.com/?token=口令`，**免路由器设置、可穿透运营商 CGNAT**；本机没有 `cloudflared` 时首次会自动从 GitHub 下载到 `%LOCALAPPDATA%\SecondScreen\bin\cloudflared.exe`（约 60MB，也可自行安装或设环境变量 `SS_CLOUDFLARED` 指定路径）；
  - `upnp`：纯标准库 SSDP 搜索路由器 IGD → `AddPortMapping` 映射 TCP 端口 → `GetExternalIPAddress` 得到 `http://公网IP:端口/?token=口令`；无需装任何工具，但要求路由器开启 UPnP 且有公网 IP（若检测到 100.64.x 等内网/CGNAT 地址会提示改用隧道）。
- 使用：开启后界面/控制台显示 **远程地址（可点击复制）+ 二维码**；异地手机扫码或任意电脑浏览器打开该地址，即进入与局域网相同的手机页面，可看画面并用触控/键盘反控本机；Android / iOS App 也可用「扫码连接」扫这个远程二维码（走 `wss://`）。关闭后立即拆除隧道/端口映射并终止 `cloudflared` 进程。
- 安全：远程访问激活期间服务端启用鉴权中间件，**除 `/`、`/bg`、`/static/*` 外的全部接口强制校验口令**（`?token=` 或 `X-SS-Token` 请求头；控制台已自动携带），`/api/*` 无法被匿名调用；1 分钟内失败超过 20 次返回 429。远程链接本身含口令，等同于控制凭据，界面已提示勿外传、不用时关闭。

### 3. 1.5.0 实测
- 新增 `tests/wan_test.py` **22/22 通过**：UPnP IGD 描述/公网 IP/错误码解析；假 cloudflared 隧道建立 → 地址正确、回调置位、关闭后进程被终止；真实 `server.py` 集成：初始免口令，开启后 `/status`、`/panel`、`/api/settings`、`/qr.png?remote=1` 无口令 403、带 `X-SS-Token`/`?token=` 200，`/` `/bg` `/static` 保持 200，WS 错口令 403 正确口令收到 meta，非法 mode / 缺 enabled 400，关闭后恢复免口令且假进程退出。
- 无头 Edge 实测：控制台远程卡片开启后显示「已开启（Cloudflare 隧道，HTTPS）」+ 地址 + 二维码 + 「关闭远程访问」；手机页连接成功、手动断开清屏回到连接表单、服务端断开自动显示「连接已断开，正在自动重连…」并可点「停止重连」。
- `tests/exe_110_test.py`（1.5.0 exe）**34/34 通过**（新增 4 项远程访问状态/非法参数检查）；`tests/extended_test.py` **20/20**；`tests/smoke_test.py` **13/13**。
- Android：`assembleDebug`、`assembleRelease`、`lintVitalRelease` 成功，Release APK 已重签（v2+v3），`aapt2 dump badging` 显示 `versionName='1.5.0' versionCode='5'`；iOS 改动（`clearFrame`）未在 Windows 编译，需 macOS 验证。
- 交付成品：`dist/老张的屏幕拓展工具.exe`、`dist/老张的屏幕拓展工具-1.5.0-release.apk`、`dist/老张的屏幕拓展工具-1.5.0-debug.apk`。


## 十五、1.5.2：左侧边栏，把功能分开

### 1. 网页控制台 `/panel`：左侧边栏 + 独立功能页
原来扫码连接、USB 隧道、背景图、远程访问和设置全部堆在长页面里，现在拆成左侧边栏导航，各功能互不干扰：
- **连接手机**：局域网扫码二维码、网络地址切换、USB 有线连接（adb reverse 隧道 + USB 二维码）
- **画面与性能**：采集屏幕 / 扩展屏、输出宽度、帧率、画质滑块、自动画质、触控反向、局域网自动发现
- **背景图**：当前背景预览条 + 更换背景图（支持 GIF 动图）/ 恢复默认 + 当前状态
- **远程访问**：外网接入方式、开启/关闭、远程地址（点击复制）+ 二维码 + 状态提示
- **实时状态**：在线设备、采集帧率、目标帧率、画面尺寸、编码耗时、采集后端
- 细节：当前页写入 URL hash（`#link` `#display` `#bg` `#remote` `#stats`），刷新后保留、可直接收藏某一页；浏览器标题带当前页名；窄屏（<860px）边栏自动变为顶部横向可滑动标签；控制台轮询/操作逻辑保持不变，所有 id 原样保留。
- 截图：`docs/screenshots/panel.png`（连接手机）、`panel-bg.png`（背景图）、`panel-remote.png`（远程访问）。

### 2. 桌面窗口 `pc/gui.py`：左侧功能边栏
顶栏原本一排「更换背景图 / 恢复默认 / 内容透明 / 远程访问」全部收进左侧竖向边栏（玻璃按钮）：
- 窗口默认 `1120×720`（最小 1100×690），内容整体右移给边栏让位，背景图仍整窗铺满；
- 「恢复默认背景」仅在自定义背景时显示（隐藏时按钮底不绘制、不可点）；
- 点击整块按钮区域即可打开对应弹窗（更换背景图文件选择、内容透明滑块、远程访问），鼠标悬停显示手形光标；
- 截图：`docs/screenshots/gui.png`。

### 3. 1.5.2 实测
- 无头 Edge 逐项点击控制台边栏：5 个页面切换 / hash 直达 / 标题更新 / 背景预览与状态正常，无 JS 报错；
- 桌面窗口截图 + 真实鼠标点击：内容透明弹窗、远程访问弹窗、更换背景图文件对话框均可由侧边栏打开并正常关闭；
- 回归：`tests/smoke_test.py` **13/13**、`tests/extended_test.py` **20/20**、`tests/wan_test.py` **22/22**、`tests/exe_110_test.py`（1.5.2 exe）**34/34** 全部通过；
- Android：`assembleDebug` + `assembleRelease` + `lintVitalRelease` 成功，Release APK 已重签（v2+v3 校验通过），`versionName='1.5.2' versionCode='6'`；iOS 工程版本同步为 1.5.2（build 6，Windows 未编译）；
- 交付成品：`dist/老张的屏幕拓展工具.exe`、`dist/老张的屏幕拓展工具-1.5.5-release.apk`、`dist/老张的屏幕拓展工具-1.5.5-debug.apk`。


## 十六、1.5.2：软件内置「使用说明」，跟着步骤一步步操作

### 1. 各端入口
- **电脑窗口**：左侧边栏新增「使用说明」，打开分步图文说明弹窗（可滚动）：同一 Wi-Fi 扫码连接 → 异地远程访问 → 控制台功能 → 常见问题；底部按钮「打开控制台」「去开启远程访问」「更换背景图」「关闭」，看完直接跳到对应操作。
- **网页控制台 `/panel`**：左侧边栏新增「使用说明」页，分 4 张卡片：三步连上手机、异地远程控制、常见问题、个性化；步骤内嵌跳转按钮（去「连接手机」看二维码 / 去「远程访问」开启 / 换背景图 / 调性能），支持 `#guide` 直达。
- **手机页面**：工具栏新增「说明」按钮（连上后也随时可看），断开/连接页也有「使用说明」链接；弹出分步说明浮层（同一 Wi-Fi 三步、外网远程、常见问题），「我知道了」关闭。
- **Android App**：连接面板底部新增「使用说明」按钮，弹窗展示同一 Wi-Fi 扫码 / 外网远程 / 常见问题 / USB 连接步骤。
- **iOS App**：连接面板底部新增「使用说明」按钮（与「关闭」并排），弹出分步说明。
- 截图：`docs/screenshots/panel-guide.png`（控制台使用说明页）、`gui-guide.png`（桌面窗口使用说明弹窗）、`mobile-guide.png`（手机页说明浮层）。

### 2. 1.5.2 实测
- 无头 Edge：控制台 `#guide` 页 / 侧边栏切换 / 5 个跳转按钮 / 标题同步正常，无 JS 报错；手机页连上后点工具栏「说明」弹出说明并正常关闭（6 步骤 + 4 常见问题）。
- 桌面窗口：`使用说明` 弹窗渲染、滚动、底部 4 个按钮完整显示；侧边栏 5 项（更换背景图 / 恢复默认背景 / 内容透明 / 远程访问 / 使用说明）布局正常。
- 回归：`smoke_test` **13/13**、`extended_test` **20/20**、`wan_test` **22/22**、`exe_110_test`（1.5.2 exe）**34/34** 全部通过。
- Android：`assembleDebug` + `assembleRelease` + `lintVitalRelease` 成功，Release APK 重签通过（v2+v3，`versionName='1.5.2' versionCode='7'`）；iOS 工程版本同步为 1.5.2（build 7，Windows 未编译）。
- 成品：`dist/老张的屏幕拓展工具.exe`、`dist/老张的屏幕拓展工具-1.5.5-release.apk`、`dist/老张的屏幕拓展工具-1.5.5-debug.apk`。


## 十七、1.5.3：启动自动提权（UAC）+ 自动安装虚拟显示器驱动

### 1. 解决的问题
部分电脑测试时无法把平板当成扩展屏，根因是：程序默认 `asInvoker`（普通权限）启动，UAC 下双击拿不到管理员令牌 → 内置虚拟显示器驱动装不上；以及点击后才装驱动、首次加载慢时 6 秒等待超时、`DisplaySwitch` 失败无提示。

### 2. 改动
- **启动自动获取 UAC 权限**：`pc/app.py` 启动时若检测到非管理员，调用 `vdisplay.request_elevation()`（`ShellExecuteW("runas", ...)`）弹出 UAC 并以管理员令牌重新启动自身（保留全部命令行参数、自动附加 `--elevated` 防循环；源码运行则重跑 `app.py`）。用户在 UAC 点「否」时返回码 5，程序继续以普通权限运行并在日志写明原因，不崩溃。`--no-elevate` / 环境变量 `SS_NO_ELEVATE=1` 供自动化测试跳过提权。
- **启动后台自动准备驱动**：`auto_prepare_driver()` 在线程中检查虚拟显示器驱动；已装直接复用并写日志「虚拟显示器驱动已就绪（无需安装）」；未装且已有管理员权限则自动调用 `vdisplay.ensure_driver()`（释放内置 `pc/drivers/vdd` 到 `C://VirtualDisplayDriver` 并用 SetupAPI 安装，无需联网下载），日志记录成功/失败具体原因；非管理员则明确提示。安装过程加 `RLock` 防止与手动点击并发重复安装。
- **更稳的扩展屏切换**：`install_vdd()` 等待适配器出现由 6s 放宽到 12s；`set_display_mode("extend")` 的扩展等待由 6s 放宽到 12s，并检查 `switch_mode()`，`DisplaySwitch.exe` 缺失/被组策略禁用时直接给出明确错误；`--elevated` 新进程直接进入主流程。
- **界面自动感知新扩展屏**：桌面窗口每 ~4 秒对比显示器拓扑（位置/分辨率/主屏/虚拟标记），后台装完驱动或系统切换扩展后自动刷新下拉与提示，不重置当前选择；网页控制台原本 700ms 轮询 `/status` 自动生效。
- 权限与驱动状态写入 `%LOCALAPPDATA%\SecondScreen\app.log`（如「权限：管理员」「虚拟显示器驱动已就绪」）。

### 3. 1.5.3 实测
- 新增 `tests/auto_driver_test.py` **15/15** 通过：驱动状态/幂等复用、未装自动安装成功/失败、UAC 取消（返回码 5）与成功（>32）、源码/打包模式命令拼装、启动后台流程 4 种分支、`DisplaySwitch` 失败报错；
- 回归：`smoke_test` **13/13**、`extended_test` **20/20**、`wan_test` **22/22**、`exe_110_test`（1.5.3 exe，含启动日志「权限：管理员」「虚拟显示器驱动」检查）**36/36** 全部通过；
- Android：`assembleDebug` + `assembleRelease` + `lintVitalRelease` 成功，Release APK 重签通过（v2+v3，`versionName='1.5.3' versionCode='8'`）；iOS 工程版本同步为 1.5.3（build 8，Windows 未编译）；
- 成品：`dist/老张的屏幕拓展工具.exe`、`dist/老张的屏幕拓展工具-1.5.5-release.apk`、`dist/老张的屏幕拓展工具-1.5.5-debug.apk`。
- 说明：真实 UAC 同意弹窗与干净机器首次驱动安装需在非管理员桌面环境验证（本机已是管理员且驱动已安装，自动安装分支由单元测试模拟覆盖）。


## 十八、1.5.4：扩展屏画面显示电脑鼠标光标

### 1. 原因与实现
`mss`（GDI BitBlt）与 DXGI 桌面复制拿到的只是桌面表面，**不含 Windows 硬件光标层（Overlay）**，所以推流到平板时看不到电脑鼠标（扩展屏尤其明显）。新增 `pc/core/cursor.py` 并在 `FrameProducer` 抓屏线程中对每帧叠加：

- `GetCursorInfo` 读取当前光标句柄、屏幕坐标、是否显示（`CURSOR_SHOWING`；不可见 / 全屏游戏隐藏时跳过）；
- `GetIconInfo` + `DrawIconEx` 把 `HCURSOR` 画进 32 位 DIB，转成 RGBA 小图（含热点偏移与抗锯齿透明边缘），按光标句柄缓存（上限 64 个，箭头/手型/I 型等切换不重复转换）；单色光标用“品红底 + 透明映射”兼容；
- 每帧按采集显示器 `rect` 换算位置：**光标在哪个显示器范围内才叠加到哪块屏的画面**（扩展屏与主屏互不干扰），`monitor=0` 全部屏幕同样适用；画面缩放时位置与光标尺寸按比例换算，负坐标 / 边缘自动裁剪；
- 任何一步失败都静默跳过，不影响正常推流；非 Windows 原样返回。无需改动 Android / iOS / 网页端，客户端直接能看到鼠标。

### 2. 1.5.4 实测
- 真实扩展屏验证：把系统鼠标移到扩展屏（虚拟显示器）坐标 `(2320, 400)`，扩展屏抓帧叠加后 144 个像素发生变化（32×32 光标图，alpha 0..255、144 个不透明像素）；同一时刻主屏帧叠加前后 0 像素变化（不串屏）；
- 新增 `tests/cursor_test.py` **9/9** 通过：光标提取（形状/热点/透明通道）、范围内叠加、范围外不叠加、左上负坐标裁剪、右下边缘不越界、光标不可见原样返回、`FrameProducer` 抓屏循环确实调用叠加；
- 回归：`smoke_test` **13/13**、`extended_test` **20/20**、`wan_test` **22/22**、`exe_110_test`（1.5.4 exe）**36/36**、`auto_driver_test` **15/15** 全部通过；
- Android：`assembleDebug` + `assembleRelease` + `lintVitalRelease` 成功，Release APK 重签通过（v2+v3，`versionName='1.5.4' versionCode='9'`）；iOS 工程版本同步为 1.5.4（build 9，Windows 未编译）；
- 成品：`dist/老张的屏幕拓展工具.exe`、`dist/老张的屏幕拓展工具-1.5.5-release.apk`、`dist/老张的屏幕拓展工具-1.5.5-debug.apk`。


## 十九、1.5.5：老版本检测与自动更新（蓝奏云优先，GitHub 兜底）

### 1. 实现
- **自动检查**：`pc/core/updater.py` 并发拉取更新清单（GitHub raw / jsDelivr / **GitHub contents API** / Releases API 四种来源，`SS_UPDATE_URL` 可指定私有清单），按数值逐段比较版本（1.5.10 > 1.5.9）；所有可用来源的结果里取**版本最高**的清单，同版本优先含蓝奏云链接的 `update.json`（避免仓库里残留的旧 Releases 记录盖过新版，也绕开 raw / jsDelivr 被墙时只剩 API 可达的情况）。启动约 2.5 秒后后台检查一次，之后每 6 小时一次；发现新版且开启自动更新时自动下载并替换。
- **下载顺序**：主源 `exe.url`（蓝奏云分享链接 + 清单里的 `pwd` 提取码）→ 失败自动切换 `mirrors`（GitHub raw 镜像）。蓝奏云解析：读分享页 `isngis` 签名 → 新版 `ajaxfile.php?file=<id>` / 旧版 `ajaxm.php` POST `downprocess` → 拼接直链；直链返回 `arg1` 反爬挑战页（含 gzip）时自动计算 `acw_sc__v2` cookie 重试（最多 5 轮），并处理 location/refresh 跳转。
- **校验与替换**：流式写入 `.part` 临时文件，校验文件大小 + sha256 + Windows PE 头（`MZ`），全部通过才原子改名；随后生成 GBK 编码 `apply_update.bat`（中文路径可靠），轮询旧进程退出 → 复制为 `<exe>.new` → `move /y` 原子覆盖 → 以原端口/口令/参数重新启动新版；启动时 `cleanup_leftovers()` 清理 `.new/.part/apply_update.bat/app-*.exe` 残留。源码运行（非打包 exe）只检测提示、不自动替换。
- **不打断正在使用的设备**：有手机/平板在线（`is_busy`）时不立即更新，提示「设备使用中，空闲后自动更新」，每 10 分钟重试；用户也可随时手动点「立即更新并重启」。
- **桌面窗口**（`pc/gui.py`）：左侧边栏新增「检查更新」——弹窗显示当前/最新版本、状态、下载进度条、更新说明，带「自动更新」开关（持久化到偏好 `auto_update`）与「检查更新」「立即更新并重启」「关闭」按钮；主界面状态行在新版可用时提示「新版本 vX 可用（左侧「检查更新」）」，重启更新时自动优雅退出。
- **网页控制台**（`pc/web/panel.html` + `panel.js`）：顶部版本徽标旁新增「新版本」胶囊按钮，侧边栏新增「版本更新」页（当前/最新版本、状态、进度条、说明、下载源、自动更新开关、检查更新/立即更新并重启）；接口 `GET /api/update`、`POST /api/update {auto}`、`POST /api/update/check`、`POST /api/update/apply`，`/status` 增带 `update` 字段。
- **命令行**：`--no-update` 关闭启动自动检查/更新；`--check-update` 只检查并打印 JSON（有新版返回码 2）；`--version` 打印版本号；更新过程写入 `app.log`（`[更新] …`）。
- **发布工具**（`tools/`）：`lanzou_upload.py` 读取本机蓝奏云客户端登录态（`%APPDATA%\lanzouClient\Local Storage\leveldb` 的 `my-cookie-jar`）完成上传 / 取提取码 / 删除 / 列文件；`release_update.py --version 1.5.5 --notes "…"` 自动上传 exe 与 APK 到蓝奏云 → 写出仓库根目录 `update.json` → 用内置更新器按清单真实下载校验（失败自动回滚删除已上传文件）。

### 2. 1.5.5 实测
- 新增 `tests/updater_test.py` **102/102** 通过（本地 mock HTTP：版本比较、清单解析含 Releases API 与 contents API base64 包装、旧 Releases 先返回/同版本竞争时仍选中 `update.json`、蓝奏云新旧接口与提取码校验、明文/gzip 挑战页自动应答、sha256/大小不一致清理、蓝奏云失效回退 GitHub 镜像、非 PE 文件拒绝、批处理内容与参数转义、状态机/设备占用延后/失败降级/后台线程、残留清理）；
- 真实蓝奏云链路：`release_update.py` 上传 exe（34.1MB）与 APK 到蓝奏云并取提取码，按 `update.json` 用内置更新器真实下载 exe，自动应答 `acw_sc__v2` 挑战，sha256 `a012a704…ffba` 与本地成品一致，APK 直链解析通过；重新发布同版本时自动删除蓝奏云上的旧上传文件；
- exe 验收：`exe_110_test`（1.5.5 exe）**52/52** 通过（新增 15 项：`/status.update` 字段、`/api/update` 读写与参数校验、控制台版本更新页、本地 mock 清单下的 uptodate / available / 下载失败降级且原 exe 未被改动、日志记录）；
- 回归：`smoke_test` **13/13**、`extended_test` **20/20**、`wan_test` **22/22**、`cursor_test` **9/9**、`auto_driver_test` **15/15** 全部通过；
- Android：`assembleDebug` + `assembleRelease` + `lintVitalRelease` 成功，Release APK 重签通过（v2+v3，`versionName='1.5.5' versionCode='10'`）；iOS 工程版本同步为 1.5.5（build 10，Windows 未编译）；
- 线上清单实测：本机网络 raw.githubusercontent.com / cdn.jsdelivr.net 均 SSL 被阻断，仅 api.github.com 可用；修复前被旧 Releases v1.3.0 盖过，修复后 `--check-update` 0.6s 返回 latest 1.5.5 / available=true（来源 contents API，蓝奏云链接 + 提取码正确）；
- 成品：`dist/老张的屏幕拓展工具.exe`、`dist/老张的屏幕拓展工具-1.5.5-release.apk`、`dist/老张的屏幕拓展工具-1.5.5-debug.apk`、`update.json`（exe 蓝奏云 `https://wwbdk.lanzouv.com/iqCab4kl91ja` 提取码 `bkqx`；APK 蓝奏云 `https://wwbdk.lanzouv.com/iUs2u4kl91of` 提取码 `dn9f`）。
