# sing-box-yg 订阅修复版

基于 [yonggekkk/sing-box-yg](https://github.com/yonggekkk/sing-box-yg) 的复刻版，保留上游署名和 [GPL-3.0 许可](LICENSE)。VPS 模式支持 VLESS Reality、VMess WebSocket/Argo、Hysteria2、TUIC 和 AnyTLS，可生成 Clash/Mihomo、Sing-box 和聚合订阅。

本版修复空白的 VMess 地址、域名或 Argo 覆盖值导致 Mihomo 订阅无法加载的问题。安装和更新均从复刻仓库下载，已有部署的非空覆盖值仍然生效。

## VPS 安装与维护

交互式安装（安装后运行 `sb` 打开菜单）：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/MRongM/sing-box-yg/main/sb.sh)
```

全新 VPS 一键部署（root）：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/MRongM/sing-box-yg/main/sb.sh) --auto
```

自动部署需要公网 IPv4、支持 BBR 的内核，以及可访问 GitHub、Cloudflare 和 WARP 注册服务的网络。它会自动生成凭据和订阅令牌，配置临时 Argo 隧道、本地 HTTP 订阅，并用 systemd 或 OpenRC 管理服务。默认 UDP 跳跃范围：Hysteria2 `42000:42100`，TUIC `54000:54100`。

**只在可接受防火墙被清理、SELinux 被改为 permissive 的新 VPS 上使用 `--auto`。** 云平台安全组仍需自行配置。检测到已有安装时会停止；中途失败可能留下部分服务或配置，不要直接重试覆盖。

已有安装更新脚本后，在 `sb` 菜单选 `9` 刷新配置；本机 Mihomo 配置为 `/etc/s-box/clmi.yaml`。临时 Argo 域名可能在重启后改变。本地 IP 订阅 URL 带访问令牌且默认使用 HTTP，请勿公开分享。

## Clash 月度使用量（可选）

[服务端安装与回滚指南](monthly-usage/README.md)：在 Linux VPS 上分别统计本月上传和下载。原订阅链接、YAML 和客户端都不需要改；不设额度或到期时间。默认部署不会启用这项功能。

## Serv00 / Hostuno

这是单独的部署方式，不支持上述 VPS 月度统计。免费 Serv00 使用代理脚本有封号风险，也不要与其他 Serv00 脚本混装。详见[上游 Serv00 说明](https://ygkkk.blogspot.com/2025/01/serv00.html)。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/MRongM/sing-box-yg/main/serv00.sh)
```

## 测试

需要 Bash、jq、Python 3 和 PyYAML。

```bash
bash -n sb.sh
python3 -B tests/test_sb_export.py sb.sh
python3 -B -m unittest discover -s tests -p 'test_auto_*.py' -v
python3 -B -m unittest discover -s tests -p 'test_busybox.py' -v
(cd monthly-usage && python3 -B -m unittest -v test_proxy_monthly)
```

可在导出测试后追加 `--mihomo /path/to/mihomo --mihomo-data-dir /path/to/mihomo-data`，验证配置能被真实 Mihomo 加载。更多上游功能见 [VPS 使用说明](https://ygkkk.blogspot.com/2023/10/sing-box-yg.html)。
