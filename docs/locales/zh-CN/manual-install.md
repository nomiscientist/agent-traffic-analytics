# 手动安装 AgentCake

[English](../../manual-install.md) · **简体中文**

本指南介绍如何不借助编程智能体，自己安装 AgentCake。如果想让编程智能体替你安装，请把 README [安装](README.md#安装)一节中的说明粘贴到 Claude Code 或 Codex 中。

我们推荐把 AgentCake 装在服务器上：装在服务器上，可以收到你网站所有访客的信息。在你自己的电脑上，AgentCake 只记录这台电脑上的访问，例如你访问自己在这台电脑上运行的网站，收不到你网站访客的任何数据。本指南先在电脑上安装 AgentCake，再装到服务器上。

## 开始之前

你需要一台 Mac、Linux 电脑，或者 Windows 10 或 11 电脑。电脑上要有 uv，或者 Python 3.11 或更高版本。

在 Windows 上，请在 Windows 自带的 PowerShell 中运行本指南的命令。如果某一步给出了 Windows 的命令，请运行那一条。其他命令中：

- 请把 `curl` 换成 `curl.exe`。
- `~` 是你的个人文件夹，例如 `C:\Users\<name>`。请把它换成 `$env:USERPROFILE`，并给整个路径加上双引号，例如把 `~/.cake` 换成 `"$env:USERPROFILE\.cake"`。
- 要清空一项设置，请把 `""` 换成 `' '`，也就是单引号中间加一个空格。

要检查是否装有 uv，请在终端中运行以下命令：

```sh
uv --version
```

如果显示了版本号，就可以用 uv 安装。如果没有，请检查 Python：

```sh
python3 --version
```

在 Windows 上，即使装有 uv，也请检查 Python，并用以下命令代替 `python3 --version`。它会列出已安装的每个 Python 的版本和路径：

```powershell
py -0p
```

如果显示 Python 3.11 或更高版本，或者在 Windows 上列出了 3.11 或更高的版本，就可以用 Python 安装。在 Windows 上，如果两者都有，请用 Python 安装：智能应用控制（Smart App Control）开启时，会阻止 uv 下载的 Python。如果两者都没有，请安装其中一个：

- [uv](https://docs.astral.sh/uv/getting-started/installation/)，它会下载 AgentCake 需要的 Python。使用 Homebrew 时，运行 `brew install uv`。
- [Python](https://www.python.org/downloads/)。在 Windows 上，请安装 [Python 安装管理器（Python install manager）](https://www.python.org/downloads/windows/)，然后运行 `py install 3.14`。

### 费用

AgentCake 是免费的开源软件，采用 MIT 许可证。

要记录公开网站的访问，AgentCake 需要运行在一台 Linux 服务器上：1 个 vCPU、1 GB 内存、20 到 30 GB 磁盘。你的网站留在原来的地方。下表是各家服务商内存为 1 GB、带公网 IPv4 地址的最便宜方案：

| 服务商 | 方案 | 每月价格 |
|---|---|---|
| [Oracle Cloud](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) | Always Free 虚拟机 | $0 |
| [Google Cloud](https://cloud.google.com/free/docs/free-cloud-features#compute) | 免费的 e2-micro 虚拟机 | $3.65 |
| [Vultr](https://www.vultr.com/pricing/) | Regular Performance | $5 |
| [Akamai Linode](https://www.linode.com/pricing/) | Nanode 1 GB | $5 |
| [Hetzner Cloud](https://www.hetzner.com/cloud/regular-performance) | CPX02（赫尔辛基） | €5.49 |
| [DigitalOcean](https://www.digitalocean.com/pricing/droplets) | Basic Droplet | $6 |
| [Amazon Lightsail](https://aws.amazon.com/lightsail/pricing/) | Linux 实例（含 IPv4） | $7 |
| [Amazon EC2](https://aws.amazon.com/ec2/pricing/on-demand/) | t4g.micro（含磁盘和 IPv4） | $12.18 |

以上价格取自各服务商的网站或公开价目表，日期为 2026 年 11 月 20 日。价格可能会变。出处是[托管参考](../../hosting.md#server-costs)（英文）。那里同一张表下面的说明写明了每个价格包含什么。例如，Google Cloud 的价格是 IPv4 地址的费用；Oracle 可能会收回闲置的服务器。

有些情况还有其他费用。以下价格的出处和日期同上：

- 域名。如果 AgentCake 用的是你网站域名下的子域名，例如 `cake.example.com`，需要多加一条 DNS 记录，不收费。在 Cloudflare Registrar 新注册一个 .com 域名，每年 $11.17，即每月 $0.93。
- 建站平台的方案。如果你现在的方案不允许添加 script 标签，升级每月 $4 到 $17，按年付费。例如，免费网站升级，WordPress.com 每月 $4，Wix 每月 $17。

全部费用请参阅 [What AgentCake costs](../../hosting.md#what-agentcake-costs)（英文）。

## 在电脑上安装 AgentCake

如果你的电脑上已经装了 AgentCake，请先用 `--version` 运行你平时用的命令，例如 `agentcake --version`；如果用的是单文件版本，例如 `python3 ~/agentcake/agentcake.pyz --version`。在 Windows 上，单文件版本的命令以 `&` 和 `python.exe` 的路径开头，见[第 2 步](#2-安装-agentcake)。本指南中凡是写着 `agentcake` 的地方，都改用这个命令。如果它显示 `agentcake 0.6.7`，也就是本指南的版本，请跳过第 1 步和第 2 步。如果它显示的版本更旧，请改为按照[升级 AgentCake](#升级-agentcake)操作。如果它显示的版本更新，请改为按照那个版本的指南操作。

如果你删除过以前的 AgentCake，但保留了它的数据文件夹，请在启动 AgentCake 之前先复制这个文件夹，做法见[升级 AgentCake](#升级-agentcake)的第 4 步。新版本打开数据库时，会把数据库更新到最新。

### 1. 下载并校验 AgentCake

新建一个空的文件夹来存放下载文件，例如 `~/agentcake`，并在终端中打开它。本步骤的命令都在这个文件夹中运行。

在 Windows 上，请把这些命令中的 `curl` 换成 `curl.exe`。

先下载校验文件：

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/SHA256SUMS
```

使用 uv 时，下载 wheel 文件：

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/agentcake-0.6.7-py3-none-any.whl
```

使用 Python 时，改为下载单文件版本：

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/agentcake.pyz
```

如果之后要配置服务器，再下载发行版压缩包：

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/agentcake-0.6.7.tar.gz
```

然后校验下载的文件：

```sh
shasum -a 256 -c SHA256SUMS --ignore-missing
```

如果 Linux 上没有 `shasum`，请改为运行以下命令：

```sh
sha256sum -c SHA256SUMS --ignore-missing
```

在 Windows 上，请用各自的命令校验下载的每个文件。wheel 文件：

```powershell
if ((certutil.exe -hashfile agentcake-0.6.7-py3-none-any.whl SHA256)[1] -eq (-split (Select-String -Path SHA256SUMS -SimpleMatch -Pattern '  agentcake-0.6.7-py3-none-any.whl').Line)[0]) { 'agentcake-0.6.7-py3-none-any.whl: OK' } else { 'agentcake-0.6.7-py3-none-any.whl: FAILED' }
```

单文件版本：

```powershell
if ((certutil.exe -hashfile agentcake.pyz SHA256)[1] -eq (-split (Select-String -Path SHA256SUMS -SimpleMatch -Pattern '  agentcake.pyz').Line)[0]) { 'agentcake.pyz: OK' } else { 'agentcake.pyz: FAILED' }
```

发行版压缩包：

```powershell
if ((certutil.exe -hashfile agentcake-0.6.7.tar.gz SHA256)[1] -eq (-split (Select-String -Path SHA256SUMS -SimpleMatch -Pattern '  agentcake-0.6.7.tar.gz').Line)[0]) { 'agentcake-0.6.7.tar.gz: OK' } else { 'agentcake-0.6.7.tar.gz: FAILED' }
```

wheel 文件或 `agentcake.pyz` 必须显示 `OK`；如果下载了发行版压缩包，它也必须显示 `OK`。如果某个文件显示 `FAILED`，或者命令提示没有校验任何文件，请不要安装或运行这个文件。请删除它，然后重新下载。

### 2. 安装 AgentCake

使用 uv 时，安装 `agentcake` 命令。请在同一个文件夹中运行以下命令：

```sh
uv tool install --python 3.14 ./agentcake-0.6.7-py3-none-any.whl
```

如果你的电脑上没有 Python 3.14，uv 会下载它。使用 Python 3.14 时，录制内容占用的空间更小。在 Windows 上，如果 uv 下载的 Python 或 uv 安装的 `agentcake.exe` 运行失败，并提示 `os error 4551`（英文 Windows 上的提示是 `An Application Control policy has blocked this file`），请改用 Python 安装。要查看存放这个命令的文件夹，请运行：

```sh
uv tool dir --bin
```

如果 uv 提示这个文件夹不在 PATH 中，请输入命令的完整路径，例如 `~/.local/bin/agentcake`。在 Windows 上，请输入 `&` 和放在双引号中的完整路径，例如 `& "$env:USERPROFILE\.local\bin\agentcake.exe"`。

使用 Python 时，不需要安装。命令是 `python3` 加上文件的路径，例如 `python3 ~/agentcake/agentcake.pyz`。请把这个文件留在原处：它就是 AgentCake。在 Windows 上，命令依次是 `&`、`py -0p` 显示的 `python.exe` 的路径和文件的路径，两个路径都放在单引号中，例如 `& 'C:\Users\<name>\AppData\Local\Python\pythoncore-3.14-64\python.exe' 'C:\Users\<name>\agentcake\agentcake.pyz'`。如果路径中有 `'`，请把它输入两次。

本指南后面的 `agentcake` 都代表你的命令。要检查命令能否使用，请运行 `agentcake --version`。它会显示 `agentcake 0.6.7`。

### 3. 启动 AgentCake

```sh
agentcake start
```

AgentCake 会在后台启动，并显示本机页面的地址，默认为 http://127.0.0.1:7878/ 。它会一直运行，直到你停止它或重启电脑。重启电脑后，请再次运行 `agentcake start`。

如果它提示 AgentCake `already running`，请运行 `agentcake status`。你的数据文件夹是 `~/.cake`；如果你设置过 `CAKE_HOME`，就是 `CAKE_HOME` 指定的文件夹。`agentcake status` 会显示完整路径，例如 macOS 上的 `/Users/<name>/.cake`，Linux 上的 `/home/<name>/.cake`，Windows 上的 `C:\\Users\\<name>\\.cake`（每个 `\` 都显示两次）。如果 `agentcake status` 显示的 `"home"` 是另一个文件夹，说明在 AgentCake 的端口上响应的是另一个 AgentCake，例如通过 SSH 隧道连到的服务器上的那个。请关掉那个隧道，或者停止那个 AgentCake，然后再次启动 AgentCake。如果 `agentcake status` 显示的是你的数据文件夹，而版本更旧，说明旧版本的 AgentCake 正在使用你的数据文件夹：请停止它，复制数据文件夹，再启动 AgentCake，做法见[升级 AgentCake](#升级-agentcake)的第 3、4 和 6 步。如果 `agentcake status` 显示的是你的数据文件夹，而版本更新，请改为按照那个版本的指南操作。

如果显示 AgentCake `is taking longer than usual to start`，请稍等：`agentcake start` 最多会等一分钟。如果随后显示 AgentCake `is still starting`，可能是磁盘较慢或正忙，启动需要更久。请过一分钟再打开它显示的地址，或者运行 `agentcake status`：AgentCake 启动后，它会显示 AgentCake 的信息，例如 `"version"`。如果 AgentCake 一直没有启动，或者显示 AgentCake `did not come up`，请打开 `start` 提示的日志文件。日志中的 `Address already in use`，或者 Windows 上的 `WinError 10048`，表示另一个程序占用了 7878 端口。在 Windows 上，`WinError 10013` 表示 Windows 保留了这个端口。请换一个端口，例如运行 `agentcake config set port 7879`。然后再次启动 AgentCake。

### 4. 打开本机页面

在浏览器中打开 `agentcake start` 显示的地址，例如 http://127.0.0.1:7878/ ，即可看到本机页面。本机页面包括仪表板、会话及其录制内容，以及设置。只有这台电脑能打开它。

第一次打开时，页面会请你注册。请输入你的电子邮件地址；公司名称可以不填。是否接收产品更新邮件，另外勾选。然后选择 **Register and continue**。这会把你的注册信息发送给 Tartini AI，且只发送一次。服务器上的 AgentCake 有自己的数据文件夹，所以也会请你注册。如果页面显示 "Registration not sent"，请选择 **Continue**；下次打开时，页面会再请你注册。注册之前，AgentCake 也会记录访问。详情请参阅[注册](../../../PRIVACY.md#registration-once-when-you-first-open-the-dashboard)（英文）。

注册之后，页面会显示如何连接你的网站。

### 5. 检查能否正常运行

```sh
agentcake doctor
```

每项检查占一行，开头是 `[PASS]`、`[FAIL]`、`[WARN]` 或 `[SKIP]`。新安装时，AgentCake 收到访问之前，"Visit received" 这一项会显示 FAIL。要发送一次测试访问，请运行：

```sh
agentcake ping
```

然后再次运行 `agentcake doctor`。"Visit received" 现在显示 PASS。没有检查失败时，最后一行显示 "All checks passed"。AgentCake 从不把测试访问算作真实访问。

如果还有别的检查失败，这一行会说明原因。WARN 和 SKIP 不表示失败，请阅读这一行的说明。"Your own website" 这一行说明你自己的网站还没有连接。这是正常的。

## 记录公开网站的访问

公开网站的访问者无法访问你的电脑。要记录他们的访问，请按照 [AgentCake on a server](../../../SERVER.md)（英文），在你掌控的 Linux 服务器上配置 AgentCake。服务器会用到[第 1 步](#1-下载并校验-agentcake)下载的发行版压缩包和校验文件。

在 SERVER.md 中，请跳过第 7 步，那一步会把 script 标签添加到你的页面中。请改为按照下面的[连接你的网站](#连接你的网站)添加：那部分还讲了同意和隐私声明。

默认情况下，你要通过 SSH 隧道、从自己电脑的 7878 端口打开服务器的仪表板。如果 AgentCake 还在你的电脑上运行，请先运行 `agentcake stop` 停止它，或者按照 SERVER.md 的说明换一个端口。也可以用你自己的网址打开仪表板，例如 `https://agentcake.example.com`，需要输入密码。请参阅 [At a web address](../../../SERVER.md#at-a-web-address)（英文）。

## 连接你的网站

页面加载 AgentCake 的页面脚本后，AgentCake 才会记录这个页面。每个页面里有一个 script 标签，负责加载这个脚本。

在你电脑上运行的网站，连接到你电脑上的 AgentCake，但不要发布这个改动：访问者的浏览器无法访问你的电脑。公开网站，连接到服务器上的 AgentCake。建站平台改动的就是你的公开网站，所以只把它连接到服务器上的 AgentCake。

如果你已经按照 SERVER.md 的第 7 步添加了 script 标签，请按下面的步骤检查它，有不一致的地方就改过来，例如同意的处理。

### 1. 获取 script 标签

请在运行 AgentCake 的地方运行以下命令。在服务器上，请使用 SERVER.md 为 [Docker Compose](../../../SERVER.md#4-start-agentcake) 或 [systemd](../../../SERVER.md#install-with-systemd) 定义的 `agentcake` 别名。

```sh
agentcake snippet
```

如果你的网站会征求访问者的同意，请先在 script 标签中添加 `data-consent="required"`，再把它加到页面中。然后让同意横幅在访问者同意时调用 `window.cake.start()`，拒绝时调用 `window.cake.stop()`。在此之前，脚本什么都不做。如果横幅的代码可能在脚本加载之前运行，可以改为把调用放进队列：`window.cake = window.cake || []; window.cake.push('start')`，或者 `'stop'`。详情请参阅 [Consent](../../../PRIVACY.md#consent)（英文）。

### 2. 更新隐私声明

在 script 标签上线之前，请在网站的隐私声明中说明会录制会话。可以从[隐私声明模板](../../privacy-notice-template.md)（英文）开始写。请把隐私声明和 script 标签一起发布。

### 3. 把 script 标签添加到每个页面

把 script 标签添加到每个页面的 head 中，放在 `</head>` 之前。网站是用建站平台做的，就在建站平台中添加；有网站代码的，就在代码中添加。

在 WordPress 上，AgentCake 的插件会自己添加一个 script 标签，其中没有 `data-consent`。下面两种方式都是这样：`agentcake setup --print --site` 也会让你安装这个插件。如果你的网站会征求访问者的同意，请在第一次保存插件设置之前，关掉插件的 **cake.js line**。然后把第 1 步的 script 标签添加到主题的 header 中。

#### 使用建站平台

每个平台都有一个专门的位置放 script 标签。WordPress、Shopify、Wix 等平台的位置，请参阅 [Where to add the script tag](../../../SERVER.md#where-to-add-the-script-tag)（英文）。如果那里已经有代码，请把 script 标签加在末尾的新一行。如果那里已经有 AgentCake 的 script 标签，请修改这个标签，不要再加一个。

在有些建站平台上，保存就会改动线上的网站，例如 Shopify 已发布的主题。在 Shopify 上，请先复制已发布的主题，留作备份。

#### 使用网站代码

AgentCake 可以告诉你 script 标签放在哪里。

如果 AgentCake 运行在服务器上，请先把服务器的设置复制到这台电脑上的 AgentCake。这样，下面的步骤会把你的网站连接到服务器。AgentCake 之前在这台电脑上录下的访问仍然保留在这台电脑上。要查看服务器的设置，请在服务器上运行 `agentcake config get`。然后在这台电脑上运行 `agentcake config set site_key`，后面加上服务器的 site key。服务器的 `path_prefix` 也用同样的方法设置；如果用的是子域名方式，还要设置它的 `public_url`。如果用的是路径方式，请让 `public_url` 保持为空。如果这台电脑上还留着以前设的 `public_url`，请运行 `agentcake config set public_url ""`，在 Windows 上运行 `agentcake config set public_url ' '`。只复制这几项设置：服务器的其他设置（例如 `public_listen`）是给服务器用的。如果这台电脑上还留着以前设的 `public_listen`，请先运行 `agentcake stop`，再运行 `agentcake config set public_listen ""`，在 Windows 上运行 `agentcake config set public_listen ' '`。以下命令中的值只是示例。第二条只用于子域名方式：

```sh
agentcake config set path_prefix /cake
```

```sh
agentcake config set public_url https://cake.example.com
```

然后在代码文件夹中运行以下命令：

```sh
agentcake setup --print --site
```

它会识别你的框架并列出步骤：要保存的设置、要修改的文件和要添加的那一行。如果你的网站会征求访问者的同意，请像第 1 步那样，在这一行中添加 `data-consent="required"`。在它的第一步中，`site_domain` 是你网站的域名。如果显示的是别的域名或占位文字，请用这一步的命令保存你的域名，然后再运行一次 setup。它的第 4 步会让你保存 `site_url`，也就是你的网站在这台电脑上运行时一个页面的地址。如果你的网站不能在你的电脑上运行，请跳过这一项，并运行 `agentcake config set site_url ""` 清空以前保存的 `site_url`，在 Windows 上运行 `agentcake config set site_url ' '`。

如果网站有服务器端代码，它还会列出服务器中间件。中间件是可选的。它会把只有网站服务器才能看到的信息加到每次访问中，例如 agent 的签名。详情请参阅 [The server middleware](../../../SERVER.md#the-server-middleware)（英文）。

如果 AgentCake 运行在服务器上，中间件要用服务器的密钥，也就是在服务器上运行 `agentcake secret print` 打印出来的值。在 WordPress 上，把它填进 setup 为 `wp-config.php` 打印的那行 `define`，或者改为写进环境变量 `CAKE_SERVER_TIMING_SECRET`，并且不要留下那行 `define`：插件会先读 `define`。其他框架从这个环境变量中读取它。不要把密钥提交到代码仓库。

如果 AgentCake 运行在服务器上，第 4 步的 `agentcake doctor` 输出的前五行（到 "Replay storage" 为止）和 "Free disk space" 那一行会显示 SKIP：这些检查由服务器来做。"Your own website" 下面的几行检查的是网站。如果页面的响应中有用服务器的密钥生成的 token，其中 token 那一行也会显示 SKIP，因为只有服务器才能检查这个 token。改动发布以后，请在这台电脑上和服务器上，都用 `agentcake doctor --url https://www.example.com/` 检查网站的一个页面。在这台电脑上，如果页面缺少中间件的 token，token 那一行会显示 FAIL。服务器会自己检查 token。

### 4. 发布改动并检查

如果 AgentCake 只在你的电脑上运行，请不要发布改动。等 AgentCake 在服务器上运行之后再发布，并把你电脑上的 script 标签换成服务器的。

发布网站的改动。然后在运行 AgentCake 的地方，用网站上一个页面的地址检查它：

```sh
agentcake doctor --url https://www.example.com/
```

doctor 会下载这个页面，检查其中的 script 标签和 site key。这不算一次访问。要产生一次访问，请在浏览器中打开网站的一个页面；如果页面有同意横幅，请选择同意。然后再次运行 `agentcake doctor`。"Visit received" 一行会显示 1 个或更多会话。

如果你的网站是网店，而且页面的地址不常见（例如结账页是 `/pay`），请在 Settings 的 Your shop 中填写这些页面，让 Likely intent 能识别它们。

## 升级 AgentCake

编程智能体要按照 [`INSTALL.md`](../../../INSTALL.md)（英文）从[第 1 步](../../../INSTALL.md#step-1-review-the-website-and-this-computer)开始升级 AgentCake：你批准它的方案之前，它在这里什么都不改。

升级之前，请在 [Releases](https://github.com/tartini-ai/agent-traffic-analytics/releases) 页面阅读新版本的说明（英文）。其中写明了升级后有哪些变化。

在你的电脑上：

1. 新建一个文件夹。按照[第 1 步](#1-下载并校验-agentcake)把新版本下载到这个文件夹中，并校验。请使用新版本指南中的命令：其中写的是新的版本号。
2. 你的数据文件夹是 `~/.cake`；如果你设置过 `CAKE_HOME`，就是 `CAKE_HOME` 指定的文件夹。`agentcake status` 会显示完整路径，例如 macOS 上的 `/Users/<name>/.cake`，Linux 上的 `/home/<name>/.cake`，Windows 上的 `C:\\Users\\<name>\\.cake`（每个 `\` 都显示两次）。运行 `agentcake status`。如果 `agentcake status` 显示的 `"home"` 是另一个文件夹，说明在 AgentCake 的端口上响应的是另一个 AgentCake，例如通过 SSH 隧道连到的服务器上的那个。请关掉那个隧道，或者停止那个 AgentCake，然后再运行一次 `agentcake status`。如果它提示 AgentCake `is not running`，请跳过第 3 步。
3. 运行 `agentcake stop`，停止 AgentCake。如果它提示的既不是 AgentCake `stopped`，也不是 AgentCake `was not running`，请照它说的做，再运行一次 `agentcake stop`。然后再运行一次 `agentcake status`，等它提示 AgentCake `is not running`，再继续。如果它仍然显示 AgentCake 的信息，请重启电脑，然后再运行一次 `agentcake status`。
4. 新版本打开数据库时，会把数据库更新到最新。为了以后还能退回旧版本，请现在把你的数据文件夹复制到一个新的文件夹，例如运行 `cp -R ~/.cake ~/agentcake-backup-$(date +%F-%H%M%S)`。在 Windows 上，请运行 `Copy-Item -Recurse "$env:USERPROFILE\.cake" "$env:USERPROFILE\agentcake-backup-$(Get-Date -Format yyyy-MM-dd-HHmmss)"`。如果你设置过 `CAKE_HOME`，请改为复制 `CAKE_HOME` 指定的文件夹。如果命令报错，请不要继续。
5. 安装新版本。使用 uv 时，在新文件夹中运行新版本指南第 2 步的安装命令。uv 会替换旧版本。使用 Python 时，把新的 `agentcake.pyz` 移到旧文件所在的位置。
6. 运行 `agentcake --version`，它会显示新版本的版本号。如果你在第 3 步停止了 AgentCake，请运行 `agentcake start` 再次启动它，然后运行 `agentcake status`：其中的 `"version"` 也是新版本的版本号。

你的访问记录和设置都留在数据文件夹中，新版本会读取它们。使用 Python 时，数据文件夹的 `pyz` 文件夹中会保留你运行过的每个版本的副本。旧版本的副本可以删除。

在服务器上升级，请按照 [Upgrading](../../../SERVER.md#upgrading)（英文）操作。

按照 [`INSTALL.md`](../../../INSTALL.md)（英文）升级 AgentCake 的编程智能体，到这里还没有做完：它要回到 INSTALL.md，做 [Set the shop's pages](../../../INSTALL.md#set-the-shops-pages)，然后做 INSTALL.md 的[第 6 步](../../../INSTALL.md#step-6-check)和[第 7 步](../../../INSTALL.md#step-7-finish-the-setup)。

## 停止 AgentCake

在你的电脑上：

```sh
agentcake stop
```

要再次启动，请运行 `agentcake start`。

在服务器上，使用你的安装方式对应的命令：

| 安装方式 | 停止 | 再次启动 |
|---|---|---|
| Docker Compose，在发行版文件夹中运行 | `docker compose stop` | `docker compose start` |
| systemd | `sudo systemctl stop cake` | `sudo systemctl start cake` |

使用 Docker Compose 时，服务器重启后 AgentCake 仍然保持停止。使用 systemd 时，AgentCake 会随服务器一起启动。

在服务器上，AgentCake 约一分钟没有响应，或内存接近上限时，也会自己停下，再由 systemd 或 Docker 重新启动。详情请参阅 [Memory](../../../SERVER.md#memory)。

AgentCake 停止期间，你的页面照常加载，但 AgentCake 收不到它们发来的任何数据。其中一部分以后仍可能送达：已经加载了 AgentCake 脚本的页面，会保留一定数量没能发出的数据。等 AgentCake 再次运行后，如果访问者在同一个标签页中仍开着你网站的页面，这些数据就会发出。

## 卸载 AgentCake

卸载会删除程序。是否保留数据文件夹，由你决定。数据文件夹中有记录的访问、设置和 site key。

首先，把 AgentCake 从网站中移除，并发布这个改动：

- 删除 script 标签，以及所有调用 `window.cake` 的代码，例如同意代码或 `window.cake.identify()`。
- 如果添加过服务器中间件，请删除它，并从网站的设置中删除它的密钥。
- 如果用的是 SERVER.md 的路径方式，请从负载均衡器中删除路径规则。

如果你导入服务器日志，请从运行导入的那台机器的 crontab 中删除导入任务。如果你在网站服务器上为 AgentCake 添加过日志，例如 `/var/log/nginx/agentcake.log`，请从网站服务器的设置中删除这些配置，并重新加载网站服务器。然后删除这个日志及其轮转后的副本：其中有访问者的地址。如果导入不是在 AgentCake 的服务器上运行，请像在你的电脑上一样，也卸载那台机器上的 AgentCake。如果保留那台机器上的数据文件夹，请删除其中服务器密钥的副本 `~/.cake/srv_secret`。

请关掉你为 AgentCake 建立的 SSH 隧道，例如用来打开仪表板的那个。

### 在你的电脑上

1. 你的数据文件夹是 `~/.cake`；如果你设置过 `CAKE_HOME`，就是 `CAKE_HOME` 指定的文件夹。`agentcake status` 会显示完整路径，例如 macOS 上的 `/Users/<name>/.cake`，Linux 上的 `/home/<name>/.cake`，Windows 上的 `C:\\Users\\<name>\\.cake`（每个 `\` 都显示两次）。运行 `agentcake status`。如果 `agentcake status` 显示的 `"home"` 是另一个文件夹，说明在 AgentCake 的端口上响应的是另一个 AgentCake，例如通过 SSH 隧道连到的服务器上的那个。请关掉那个隧道，或者停止那个 AgentCake，然后再运行一次 `agentcake status`。如果它提示 AgentCake `is not running`，请直接进行第 2 步；否则，请停止 AgentCake：

   ```sh
   agentcake stop
   ```

   如果它提示的既不是 AgentCake `stopped`，也不是 AgentCake `was not running`，请照它说的做，再运行一次 `agentcake stop`。然后再运行一次 `agentcake status`，等它提示 AgentCake `is not running`，再继续。如果它仍然显示 AgentCake 的信息，请重启电脑，然后再运行一次 `agentcake status`。

2. 删除程序。使用 uv 时，运行以下命令：

   ```sh
   uv tool uninstall agentcake
   ```

   如果 uv 只是为 AgentCake 下载了 Python 3.14，你也可以运行 `uv python uninstall 3.14` 删除它。如果保留数据文件夹，以后重新安装时需要 Python 3.14 或更新的版本，才能播放 AgentCake 用它录制的回放。

   使用 Python 时，删除 `agentcake.pyz`。

3. 保留或删除你的数据文件夹 `~/.cake`；如果你设置过 `CAKE_HOME`，就是 `CAKE_HOME` 指定的文件夹。
   - 如果以后还想安装 AgentCake，请保留数据文件夹。新安装的 AgentCake 会读取其中的访问记录和设置。使用 Python 时，你仍然可以删除数据文件夹中 `pyz` 文件夹里的程序副本。
   - 要删除数据文件夹和其中所有的访问记录，请运行以下命令。如果你设置过 `CAKE_HOME`，请用 `CAKE_HOME` 指定的文件夹代替 `~/.cake`，并先把这个文件夹里你自己的文件移出去。删除后无法恢复。

     ```sh
     rm -rf ~/.cake
     ```

     在 Windows 上：

     ```powershell
     Remove-Item -Recurse -Force "$env:USERPROFILE\.cake"
     ```

     数据文件夹的副本里也有访问记录，例如升级时复制的那些。请一并删除。

4. 删除你下载的文件，例如 `SHA256SUMS` 和发行版压缩包。如果你专门为它们建了一个文件夹，例如 `~/agentcake`，可以删除这个文件夹；但如果你要保留的数据文件夹在这个文件夹里，就不要删除它。

### 在使用 Docker Compose 的服务器上

请在服务器上的发行版文件夹中运行以下命令。

1. 删除 AgentCake 和 Caddy 的容器及其镜像：

   ```sh
   docker compose down --rmi all
   ```

   数据仍然留在 Docker 的卷中。

   如果升级后保留了旧版本的镜像，它们也还在服务器上。要列出它们，请运行 `docker image ls ghcr.io/tartini-ai/agentcake`。请用 `docker image rm ghcr.io/tartini-ai/agentcake:<version>` 逐个删除。较早的版本在服务器上构建镜像，名为 `agentcake-agentcake`。要删除它，请运行 `docker image rm agentcake-agentcake`。

2. 保留或删除数据。`agentcake-data` 卷中有记录的访问、设置和 site key。要删除它，请运行以下命令。删除后无法恢复。

   ```sh
   docker volume rm agentcake-data
   ```

   Caddy 的卷中有它的证书、Let's Encrypt 账户和设置。要一并删除它们，请运行：

   ```sh
   docker volume rm agentcake-caddy-data agentcake-caddy-config
   ```

   备份里也有访问记录和密钥，例如 `/var/backups/cake` 中的备份。如果删除数据，请把备份也一并删除。

3. 删除发行版文件夹、发行版压缩包和 `SHA256SUMS`。

4. 删除你为 AgentCake 添加的 DNS 记录，例如 `cake.example.com` 的 A 记录和 AAAA 记录。使用 sslip.io 名称时，没有这样的记录。如果你用自己的网址打开过仪表板，也删除它的记录，例如 `agentcake.example.com` 的记录。

5. 删除你为 AgentCake 添加的防火墙规则，例如端口 80 和 443 的规则，或者路径方式下公共端口的规则。如果服务器上还有别的程序用到某个端口，或者还有别的服务器用到某条规则，就保留那条规则。

### 在使用 systemd 的服务器上

1. 停止 AgentCake，并让它不再随服务器启动：

   ```sh
   sudo systemctl disable --now cake
   ```

2. 删除服务：

   ```sh
   sudo rm /etc/systemd/system/cake.service
   ```

   如果添加过 `/etc/systemd/system/cake.service.d` 文件夹，也请删除它。然后重新加载 systemd：

   ```sh
   sudo systemctl daemon-reload
   ```

3. 删除程序，以及升级时保留的旧版本：

   ```sh
   sudo rm -rf /opt/cake
   ```

4. 把 AgentCake 的站点从 Caddy 中移除。使用路径方式时没有 Caddy：请跳过这一步。
   - 如果 Caddy 是为 AgentCake 安装的，而且没有服务你自己的网站，请用软件包管理器删除它，例如运行 `sudo apt purge caddy`。这也会删除它的设置、日志文件夹、证书和 Let's Encrypt 账户。它在系统日志（journal）中的记录会保留，直到系统日志删除旧的记录。
   - 否则，请从 `/etc/caddy/Caddyfile` 中删除 `import agentcake.caddyfile` 这一行，并删除 `/etc/caddy/agentcake.caddyfile`。如果你把它的 `servers` 块移到了自己的全局选项中，请删除从它移过去的那几行。旧版本把 AgentCake 的 Caddyfile 直接装成了 `/etc/caddy/Caddyfile`。如果你的就是这个文件，请改为从中删除 AgentCake 的站点和它 `servers` 块中的那几行。

     然后用 `sudo -u caddy caddy validate --config /etc/caddy/Caddyfile` 检查结果。等它显示 `Valid configuration` 后，运行 `sudo systemctl reload caddy`；如果你的全局选项中有 `admin off`，请改为运行 `sudo systemctl restart caddy`。安装时保存的 Caddyfile 副本，例如 `/etc/caddy/Caddyfile.before-agentcake-2026-12-05`，也可以删除。

5. 保留或删除数据文件夹 `/var/lib/cake`。要删除它和它的系统账户 `cake`，请运行以下命令。删除后无法恢复。

   ```sh
   sudo rm -rf /var/lib/cake
   ```

   ```sh
   sudo userdel cake
   ```

   备份里也有访问记录和密钥，例如 `/var/backups/cake` 中的备份。如果删除数据，请把备份也一并删除。

6. 删除发行版文件夹、发行版压缩包和 `SHA256SUMS`。

7. 删除你为 AgentCake 添加的 DNS 记录，例如 `cake.example.com` 的 A 记录和 AAAA 记录。使用 sslip.io 名称时，没有这样的记录。如果你用自己的网址打开过仪表板，也删除它的记录，例如 `agentcake.example.com` 的记录。

8. 删除你为 AgentCake 添加的防火墙规则，例如端口 80 和 443 的规则，或者路径方式下公共端口的规则。如果服务器上还有别的程序用到某个端口，或者还有别的服务器用到某条规则，就保留那条规则。

### 专为 AgentCake 创建的服务器

你也可以在服务商那里删除整台服务器。服务器上的数据会一起删除。如果想先留一份数据，请参阅 [Backups](../../../SERVER.md#backups)（英文）。

1. 删除指向这台服务器的 DNS 记录，例如 `cake.example.com` 的 A 记录和 AAAA 记录。使用 sslip.io 名称时，没有记录可以删除；请确认已经没有页面从这个名称加载脚本，包括缓存中的页面。
2. 等这些记录的 TTL 过去。
3. 删除服务器，并释放它的静态 IP 地址。已预留但未使用的地址仍可能收费。服务器的快照和额外的磁盘也可能收费：除非要留作备份，否则请一并删除。你在服务商那里为这台服务器创建的防火墙规则也会留下：除非还有别的服务器用到它们，否则请一并删除。

如果 DNS 名称还指向已释放的地址，访问者的浏览器可能会被引到别人的服务器上。

### 你的注册信息

卸载不会删除你在 Tartini AI 的注册信息。如需删除，请发邮件至 admin@tartini.ai，详见[注册](../../../PRIVACY.md#registration-once-when-you-first-open-the-dashboard)（英文）。
