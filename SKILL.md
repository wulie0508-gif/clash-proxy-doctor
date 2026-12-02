---
name: clash-proxy-doctor
description: Diagnose Clash Verge Rev or mihomo connectivity, DNS, path MTU, TUN, system proxy, node region and real-world browsing feel on macOS, Windows and Linux. 用户提到代理卡顿、节点测速、目标站点打不开、TUN 配置漂移、系统代理恢复、节点标称地区与实际不符、或想知道哪个节点开 ChatGPT 更快时使用。
---

# Clash 链路体检与修复

用户说「卡」时，先区分是网页打不开、能打开但传得慢，还是原本正常的连接突然中断。分别核对本地网关、当前出口和实际使用的网站，再决定是否动配置。

## 三条操作边界

1. 日常扫描用 `GET /proxies/<node>/delay`，保持各选择组的 `now`。实切前先查 `/connections` 中该组的活跃连接数，说明切换会让这些连接重连，并取得用户明确同意。用户要求「固定一个」时，按要求固定后停止扫描。显式带宽参数 `--bw` 要求 `--yes`。
2. 保留用户的订阅和原配置。先做只读体检，选定一项修复，再通过 `fix.py` 备份和写入。禁止删除订阅、整份覆盖用户配置或绕过备份手改。macOS 系统代理另存可还原的快照。
3. 控制器密钥只报告「已设置」或「为空」。输出和对外分享的记录须隐去密钥、访问令牌和订阅 URL。

## 第一步　体检

```sh
python3 scripts/doctor.py --quick
python3 scripts/doctor.py
python3 scripts/doctor.py --json
```

快速体检覆盖环境、出口链、DNS、MTU。完整体检另外比较目标站点矩阵和两次 10 MB 下载。按致命、阻断、严重、注意、提示的顺序处理。先解决最高优先级的一项，用同一目标复测后再改下一项。

## 第二步　核对症状

| 症状 | 先看哪段 | 怎样判断、下一步做什么 |
| --- | --- | --- |
| 全部站点打不开（含 Google） | 环境、连通性矩阵、带宽 | 先确认控制器和混合端口。若基础站与业务站全超时，带宽端点却还有速度，先查订阅有效期与剩余流量。历史案例中，换节点无法解决套餐到期。 |
| 小请求能开，大文件/视频卡死 | 路径 MTU、带宽 | 查大包的禁止分片反馈。如果实测路径 MTU 小于运行中的 TUN MTU，按实测值调整并重试同一文件。1280 是手册中一个环境的可用值。 |
| 精确 5 秒超时、时好时坏 | DNS、国内与国际丢包 | 核对目标域名的解析结果、fake-ip 和境外 fallback。原案例只配国内 DoT，境外域名间歇解析失败。解析正常时再查链路丢包。 |
| 浏览器不行但 Codex 能用 | 矩阵的裸连/TUN 与显式代理两列 | 用显式代理请求同一目标。若显式代理通，先核对系统代理与内核的 TUN 开关。TUN 已开、裸连 HTTPS 握手仍失败且解析异常时，用 `fix.py reload` 热载，再用浏览器复测。 |
| 延迟很低但带宽接近 0 | 本地直连与经节点的 10 MB 下载 | 本地直连正常而节点持续低速，优先查节点限速或大流量受限。若大包还出现分片反馈，同时核对 MTU。 |
| 延迟低但连 ChatGPT 全失败 | `bench.py --all`、目标站点的真实请求 | 记录目标的成功次数和总次数。一次实测中，日本节点对基础站点仅 63–144 ms，当天记录的 7 个日本节点却都未连通 ChatGPT。其他站点可用时，再查目标域名的 TLS/SNI 或出口 IP 限制。 |
| 本地直连比走节点还慢 | 物理网关、直连与代理吞吐 | 两条路径都慢时先查接入网络。历史案例中，网关丢包为 0%，延迟却达到 314 ms。应先排查 Wi-Fi 拥塞或热点限速。 |
| 三次里挂一次、TLS 握手失败 | 国内与国际丢包、实际 HTTP 成功率 | 用同一时段的结果比较。国内稳定而国际侧丢包时，先查无线或国际出口质量。若网络过滤 ICMP，用 HTTP 重试结果判读。 |

