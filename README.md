# sing-box-yg 订阅修复版

本仓库复刻自 [yonggekkk/sing-box-yg](https://github.com/yonggekkk/sing-box-yg)，保留上游作者信息及 GPL-3.0 许可。

修复自定义 VMess 地址、域名或 Argo 地址文件为空时覆盖默认值的问题。这类配置可能导出空的 `server` 或 `ws-opts.headers.Host`，造成 Mihomo 拒绝加载。空文件、仅换行和仅空白的内容现在会沿用默认值；未配置域名时使用节点地址作为 WebSocket Host。非空自定义配置保持有效。

脚本的安装、版本检查与更新从本复刻仓库下载，避免更新重新引入上游的空配置问题。上游默认端口、DNS 和路由配置保持原样，修复不携带任何服务器上的节点凭证或订阅路径。

安装修复版：

```bash
bash <(wget -qO- https://raw.githubusercontent.com/MRongM/sing-box-yg/main/sb.sh)
```

全新 VPS 一键部署（使用 root 执行）：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/MRongM/sing-box-yg/main/sb.sh) --auto
```

`--auto` 安装最新正式版 sing-box，自动生成独立的协议密钥、WARP 凭据和订阅令牌，配置 BBR/fq、Cloudflare 临时隧道和本地订阅。参照现有部署，UDP `42000:42100` 转发到 Hysteria2 主端口，`54000:54100` 转发到 Tuic 主端口。依赖检查不受旧的首次安装标记影响，安装失败会立即停止。

自动模式统一处理这些初始设置，无需继续选择菜单：

| 设置 | 自动模式行为 |
| --- | --- |
| 五种代理协议 | 自动生成配置，使用 IPv4 监听并检查实际 TCP/UDP 监听端口 |
| VMess TLS | 关闭，配合 Cloudflare 临时隧道；其余 TLS 协议使用自签证书 |
| 系统防火墙 | 停用 firewalld/ufw/nftables 服务，清理 nftables 和 IPv4/IPv6 过滤规则，默认策略允许 |
| SELinux | 处于 enforcing 时切换为 permissive，并保存该启动设置 |
| BBR/fq、UDP 转发 | 立即应用并配置开机恢复 |
| 临时隧道 | 注册为 `sbyg-argo` 系统服务；就绪后刷新订阅，重启或失败重启后也会刷新变化的域名 |
| 订阅 HTTP | 自动安装 BusyBox httpd，以 `sbyg-subscription` 系统服务监听公网接口和随机端口 |
| 服务管理 | systemd 或 OpenRC 自动启动并监督进程，无需 cron |
| 最终验证 | 检查三个文件非空、Sing-box JSON 合法，并比较本机 HTTP 返回内容与本地文件，成功后才输出订阅链接 |

**一键部署会清理目标主机防火墙，并将 SELinux enforcing 改为 permissive。** 请只用于允许这样操作的新 VPS；云服务商的安全组仍需自行开放协议、订阅和 UDP 跳跃端口，脚本无法修改云控制台的规则。检测到已有 `/etc/s-box`、`/root/websbox`、`/usr/bin/sb` 或 sing-box 服务时会停止，避免覆盖已有安装。自动模式当前需要公网 IPv4、支持 BBR 的内核、可访问 GitHub/Cloudflare 的网络以及可用的 WARP 注册服务；失败后可能留下已安装的部分文件或规则，需要检查后再处理。

订阅链接包含访问令牌，且本地 IP 订阅使用 HTTP，应仅提供给信任的客户端。Cloudflare 临时隧道的域名可能在重启后改变，不适合作为永久域名。

已有安装可以替换脚本后，在 `sb` 菜单选择 `9` 刷新配置。脚本路径是 `/usr/bin/sb`，Mihomo 配置路径是 `/etc/s-box/clmi.yaml`。

本修复面向 Mihomo。回归测试覆盖空覆盖值、显式自定义值、缺少域名、TLS 模式、四种 Argo 状态及旧版内核导出分支；测试只在临时目录执行导出函数。

运行测试需要 Bash、jq、Python 3 和 PyYAML：

```bash
bash -n sb.sh
python3 tests/test_sb_export.py sb.sh
python3 -m unittest discover -s tests -p 'test_busybox.py' -v
python3 -m unittest discover -s tests -p 'test_auto_deploy.py' -v
python3 -m unittest discover -s tests -p 'test_auto_services.py' -v
```

如需同时验证实际导出文件能被 Mihomo 加载：

```bash
python3 tests/test_sb_export.py sb.sh --mihomo /path/to/mihomo --mihomo-data-dir /path/to/mihomo-data
```

---

以下保留上游项目说明；其中本项目安装命令已指向本复刻仓库。

### 一、Sing-box-yg精装桶一键五协议共存脚本（VPS专用）
### 二、Serv00/Hostuno-sb-yg多平台一键三协议共存脚本（Serv00/Hostuno专用）

### 注：本项目分享订阅节点都为本地化生成，不使用节点转换、订阅器等第三方外链引用，无需担心节点订阅被外链作者查看

### 交流平台：[甬哥博客地址](https://ygkkk.blogspot.com)、[甬哥YouTube频道](https://www.youtube.com/@ygkkk)、[甬哥TG电报群组](https://t.me/+jZHc6-A-1QQ5ZGVl)、[甬哥TG电报频道](https://t.me/+DkC9ZZUgEFQzMTZl)

----------------------------------------------------------------
#### 推荐推广：极简 + 轻量 + 快速的多协议的ArgoSBX脚本，请移步到[ArgoSBX脚本项目](https://github.com/yonggekkk/argosbx)

--------------------------------------------------------------

### 一、Sing-box-yg精装桶小白专享一键五协议共存脚本（VPS专用）

* 支持人气最高的五大协议：Vless-reality-vision、Vmess-ws(tls)/Argo、Hysteria-2、Tuic-v5、Anytls

* 支持纯IPV6、纯IPV4、双栈VPS，支持amd与arm架构，支持alpine系统，推荐使用最新的Ubuntu系统

* 小白简单模式：无需域名证书，回车三次就安装完成，复制、扫描你要的节点配置

#### 相关说明及注意点请查看[甬哥博客说明与Sing-box视频教程](https://ygkkk.blogspot.com/2023/10/sing-box-yg.html)

#### 视频教程：
[SSH连不上？使用VPS内置SSH，配合一键功能化脚本命令，小白也能快速搭节点！（Racknerd等所有VPS通用）](https://youtu.be/vhqPG9h8PB4)

[Racknerd VPS：小白自建最强翻墙代理协议组合方案；高速、稳定、无视IP被封；解决Google gemini无法使用问题](https://youtu.be/aGEmCu503V8)

[🥇搭建代理9大问题排行榜：第4名全网99%的人被误导！第1名每个人都被折腾到爆！](https://youtu.be/pJwJBqBkcfw)

[🥇2025年度代理协议"拉到夯"综合排名](https://youtu.be/IoFtykGXDao)

[Sing-box精装桶小白一键脚本（一）：配置文件通吃SFA/SFI/SFW三平台客户端，Argo隧道、双证书切换、域名分流](https://youtu.be/QwTapeVPeB0)

[Sing-box精装桶小白一键脚本（二）：纯IPV6 VPS搭建，CDN优选IP设置汇总，全平台多种客户端一个脚本全套带走](https://youtu.be/kmTgj1DundU)

[Sing-box精装桶小白一键脚本（三）：自建gitlab私有订阅链接一键同步推送全平台，WARP分流ChatGPT，SFW电脑客户端支持订阅链接](https://youtu.be/by7C2HU6-fU)

[Sing-box精装桶小白一键脚本（四）：vmess协议CDN优选IP多形态设置(详见说明图)](https://youtu.be/Qfm8DbLeb6w)

[Sing-box精装桶小白一键脚本（五）：集成oblivion warp免费vpn功能，本地WARP+赛风VPN切换分流(30个国家IP)](https://youtu.be/5Y6NPsYPws0)

[Sing-box精装桶五合一脚本重磅更新（六）：新增AnyTLS协议；本地IP订阅自动同步更新，通吃Clash/Mihomo、Sing-box与聚合节点](https://youtu.be/LF0-n6-Z6kI)

### VPS专用一键脚本如下：快捷方式：```sb```

```
bash <(wget -qO- https://raw.githubusercontent.com/MRongM/sing-box-yg/main/sb.sh)
```
或者
```
bash <(curl -Ls https://raw.githubusercontent.com/MRongM/sing-box-yg/main/sb.sh)
```

一键快捷命令现实本地IP订阅：```printf '3\n8\n1\n订阅密码' | sb```

一键快捷命令现实Argo临时隧道：```printf '3\n3\n1\n1' | sb```

一键快捷命令现实Argo固定隧道：```printf '3\n3\n2\n1\n固定密钥\n固定域名' | sb```

一键快捷命令现实域名分流：```printf '5\n2\n1\n后缀域名1 后缀域名2' | sb```


### Sing-box-yg脚本界面预览图（注：相关参数随意填写，仅供围观）

![1d5425c093618313888fe41a55f493f](https://github.com/user-attachments/assets/2b4b04a6-2de4-499a-afa1-ed78bccc50a8)

-----------------------------------------------------

### 二、Serv00/Hostuno一键三协议共存脚本（Serv00/Hostuno专用）：

* 目前免费Serv00使用代理脚本有被封账号的风险，收费版Hostuno不受影响，可正常使用

* 切勿与其他Serv00脚本混用！！！

* 引用[老王eooce](https://github.com/eooce/Sing-box/blob/test/sb_00.sh)、[frankiejun](https://github.com/frankiejun/serv00-play/blob/main/start.sh)相关功能，支持一键三协议：vless-reality、vmess-ws(argo)、hysteria2

* 主要增加reality协议默认支持 CF vless/trojan 节点的proxyip以及非标端口的优选反代IP功能

* 聚合通用节点分享，支持到22个节点：三协议各自三个IP，argo全覆盖13个端口节点，已添加不死优选IP

#### 相关说明及注意点请查看[甬哥博客说明与Serv00视频教程](https://ygkkk.blogspot.com/2025/01/serv00.html)

#### 视频教程：

[Serv00免费代理脚本最终教程（一）：独家支持三个IP自定义安装，支持Proxyip+反代IP、支持Argo临时/固定隧道+CDN回源；支持五个节点的Sing-box与Clash订阅配置输出](https://youtu.be/2VF9D6z2z7w)

[Serv00免费代理脚本最终教程（二）：Serv00不必再登录SSH了，部署保活融为一体，独家支持Github、VPS、软路由多平台多账户通用部署，四大方案总有一款适合你](https://youtu.be/rYeX1iU_iZ0)

[Serv00免费代理脚本最终教程（三）：多功能网页生成【保活+重启+重置端口+查看订阅节点】、随意重置端口功能；Github+Workers自动执行保活功能任你选！](https://youtu.be/9uCfFNnjNc0)

[Serv00免费代理脚本最终教程（四）：重大更新！支持Argo临时/固定隧道相互切换，实时更新节点信息；完美适配Serv00收费版Hostuno.com](https://youtu.be/XN6_vpz1NhE)

[Serv00免费代理脚本最终教程（五）：Github、VPS、软路由多平台脚本大更新！支持多功能网页，Cron内射保活+网页外射保活，任你选](https://youtu.be/tKaBdbU4G4s)

### Serv00/Hostuno-sb-yg一键脚本 

* Argo高度自定义：可以重置临时隧道; 可以继续使用上回的固定隧道; 也可以更换固定隧道的域名或token

```
bash <(curl -Ls https://raw.githubusercontent.com/MRongM/sing-box-yg/main/serv00.sh)
```

#### Serv00/Hostuno-sb-yg脚本界面预览图，仅限方案一的SSH端安装脚本（注：仅供围观）
![a6b776a094566ab14e88fdcd70ba9e9](https://github.com/user-attachments/assets/90a918ed-aec7-4a1f-8159-97f3acfd0092)


-----------------------------------------------------
### 感谢支持！微信打赏甬哥侃侃侃ygkkk
![41440820a366deeb8109db5610313a1](https://github.com/user-attachments/assets/5cd2d891-ae54-4397-8211-ac4c6d1099c9)

---------------------------------------
### 感谢你右上角的star🌟
[![Stargazers over time](https://starchart.cc/yonggekkk/sing-box-yg.svg)](https://starchart.cc/yonggekkk/sing-box-yg)

---------------------------------------
#### 声明：所有代码来源于Github社区与ChatGPT的整合
