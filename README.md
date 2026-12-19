# OpenWrt 通用软路由固件

基于 OpenWrt `25.12.x`（`x86/64`，`generic`），同一镜像可用于多台兼容设备。各设备独立配置出口节点、密钥和访问策略。项目只维护定制项，沿用上游默认值的设置不重复写入。

本地构建只需 Python 3.9+ 和 Docker。项目的 Python 代码只用标准库，无需安装第三方包。在仓库根目录执行以下命令。

```sh
# 仅预查软件包清单
python3 scripts/build.py --manifest-only

# 构建固件
python3 scripts/build.py
```

两条命令相互独立，均使用仓库固定的版本。需要更新本地版本记录时，单独运行 `python3 scripts/versions.py update`。

## 安装与升级

仅提供 UEFI 启动、GPT 分区的 `*-generic-squashfs-combined-efi.img.gz` 安装镜像。启动分区 128 MiB，系统分区 2 GiB，采用 SquashFS 和可写 Overlay，默认不启用 Swap。

**从旧版迁移前，请将配置和 `/data` 备份到其他设备。** 旧版系统分区为 4 GiB，分区布局变化时，[OpenWrt 升级程序](https://github.com/openwrt/openwrt/blob/v25.12.6/target/linux/x86/base-files/lib/upgrade/platform.sh) 可能重写整盘。首版只验证同一镜像的保留配置升级。

- **首次启动**　若启动盘仅含固件预设分区，且系统分区后有至少 1 GiB 连续可用空间，则用该区域全部可用空间创建 ext4 分区，自动挂载到 `/data`。
- **磁盘保护**　只操作启动盘。发现未知分区或探测失败时，跳过自动分区和格式化。中断后仅对确认由固件创建且状态明确的分区继续初始化，禁止重复格式化。
- **保留配置升级**　分区布局不变时，保留用户设置、WireGuard 密钥和对端。已删除的 WireGuard 接口不会重新创建。升级后检查 `/data` 的挂载和文件内容。

## 连接与登录

**首次启动或恢复出厂后，请立即更改初始密码。** 初始账户 `root`，密码 `159357`。仅在密码字段为空时设置，保留配置升级时沿用已有密码或账户锁定状态。

初始密码公开，LuCI 使用明文 HTTP，部分 WAN 私网也能访问管理端口。多口设备先通过 LAN 设置独立强密码，再连接 WAN。单口设备请在可信网络中初始化。

出厂时按物理以太网口数量分配角色，未插线的端口也计入。若已有官方板卡布局或没有物理 `eth0`，则沿用上游布局。

| 设备 | 接线与访问 |
| --- | --- |
| 单口 | `eth0` 加入 `br-lan`，不创建 WAN。接上级路由器，从其 DHCP 租约中查找管理地址。本机不提供 DHCPv4、DHCPv6 服务，也不发送 IPv6 路由通告。 |
| 多口 | `eth0` 为 WAN，其余网口加入 `br-lan`。电脑接 LAN，打开 `http://192.168.72.1/`。LAN 网段为 `192.168.72.0/24`。 |

多口设备的 WAN 通过 DHCP 和 DHCPv6 获取地址。LAN 地址分配、`dnsmasq` 解析和 IPv4 NAT 沿用官方默认配置。需要 PPPoE 或静态 WAN 地址时，在 LuCI 中设置。

## 管理与远程接入

| 服务 | 出厂行为 |
| --- | --- |
| LuCI | 仅 HTTP（TCP 80）。使用 Bootstrap 主题，语言跟随浏览器。为界面和预装插件安装可用的官方简体中文语言包。 |
| SSH | Dropbear（TCP 22），支持密码和密钥登录。 |
| 网页终端 | 预装并启用 ttyd 及 LuCI 插件。仅绑定 LAN 接口（`@lan`，TCP 7681），从 WAN 打开 LuCI 时无法使用内嵌终端。 |
| WireGuard | 首次启动创建 `wireguard`（`10.66.66.1/24`），在设备上生成独立私钥，不预设对端。WAN 侧仅对 IPv4 放行 UDP 51820。 |

防火墙沿用官方 `firewall4` 和 `nftables` 的基础规则。LAN 可访问路由器并通过 WAN 上网，WAN 侧主动发起的连接需明确放行。

- **WAN 私网管理**　当 WAN 使用私有 IPv4 地址（`10.0.0.0/8`、`172.16.0.0/12` 或 `192.168.0.0/16`）且前缀为 `/24` 至 `/30` 时，允许当前直连子网访问 SSH 和 LuCI。地址变化时重新计算，下线或不再符合条件时撤销。上游网络不可信时应关闭此例外。
- **WireGuard 对端**　与有线设备共用 `lan` 防火墙区域，规则允许访问路由器、内网设备和互联网。服务自身的接口绑定仍生效。只需远程桌面时，应在路由器上限制该对端可访问的主机和端口。

## 其他出厂配置

- **硬件识别**　仅当 DMI 系统厂商或产品型号为 `Default` 时，尝试用主板信息补齐无效字段。厂商和型号均有效时才更新设备型号和板卡标识。
- **时间**　默认使用 `Asia/Shanghai`（UTC+8），通过 `ntp.aliyun.com`、`ntp.tencent.com`、`ntp.tuna.tsinghua.edu.cn` 和 `time.ustc.edu.cn` 校时。
- **软件**　预装原生 WireGuard 及其 LuCI 管理工具、`qrencode`、`iperf3` 和 `mtr-json`。固件不预装 sing-box、AmneziaWG、SmartDNS 或 DDNS，可按需自行安装。
- **转发与防护**　开启软件流量卸载，硬件卸载保持关闭。关闭 `fw4` 在 `INPUT` 链上的 TCP SYN 限速，WAN 入站策略不变。
- **本机 TCP**　由 `kmod-tcp-bbr` 启用 BBR。套接字和 TCP 自动调节的收发缓冲区上限各 32 MiB，保留最小值和默认值。按需探测路径 MTU，未发送数据阈值为 16 KiB。
- **接收队列**　内核软件接收队列的积压阈值为 4000 个数据包（`net.core.netdev_max_backlog`）。

## 构建配置

本地与 CI 共用 `scripts/build.py`。推荐在原生 x86-64 Linux 上运行官方 `openwrt/imagebuilder` 容器（`linux/amd64`）。容器内的 `scripts/image.py` 调用 ImageBuilder，用预编译包生成固件，无需 SDK。

固件内的网口识别、首次启动和网络事件处理沿用 OpenWrt 原生 Shell，固件无需安装 Python。

| 路径 | 用途 |
| --- | --- |
| `profiles/build.env` | 人工维护目标平台、设备配置和分区大小。 |
| `profiles/versions.env` | 固定 OpenWrt 版本和官方 ImageBuilder 镜像的 SHA256 摘要。 |
| `profiles/packages.txt` | 只列相对官方默认包的增减项，每行一个包名。用 `-` 前缀移除，`#` 标注分组，依赖自动解析。 |
| `files/` | 存放固件需要的自定义文件和出厂配置。 |

完整构建将镜像、校验值、清单（`.manifest`）、配置副本和日志保存到 `artifacts/<OpenWrt 版本>/<UTC 时间>/`。构建产物不提交到 Git。

## 本地验收

```sh
# Mac 和 Linux 均可运行版本更新测试
python3 -m unittest discover -s tests -v

# 在独立的 x86-64 Linux 测试机上运行，将最后一个参数换成构建输出的目录
sudo unshare --net python3 -u tests/verify.py "artifacts/<版本>/<UTC时间>"
```

本地和 CI 均使用 QEMU TCG，由 OVMF 从临时 NVMe 磁盘启动，无需 KVM。测试使用独立网络命名空间，需要 Linux 内核支持 TAP 和 WireGuard。Ubuntu 依赖为 `qemu-system-x86 ovmf sshpass openssh-client wireguard-tools dnsmasq-base fdisk iproute2 util-linux coreutils`。`tests/defaults.sh` 在虚拟机的 OpenWrt 环境中运行。测试结束后，串口日志留在构建目录。

## 自动更新与验收

GitHub Actions 每天北京时间 03:37 在默认分支检查更新，有变更才构建。手动触发时，检查通过后即构建。推送和 PR 不触发。

运行器使用 `ubuntu-latest`，构建限时 60 分钟。同一分支只运行一个工作流，排队时仅保留最新请求。外部 Action 固定完整提交 SHA 并注释版本号。磁盘空间不足时仅在临时 CI 运行器上按需清理。

1. **检查更新**　只跟进同系列 OpenWrt 正式补丁，跨系列仅提醒。新版 ImageBuilder 尚未发布时，复核并沿用当前固定版本。
2. **校验来源**　版本倒退、请求最终失败、镜像摘要缺失或同版本摘要变化时，终止更新并保留原记录。构建时 Docker 按固定摘要使用官方镜像，ImageBuilder 保持软件包签名校验。
3. **验证固件**　核对镜像与软件包清单，测试单口及多口网络、系统初始化和重复执行。用 QEMU 验证 UEFI 启动、管理访问边界、WireGuard 握手、保留配置升级及磁盘布局，确认密钥和 `/data` 内容保留。任何必测项缺失、断言失败或脚本异常退出均判失败。
4. **提交版本**　构建任务对仓库只读。测试全部通过且版本有变化时，独立的提交任务通过 Job Outputs 接收已验证的版本记录和构建基准 SHA。推送时校验远程分支仍指向该 SHA，仅更新 `profiles/versions.env`。分支变化则停止，不自动变基或强推。

构建结果和失败原因显示在 GitHub Actions 摘要中。产物和日志保留 30 天，测试失败时仍保留已有文件供排查。仅使用通过全部测试的镜像。工作流不发布 Release，也不自动刷机。
