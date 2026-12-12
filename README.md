# ncmp

ncmp(NetEase Cloud Music Partner/网易云音乐合伙人)

基于 Python 的网易云音乐-音乐合伙人任务脚本，支持本地运行和 GitHub Actions 自动执行。

## 功能特点

- 全自动完成音乐合伙人日常任务
  - 完成每日5个基础任务
  - 完成每日7个额外评分任务
- 便捷的部署方式
  - 支持本地手动运行
  - 支持 GitHub Actions 自动执行
- 完善的通知机制
  - Cookie 失效自动发送邮件提醒
- 一次配置持续使用
  - 支持自动登录账号并刷新Cookie，基于[pyncm](https://github.com/mos9527/pyncm)库

## 使用前准备

如果你从来没有接触过GitHub Actions以及Cookies相关的网络知识，请戳[ncmp 使用指北](https://blog.nyaashino.com/post/ncmp_quickstart)。

### 获取网易云音乐 Cookie

1. 登录[网易云音乐网页版](https://music.163.com/)
2. 打开浏览器开发者工具（F12）
3. 切换到 Network（网络）选项卡
4. 刷新页面，在请求中找到 cookie 中的 `MUSIC_U` 和 `__csrf` 值

### Cookie自动刷新配置（可选）

为了让Cookie自动刷新功能正常工作，您需要创建一个具有特定权限的GitHub Personal Access Token (PAT)。以下是详细步骤：

#### 1. 创建GitHub Personal Access Token

1. 登录您的 GitHub 账号
2. 访问 [Token设置页面](https://github.com/settings/tokens)
3. 点击"Generate new token" > "Fine-grained tokens" or "Generate new token (classic)"
4. 在"Note"字段给您的Token起一个描述性名称，如"NCMP Cookie Refresh"
5. 设置 Token 有效期

#### 2. 选择正确的权限范围

您只需要为 Token 配置最小必要的权限。
如果使用 Fine-grained tokens（更精细的权限控制）:

1. 选择只对您的ncmp仓库有效
2. 在 Repository permissions 中将 `Actions` 下的 `Secrets` 设为 `Read and write`

如果使用 Generate new token (classic):

请选择 `repo` 权限。`codespace:secrets` 不是更新 GitHub Actions Secrets 所需的权限。

无论使用哪种 Token，都需要将 Token 保存为当前仓库的 Actions Secret `GH_TOKEN`。
工作流中的 `GITHUB_TOKEN` 不会自动替代 `GH_TOKEN`，也不能替代具备 Secrets 写权限的个人访问令牌。

#### 3. 保存Token

1. 滚动到页面底部，点击"Generate token"
2. **立即复制生成的token**（离开页面后将无法再次查看）
3. 将复制的token添加到您fork的ncmp仓库的GitHub Secrets中，命名为`GH_TOKEN`

#### 4. 添加额外的自动刷新Cookie所需Secrets

在仓库的Secrets中添加以下内容：

- `NETEASE_PHONE`: 您的网易云音乐账号手机号
- 网易云音乐账号密码（2选1，强烈建议使用MD5加密密码）
  - `NETEASE_PASSWORD`: 明文密码
  - `NETEASE_MD5_PASSWORD`: MD5加密密码
- `GH_TOKEN`: 刚才创建的GitHub Token

#### 5. 启用自动刷新工作流

- 确保仓库中`.github/workflows/refresh_cookie.yml`工作流已启用
- 您可以在Actions页面手动运行"Cookie Refresh"工作流测试配置是否正确

### 配置邮箱通知（可选）

支持所有提供 SMTP 服务的邮箱，以下是常见邮箱的配置示例：

1. Gmail (推荐)

   ```json
   {
     "notify_email": "your.email@gmail.com",
     "email_password": "YOUR_APP_SPECIFIC_PASSWORD",
     "smtp_server": "smtp.gmail.com",
     "smtp_port": 465
   }
   ```

   注意：Gmail 需要开启两步验证并使用应用专用密码

2. QQ邮箱

   ```json
   {
     "notify_email": "your_qq@qq.com",
     "email_password": "YOUR_AUTH_CODE",
     "smtp_server": "smtp.qq.com",
     "smtp_port": 465
   }
   ```

   注意：需要在QQ邮箱设置中开启SMTP服务并获取授权码

## 使用方法

### 方式一：本地手动执行

1. 克隆仓库到本地：

   ```bash
   git clone https://github.com/ACAne0320/ncmp.git
   cd ncmp
   ```

2. 安装依赖：

   ```bash
   pip install -r requirements.txt
   ```

3. 复制并编辑配置文件：

   ```bash
   cp config/setting.example.json config/setting.json
   ```

4. 编辑 `config/setting.json`，填写以下配置：

   ```json
   {
     "Cookie_MUSIC_U": "YOUR_MUSIC_U_COOKIE",
     "Cookie___csrf": "YOUR_CSRF_TOKEN",
     "notify_email": "your.email@gmail.com",
     "email_password": "YOUR_APP_SPECIFIC_PASSWORD",
     "smtp_server": "smtp.gmail.com",
     "smtp_port": 465,
     "wait_time_min": 15,
     "wait_time_max": 20,
     "full_extra_tasks": false,  // 完成所有的额外任务，而不是只完成固定加分的7个
     "score": 3  // 评分策略：1=1-2分，2=2-3分，3=3-4分（默认），4=固定4分
   }
   ```

5. 运行测试脚本确认配置正确：

   ```bash
   python tests/test_auto_score.py
   ```

6. 运行主程序：

   ```bash
   python main.py
   ```

### 方式二：GitHub Actions 自动执行

1. Fork 本仓库到你的 GitHub 账号

2. 配置 GitHub Secrets：
   在你 fork 的仓库中，进入 Settings -> Secrets and variables -> Actions，添加以下配置：
   - `MUSIC_U`：网易云音乐 MUSIC_U Cookie
   - `CSRF`：网易云音乐 CSRF Token
   - `NOTIFY_EMAIL`：邮箱地址（可选）
   - `EMAIL_PASSWORD`：邮箱密码（可选）
   - `SMTP_SERVER`：smtp.gmail.com（可选）
   - `SMTP_PORT`：465（可选）
   - `WAIT_TIME_MIN`：最小等待时间（可选，默认15）
   - `WAIT_TIME_MAX`：最大等待时间（可选，默认20）
   - `FULL_EXTRA_TASKS`: 是否完成所有的额外任务 (可选，默认False)
   - `SCORE`：评分策略（可选，默认3）

3. 启用 GitHub Actions：
   - 进入仓库的 Actions 页面
   - 点击 "I understand my workflows, go ahead and enable them"
   - `Auto Score` 在 GitHub 上执行打分。云端每天按北京时间 01:07、05:23、11:37、18:47 尝试补跑，GitHub 可能延迟或丢弃定时事件。

### 每日 01:00 触发与补跑

希望尽量在北京时间 01:00 发起任务时，请在 Windows 上用当前用户登录 GitHub，确保 Git 可以访问自己的 fork 并有权触发 Actions。在仓库根目录运行以下命令。升级旧版计划任务也需要重新运行一次。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_score_task.ps1
```

- 电脑开机、联网且用户已登录时，`ncmp Auto Score` 每天 01:00 请求 GitHub 运行。电脑休眠时不会被唤醒。GitHub 排队及实际打分仍需时间。
- 01:10、01:30、02:30、06:30、10:30、14:30、18:30、22:30 和登录后再检查。已排队或运行中就等待。当天已有 3 次手动或本机触发记录后，本机停止提交，云端定时补跑仍可运行。
- 当天 01:00 起，`main` 分支首次成功后跳过后续自动评分。Cookie 无效、基础评分未完成或额外评分失败会使任务失败。需要忽略时间和成功记录时，可在 Actions → Auto Score → Run workflow 勾选 `force`。

可用下面的命令只读检查当天状态。日志在 `logs/dispatch.log`，`due` 表示待执行，`pending` 表示等待中，`done` 表示已有成功记录，`limit` 表示已达到本机提交上限。云端运行摘要也会显示检查结果。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dispatch_auto_score.ps1 -CheckOnly
```

### 每周公开 Index 歌单

`Weekly Liked Index` 会在 `Refresh Cookie` **成功更新** `MUSIC_U` / `CSRF` 之后自动运行：

1. 使用刚写入 Repository secrets 的登录态。
2. 读取当前账号的「我喜欢的音乐」。
3. 按曲名在 Windows 字体下的显示宽度排序。
4. 新建一个**公共可见**歌单，默认名为 `Index 2026-W34`（按北京时间的 ISO 周）。
5. 删除同一个账号里更早的 `Index YYYY-Www` 歌单，只保留刚创建的这一份。

曲名默认通过 Windows DirectWrite 排版，以微软雅黑为主字体，缺少的韩文、特殊符号等由系统自动选择回退字体。按整句排版后的**水平可见宽度**从短到长排序：保留组合记号、变体选择符和 emoji 连接符，向上、向下叠加的装饰不会按字符数累加宽度，实际伸到左右的部分会计入。默认测量只依赖 Windows 系统组件，无须额外安装 Python 排版库。

不同客户端的字体、字重和字体回退规则不同，两首曲目的相对宽度可能互换，因此**同一份歌单无法保证在所有客户端都严格从短到长**。这里测量的是完整歌名，不含客户端额外展示的翻译、音质标识或省略号。默认以 Windows 的字体环境为基准；更换运行环境或字体后，宽度和顺序可能变化。

可用 `--font-family "Microsoft YaHei" --font-size 16` 指定已安装的主字体和字号；`weekly_index.py` 也支持这些参数，以及 `FONT_FAMILY` 环境变量。本地导出文件可直接预览：

```powershell
python ncmsort.py tracks.json --rule name-length -o sorted_playlist.json
```

JSON 输出中的 `_sort_metric: "display_ink_width_px"` 和 `_sort_value` 记录可见宽度（96 DPI 下的像素单位）。Windows 默认模式不会再把终端字符格数冒充像素宽度。其他系统可在 `ncmsort.py` 中显式使用 `--font-file /path/to/font.ttf`（需安装 Pillow，但单字体测量缺少系统回退，仅作近似），或选择 `--length-metric chars`。

请先确保 `Refresh Cookie` 工作流已启用，并且仓库 Secrets 里已有可用的 `MUSIC_U`、`CSRF`。也可以在 Actions 页面手动运行 `Weekly Liked Index`。

本地预览（不会创建歌单）：

```powershell
$env:MUSIC_U="你的 MUSIC_U"
$env:CSRF="你的 __csrf"
python weekly_index.py
```

确认无误后再创建：

```powershell
python weekly_index.py --apply
```

## 注意事项

- 目前仅对 Gmail/QQ邮箱 进行了验证，其他邮箱可能需要自行测试
- 邮箱密码为授权码，而非邮箱登录密码
- 任务提交默认添加了 15-20 秒的等待时间，避免被检测异常
- 网易云音乐的 Cookie 两周左右就会过期，建议配置邮箱以便及时收到失效通知
- Cookie 自动刷新使用了[pyncm](https://github.com/mos9527/pyncm)库进行登陆，如果使用明文会自动将密码进行md5加密
- Cookie 自动刷新会优先使用当前的 `MUSIC_U` 和 `CSRF` Cookie 刷新登录令牌，只有当前 Cookie 已失效时才回退到手机号密码登录
- 如果需要密码登录回退，`NETEASE_MD5_PASSWORD` 必须是当前密码的 32 位十六进制 MD5；也可以改用 `NETEASE_PASSWORD` 保存明文密码，由程序自动计算 MD5

## 声明

- 本项目仅供学习交流使用
- 不得用于商业用途
- 使用本脚本产生的一切后果由使用者自行承担

## 致谢

- [qinglong-sign](https://github.com/KotoriMinami/qinglong-sign)
- [CloudMusicBot](https://github.com/C20C01/CloudMusicBot)
- [NeteaseCloudMusicApi](https://github.com/Binaryify/NeteaseCloudMusicApi)
- [pyncm](https://github.com/mos9527/pyncm)

## 反馈

使用过程中如果有任何问题或者建议，欢迎在[Issues](https://github.com/ACAne0320/ncmp/issues)中提出，或者联系我

- 邮箱：[nyaashino@gmail.com](mailto:nyaashino@gmail.com)

如果觉得这个项目对你有帮助，欢迎给个 Star 支持一下~