这些判断来自不同时间、不同接入网络的实测。换了 Wi-Fi、热点或节点，重新测当时的链路。[十秒定位法](references/playbook.md#2-十秒定位法) · [选节点决策树](references/playbook.md#65-选节点决策树)

## 第三步　修复并复检

```sh
python3 scripts/fix.py show
python3 scripts/fix.py mtu auto
python3 scripts/fix.py stack default
python3 scripts/fix.py tun on
python3 scripts/fix.py sniffer off
python3 scripts/fix.py fakeip on
python3 scripts/fix.py reload
```

先备份，再改文件、应用运行值、读回复检。TUN 修改须通过 `patch_tun()` 读取并合并完整运行配置。只向 `PATCH /configs` 传 `tun.mtu` 时，内核曾返回成功，却把未传的 `enable` 重置为 false。修改后同时核对 MTU 和启用状态。

Verge 重启可能重新生成 `config.yaml`，覆盖 MTU 和 sniffer。修复脚本同步更新基础配置和已有的 `profiles/Merge.yaml`。运行中的内核通过 PATCH 或 reload 应用修改。若重启后发现 MTU 回退，运行 `fix.py show` 对照三方值，再用 `fix.py mtu <值>` 恢复。[配置文件的关系](references/playbook.md#72-三个不能碰的地方)

macOS 可运行 `fix.py sysproxy on`、`off` 或 `restore`。操作前先核对 Verge 管理权、活动网络服务和快照。

## 第四步　测速选节点

```sh
python3 scripts/bench.py
python3 scripts/bench.py --all
python3 scripts/bench.py --all --times 5 --json
python3 scripts/bench.py --all --bw --yes
```

1. **先测能否完成实际请求。** 用 delay 粗筛，再用目标站点和一个基础站点的真实 GET 复核候选。记录成功次数和总次数。手册当时用 ChatGPT 两次请求至少成功一次、带宽超过 300 KB/s 作为交互式 AI 的入选条件，再选中位延迟低的节点。视频或下载要求目标站点三次请求至少成功两次，再比带宽中位数。
2. **判断稳定带宽时用同一出口复测。** 切换后先发一次预热请求，丢弃结果。正式下载每次至少 10 MB，测 3 次取中位数。原记录中同一节点用 5 MB 测得 458 KB/s，改用 10 MB 测得 714–934 KB/s。默认 `bench.py` 测三次延迟、下载一次 10 MB。`--times` 控制延迟采样次数。单次下载只能作为带宽初测。[七条测速原则](references/playbook.md#41-七个原则)
3. **实切前确认流量经过待测组。** 保存主组、子组的原选择。接口返回成功后仍要读回 `now`。历史案例中，`fallback` 组忽略手动选择，`url-test` 组在下次健康检查时覆盖选择。结束或发生异常时还原并复检。另一次排障时，组里有 26 条活跃的 ChatGPT 连接，旧脚本逐个切换 25 个节点，扫描本身就造成了 25 次中断。[原始案例](references/playbook.md#42-零干扰测法首选)

curl 测量子进程通过 `proxy_env()` 清除继承的代理环境变量。曾有一次扫描继承了失效的本地代理端口，25 个节点全部显示失败。清空变量后，23/25 个节点立即恢复。[实战手册第 5.8 节](references/playbook.md#58-环境变量里的死端口让-25-个节点全部阵亡)

## 第五步　区域画像与真实体感

```sh
python3 scripts/region.py --config sub.yaml --verify --trace
python3 scripts/feel.py --sites ai,dev --times 3 --json
python3 scripts/feel.py --matrix --config sub.yaml --times 1 --limit 3
```

1. **区分名称、入口和出口。** 名称里的国旗和文字是服务商的声明。离线 MMDB 反映订阅服务器 IP 的地区和 ASN。中转节点的入口和出口可能不同。`--trace` 只记录 Cloudflare 对本次请求的观察。
2. **先看路径与成功次数。** 对照系统代理、TUN 运行状态和每个站点的 HTTP 状态。成功完成的 2xx 样本用于计时，401、403 和超时分别保留。首字节、TLS 耗时和慢样本可帮助解释网页转圈。
3. **保留慢样本。** 一位贡献者在 Mac 上测得 ChatGPT 的首字节中位数为 566 ms，P90 比中位数高 430 ms。按这套经验阈值，中位数落在「流畅」档，慢请求仍能解释时快时慢的体感。报告同时给出成功次数、采样数和抖动。
4. **无控制器时也能保持节点选择。** `--matrix` 可用导出的本地节点列表和独立 mihomo 启动临时内核。先用少量节点探测目标站点。矩阵按成功次数优先、成功样本中位延迟其次排序。`delay` 值由内核给出，候选仍须用真实请求复核。

平台目录、安装步骤和参数见 README。排障判断和 20 个历史案例见手册。[使用说明](README.md) · [实战手册](references/playbook.md)
