# 3Nation 登录机器人 (3nation-login-bot)

自动登录 **3nation.ir** Flutter Web 游戏的机器人，带本地 Web 登录控制台（UI），支持 Ubuntu 一键部署。

> 仅用于自动化操作本人自己的账号，请遵守目标网站的服务条款。

## 工作原理

3nation.ir 是 Flutter Web (WASM) 应用，整个界面渲染在 `<canvas>` 上，无法使用 DOM 选择器操作，因此本项目采用：

1. **页面加载前注入 localStorage**：`flutter.pref_render_lite = '1'` 启用轻量级渲染器，避免低配机器在 WASM 编译阶段卡死；
2. **截图 + 鼠标坐标**：按固定视口尺寸点击用户名框 / 密码框 / 登录按钮；
3. **键盘输入**：填写账号密码并回车提交，全程自动截图留档。

## 功能特性

- 自动打开 Chromium 并加载 `https://3nation.ir/play/`
- 本地 Web 控制台（登录 UI）：在线填写账号、一键启动/停止任务、实时查看运行日志与最新截图
- 坐标校准工具：一键生成截图与坐标拾取器，适配任意分辨率
- 支持环境变量传账号（不落盘存密码）

## 目录结构

```
3nation-login-bot/
├── bot.py               # 核心: Playwright 自动登录流程 + 坐标校准工具
├── ui/
│   ├── app.py           # Flask Web 控制台后端
│   └── templates/
│       └── index.html   # 登录 UI 页面
├── config.example.json  # 配置模板 (仓库中唯一入库的配置文件, 不含凭据)
├── requirements.txt     # Python 依赖
├── install.sh           # Ubuntu 一键安装
├── run.sh               # 启动 Web 控制台
├── config.json          # 本地运行配置 (install.sh 自动生成, 已 gitignore 不入库)
└── screenshots/         # 运行过程截图 (自动生成, 已 gitignore)
```

## Ubuntu 快速开始

```bash
git clone https://github.com/amirabrand/3nation-login-bot.git
cd 3nation-login-bot
chmod +x install.sh run.sh
./install.sh          # 安装系统依赖 + Python 虚拟环境 + Chromium
./run.sh              # 启动 Web 控制台
```

然后浏览器打开 **http://localhost:5000**（登录 UI）：

1. 填写用户名/密码并保存（首次使用 `config.json` 为空模板，凭据只存在你自己电脑上）；
2. 点击「开始登录」；
3. 右侧实时查看运行日志与最新截图，结束后用 `screenshots/04_after_login.png` 确认是否成功进入游戏。

## 命令行方式（不用 UI）

```bash
source .venv/bin/activate
python bot.py              # 按 config.json 自动登录
python bot.py --headed     # 显示浏览器窗口
python bot.py --debug      # 保存更多过程截图
python bot.py --calibrate  # 生成校准截图 + 坐标拾取工具
```

也可用环境变量传账号（避免写入文件）：

```bash
T3N_USERNAME=你的用户名 T3N_PASSWORD=你的密码 python bot.py
```

## 坐标校准（重要）

游戏界面渲染在 canvas 上，机器人按**固定视口（默认 1280x800）内的像素坐标**点击控件。默认坐标为估计值，若点击位置不准：

```bash
python bot.py --calibrate
```

然后用浏览器打开 `screenshots/calibrator.html`，加载 `screenshots/calibrate.png`，依次点击「用户名框 → 密码框 → 登录按钮」，把得到的坐标填入 `config.json` 的 `click_positions` 即可。

## 常见问题

| 问题 | 处理 |
| --- | --- |
| 页面一直白屏 / 卡死 | 机器人已自动注入 `flutter.pref_render_lite = '1'` 轻量渲染器；机器内存小于 4GB 时建议调大 `flutter_wait_seconds` |
| 点到了错误位置 | 重新执行 `python bot.py --calibrate` 校准坐标 |
| 登录后没有反应 | 查看 `screenshots/04_after_login.png`；也可能密码错误或服务器维护中 |
| 端口 5000 被占用 | 修改 `ui/app.py` 最后一行的 `port=` |
| 前台想看浏览器画面 | 启动时勾选「无头模式」为关闭，或命令行加 `--headed` |

## 安全提示

- `config.json`（含账号密码）已加入 `.gitignore`，**不会被提交到仓库**；仓库只保留不含凭据的 `config.example.json` 模板；
- 也可改用环境变量 `T3N_USERNAME` / `T3N_PASSWORD`，账号密码完全不落盘；
- ⚠️ 由于 `config.json` 曾短暂出现在本仓库的历史提交中（2026-12-04 约 14 分钟），**强烈建议尽快修改游戏账号密码**；
- Web 控制台只监听 `127.0.0.1`，不要暴露到公网。

## 技术栈

Python 3.10+ / Playwright / Flask / Chromium headless
