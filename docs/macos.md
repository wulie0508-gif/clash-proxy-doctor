# macOS 使用说明

## 配置与权限

使用 Python 3.9 或更新版本、系统自带的 curl、ping 和运行中的 mihomo。体检、读取内核、日常测速均以当前用户身份运行。Clash Verge Rev、Mihomo Party 或 ClashX Meta 可以提供本地控制器。不同发行版的客户端配置和服务模式支持范围见验收记录。

查找配置时优先使用 `CLASH_VERGE_DIR`，随后按顺序检查以下目录。

1. `~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev`
2. `~/.config/clash-verge`
3. `~/Library/Application Support/mihomo-party`
4. `~/.config/clash.meta`
5. `~/.config/clash`

Verge 从 `profiles.yaml` 的 current UID 读取所选订阅。单文件客户端从 `config.yaml` 读取 DNS。运行 `python3 scripts/_env.py` 可核对命中的目录、配置文件和端口。本机控制器失联时，体检尝试 9090、9097、6170。遇到认证错误时保留原端点。需要给后续修复进程指定端口时设置 `CLASH_API`。

## Helper 与 TUN

Verge 的服务模式需要安装并授权其特权 helper。打开 **Clash Verge → 设置 → 服务模式**，完成安装和系统授权，然后运行 `python3 scripts/doctor.py --quick` 与 `python3 scripts/fix.py show`。对照文件里的启用意图、内核实际的 enable、设备名及 ifconfig 的 UP 状态。已安装的其他 VPN 也会创建 utun。

诊断会根据安装布局核对 launchd 服务。已经安装但尚未加载时，按 doctor 给出的实际标签操作。Verge Rev 2.5.10 的验收实例为 `io.github.clash-verge-rev.clash-verge-rev.service`。系统管理员可用 `launchctl print system/<实际标签>` 检查服务，用 `sudo launchctl kickstart -k system/<实际标签>` 重新启动已加载的服务。首次安装和授权在 Verge 内完成。

`fix.py stack default` 在 macOS 使用 gvisor。改栈、MTU、启用状态时，fix 先从内核读取完整 tun，合并目标值、应用并读回。修改后再次核对 enable 与设备。手动 MTU 示例为 `python3 scripts/fix.py mtu 1400`。

## 系统代理与还原

`fix.py sysproxy on` 从默认路由取得接口，并反查唯一启用的网络服务。程序记录该服务的原始代理字段、HTTP/HTTPS/SOCKS、绕过列表和 Verge 开关。端口来自混合端口配置。已有绕过项会保留。修改可能触发 macOS 授权窗口。

`off` 关闭启用标志。`restore` 复原首次修改前的服务器、端口、启用标志和绕过列表。连续 on/off 共享同一个快照，位置为 `~/.cache/clash-proxy-doctor/sysproxy-snapshot.json`。已登录桌面按系统提示授权。运行中的 Verge 已接管系统代理时，on 只核对系统实际状态。还原遇到管理权冲突时，请先退出 Verge，再运行 restore。

## 物理接口与无线

环境段读出默认网络接口、网关、网关的一次 ping 和接口 MTU。在无线网络下，程序先读取 `ipconfig getsummary <iface>`，再按需调用 `networksetup -getairportnetwork` 与 `system_profiler SPAirPortDataType`。有线接口或系统隐藏 SSID 时省略无线行。BSD ping 的禁止分片参数为 `-D`，单包等待时间以毫秒计。

## Reproduce a diagnosis

Run `python3 scripts/_env.py`, then `python3 scripts/doctor.py --quick`. Match the reported utun name to the device returned by the running core. To test a repair, change one setting and read it back with `python3 scripts/fix.py show`. The native acceptance record identifies the client version, commands, measurements and hardware limits. [原生验收记录](../references/macos-validation.md)

## 区域与体感

**核对节点地区。** `region.py` 显示服务商声明的地区。`--config sub.yaml --verify` 解析订阅的 `proxies` 列表，用本地 `Country.mmdb` 和 `ASN.mmdb` 核对入口 IP，可用 `--country`、`--asn` 指定库。仅提供 `proxy-providers` 的客户端可先导出含节点的 YAML。入口查询会解析域名。加 `--trace` 后，Cloudflare 返回本次请求的出口 IP、地区和接入机房。分流、中转和不同域名都可能改变所见出口。

**测量打开网页的等待。** `feel.py` 对同一目标记录 DNS、TCP、TLS 和首字节。macOS 下 curl 需要显式指定系统代理才能使用它。工具读取目标对应的代理及绕过规则，遇到自动代理脚本（PAC/WPAD）无法确定路径时跳过该目标。内核不可达时会标明 TUN 状态未知。使用系统代理时，DNS 和 TCP 耗时包含连接代理的过程。

**读采样结果。** 先看 HTTP 状态和成功次数，再看成功完成的 2xx 请求。首字节采用中位数，至少两次成功时计算 P90 与中位数之差。对话 AI 的 0.4、0.9、1.8 秒是本工具用于分档的经验阈值。少量请求的 P90 常由最慢一次决定。一次 Mac 实测中，ChatGPT 首字节中位数为 566 ms，P90 比中位数高 430 ms。网页响应、登录后的操作、模型开始输出分别需要对应的测量。

**无控制器时比较节点。** `feel.py --matrix --config sub.yaml --times 1 --limit 3` 从本地订阅读取节点，使用已安装的独立 mihomo 启动临时内核。可用 `--mihomo` 或 `MIHOMO_BIN` 指定程序。临时内核仅在回环地址提供带随机密钥的控制器，关闭 TUN、DNS 服务和入站代理端口。进程退出时清理临时配置。已有控制器时可用 `--group` 选组，`--sites` 选目标。矩阵报告各次 `GET /proxies/<node>/delay` 的成功数和成功样本中位数。
