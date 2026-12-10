# Clash 订阅：按月统计上下行

这是可选的 VPS 服务端组件。需要 Linux、root 和 Python 3.6+；下文提供 systemd 用法。默认探测支持 `meta time` 的 nftables，否则用 iptables/ip6tables 的 `xt_time`。无需改 Clash/Mihomo 客户端、订阅 URL、订阅令牌和 YAML 内容。不适用于受限容器、Serv00、SA/SAP 网页订阅或 GitLab 静态链接。

## 统计口径

- 只统计选定代理监听端口的 TCP/UDP 包字节。从客户端看，发往代理监听端口是上传，代理监听端口发出是下载。包括握手、头部、重传以及命中端口的探测等，不是应用净载荷，也不是 VPS 商家网卡账单。
- Argo 隧道请填 Cloudflared 转发到的**本机代理监听端口**，不要填 Cloudflared 的公网端口。Hysteria2、TUIC 端口跳跃使用本机代理主 UDP 端口（本机 DNAT 后的目标端口），不用填整段跳跃端口。Naive/XHTTP 等按实际启用的 TCP/UDP 监听填写。
- 两个项目在同一台机器时分别配置实例，监听端口不能重叠，且不要填 SSH、管理 API、订阅 HTTP 端口等。统计覆盖该部署的所有设备，不是按单个用户/设备区分。
- iptables 后端只在 `mangle` 的 INPUT/OUTPUT 放置专用计数跳转，不改变放行策略；因此也可能计入随后被防火墙拦下的包。旧系统必须支持 `-m time`，才可在内核中按北京时间精确分月。
- 北京时间每月 1 日 00:00 依靠内核规则切换桶，不删除上月记录。启用前的用量无法补算。每 30 秒保存一次，正常重启前也会保存；断电或外部清空防火墙可能丢失尚未保存的部分。采集服务要一直运行；内核规则只提前配置到下个月。不要定期重置或手动改组件的计数器。
- Clash 订阅只返回 `Subscription-Userinfo: upload=<字节>; download=<字节>`，不返回 `total` 或 `expire`。刷新后显示，界面由客户端决定：ClashMi 可能显示 `/0 B`，两项都为零时不显示流量行。历史数据保存在 VPS 上，不随订阅下发。

## 1. 安装文件

在已部署代理且已开通**本地 IP 订阅**的 VPS 上，以 root 在本目录执行。不同系统只需准备相应的工具：

- Debian / Ubuntu，以及具备 nftables 的现代 RHEL 系发行版：准备 `python3` 和 `nft`。只需工具，不必额外启用会刷新整套规则的 `nftables.service`。
- 仍在运行的 CentOS 7：使用现有 Python 3.6、`iptables`、`ip6tables` 及对应 `*-save`，内核需支持 `xt_time`。不要求安装 nftables，也不升级系统 Python。CentOS 7 已停止维护，不建议作为新部署系统。

```bash
install -d -m 0755 /usr/local/lib/proxy-monthly
install -m 0644 proxy_monthly.py /usr/local/lib/proxy-monthly/
install -m 0644 proxy-monthly-track@.service proxy-monthly-subscription@.service /etc/systemd/system/
install -d -m 0750 /etc/proxy-monthly
systemctl daemon-reload
```

创建 `/etc/proxy-monthly/sbyg.conf` 或 `/etc/proxy-monthly/argosbx.conf`。分别用自己的代理监听端口替换示例值（可用 `ss -lntup` 对照 sing-box / Xray 的入站配置；没有某种协议就留空）：

```ini
PROXY_CONFIG_DIR=/etc/s-box
PROXY_BIND=0.0.0.0
PROXY_TCP=18443,18444
PROXY_UDP=18445,18446
# 可选，默认 auto；旧系统可明确指定 iptables。
PROXY_BACKEND=auto
# 仅 iptables 后端可显式限制为 ipv4 或 ipv6；默认都统计。
PROXY_FAMILY=both
```

ArgoSBX 的 `PROXY_CONFIG_DIR` 通常为 `/root/agsbx`，或其安装用户的 `~/agsbx` 的绝对路径。组件从这个目录读取原有的 `subport.log`、`subtoken.log` 和三个订阅文件。原订阅若依赖 IPv6，可设 `PROXY_BIND=::`，并确认系统双栈和防火墙设置。后端一旦开始统计会与用量状态绑定，更新组件时不会因为安装了另一个工具而自动切换或叠加计数。

## 2. 先启动统计，再替换订阅 HTTP 服务

以下 `instance` 设为 `sbyg` 或 `argosbx`。确保 track 服务启动成功后才切换订阅：

```bash
instance=sbyg   # ArgoSBX 改成 argosbx
systemctl enable "proxy-monthly-track@$instance.service"
systemctl start "proxy-monthly-track@$instance.service"
systemctl status "proxy-monthly-track@$instance.service" --no-pager
```

先保存原订阅 URL 和服务的启动方式以备回滚。旧版部署脚本在切换后可能不再列出 URL，但已导入客户端的 URL 不受影响。然后**只停止占用原订阅端口的 BusyBox httpd**；不要停止代理核心、Cloudflared 或其他 httpd。

- **sb-yg 一键部署**：`systemctl disable --now sbyg-subscription.service`。
- **ArgoSBX 一键部署（`auto.sh`）**：`systemctl disable --now agsbx-subscription.service`。
- **手动部署**：原订阅可能由 cron 启动。在对应部署用户的 crontab 中禁用 `websbx` / `websbox` 订阅 `httpd` 启动行（不要改代理和 Argo 相关行），用 `ss -lntp` 确认原订阅端口对应的 BusyBox PID 后，向该 PID 发送 `TERM`。其他启动方式同样只停原订阅 HTTP 服务。

在同一个终端启动新订阅服务：

```bash
systemctl enable "proxy-monthly-subscription@$instance.service"
systemctl start "proxy-monthly-subscription@$instance.service"
systemctl status "proxy-monthly-subscription@$instance.service" --no-pager
```

在原 Clash 订阅链接上刷新验证，不用重新导入。YAML 更新仍由原脚本生成，订阅端直接读取新文件。如在原脚本里重设/卸载订阅或调整订阅端口，先停用此独立订阅服务，按新配置重新完成切换。代理端口变动后，更新配置并重启 `proxy-monthly-track@…`；已记下的用量会保留。

## 3. 验证与回滚

- 上传/下载一些数据，等一次落盘（最长约 30 秒），在 Clash 客户端刷新订阅。也可用 `curl -fsSI "$CLASH_SUB_URL"` 检查响应头；不要公开含令牌的地址。往月记录在 `/var/lib/proxy-monthly-实例/usage.json` 的 `months` 下，键是 `YYYYMM`。
- 若要回滚，先禁用 `proxy-monthly-subscription@…`，再恢复原 BusyBox httpd 的开机启动和进程。停止统计后，只清理该实例专有规则；已保存的历史不会被删除。不要清空整套防火墙规则。
  - nftables：禁用 `proxy-monthly-track@…` 后执行 `nft delete table inet proxy_monthly_sbyg`（ArgoSBX 表名为 `proxy_monthly_argosbx`）。
  - iptables：禁用 `proxy-monthly-track@…` 后执行 `python3 /usr/local/lib/proxy-monthly/proxy_monthly.py detach-iptables --instance=sbyg --state=/var/lib/proxy-monthly-sbyg/usage.json`。ArgoSBX 换成 `argosbx`；若配置指定 IP 家族，还需传同样的 `--family`。
- 本地测试：`python3 -B -m unittest -v test_proxy_monthly`。

## 可选：整机网卡流量与月额度

若要显示 VPS 网卡的整机流量，而不是代理监听端口流量，在实例配置中设置网卡和月额度，并可省略 `PROXY_TCP`、`PROXY_UDP`：

```ini
PROXY_INTERFACE=ens3
# 多网卡可逗号分隔并求和，如 PROXY_INTERFACE=eth0,eth1
# 10 TiB = 10 * 1024^4 字节
PROXY_TOTAL_BYTES=10995116277760
```

此模式每 30 秒采样 `/sys/class/net/<网卡>/statistics`，把增量原子写入原有 `usage.json`。首次采样只建立基线，不补算部署前流量；重启、计数器归零或回绕后继续累加，跨北京时间每月 1 日 00:00 的采样间隔按时间比例拆分。映射为 `download=RX`、`upload=TX`，包含该网卡全部入站和出站流量（SSH、订阅、隧道、系统更新等也包括在内），客户端合计为入+出；这与只按出站计算的商家账单口径可能不同。设置 `PROXY_TOTAL_BYTES` 后，三个订阅文件都会返回 `upload`、`download`、`total` 和下月 1 日 00:00（北京时间）的 `expire`。网卡模式与端口模式的状态不能混用，切换模式前应保留旧状态并使用新的状态目录/实例。

## 可选：累积显示（不清零、无上限）

若只想看从启用统计以来一共用了多少，不按月清零、也没有额度，在实例配置中设置：

```ini
PROXY_DISPLAY=cumulative
```

不要同时设置 `PROXY_TOTAL_BYTES`（两者同时出现时订阅服务会拒绝启动）。采集方式不变，状态文件里仍按月分桶保存，显示时把所有已保存月份相加，所以已有月数据会一并计入，跨月、重启、计数器归零后继续累加。三个订阅文件都只返回 `upload` 和 `download`，不返回 `total` 或 `expire`；客户端已用为两者之和。首次采样只建立基线，启用前的历史流量不补算。

没有 systemd 的系统（如 Alpine）可以直接用现有的 OpenRC、`local.d` 或 cron 以同样的 `track`、`serve` 命令行参数启动两个进程，组件本身不依赖 systemd；网卡模式也不需要 nftables/iptables 规则。
