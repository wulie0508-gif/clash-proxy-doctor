# Changelog

## 未发布 · macOS 区域与体感补充

- 整合 tongrayna2003 提供的 macOS 补丁。`region.py` 核对名称地区、订阅服务器入口与当前请求出口，支持本地国家和 ASN MMDB。[贡献 PR #1](https://github.com/wulie0508-gif/clash-proxy-doctor/pull/1)
- `feel.py` 记录 HTTP 状态、首字节中位数和慢样本。macOS 按目标读取系统代理，分别标注 TUN 已开、已关或未确认。
- `feel.py --matrix` 支持现有 HTTP 控制器，也支持用本地订阅启动独立临时 mihomo。两种方式均保留现有节点选择，按成功次数和中位延迟比较候选。
- `install.py --bin` 增加 `clash-region` 和 `clash-feel` 命令。

## 0.2.0 · macOS 移植

- Intel macOS 15.7.9 清单通过 17/17 项，快速体检实测 8.95 秒。完整表记录每个命令、浏览器主文档 HTTP 状态和内核入站，另附 Apple Silicon 的 30 项原生断言。[验收表](references/macos-validation.md)
- 新增 Darwin、Windows、Linux 平台接口。macOS 从默认路由发现网络服务、网关和物理 MTU，按活动接口读取 Wi-Fi。有线连接省略 SSID。
- Darwin ping 解析小数丢包率、RTT 和分片信息，系统报告路径 MTU 时结束阶梯探测。Linux 使用 iputils 的禁止分片参数。
- macOS 系统代理支持 HTTP、HTTPS、SOCKS、绕过列表、首份快照和精确还原。TUN 诊断读取 helper、launchd 和内核运行设备。macOS 默认栈为 gvisor。
- 体检保持只读。测速支持按当前出口和组比较，组带宽测试需要显式确认。配置变更先备份，TUN 更新合并运行中的完整配置。
- 提供两种安装入口、结构化输出、脱敏实战手册、离线测试及一次性 macOS 集成验收。每项原生命令的实测记录及物理 Wi-Fi 验证边界均列于验收表。[macOS 验收](references/macos-validation.md)

## 0.1.0 · Windows 实战版

- 建立六段检查、按严重度排列的结论、零切换延迟扫描，以及按需备份和修复。
- 收录多个接入网络下的测量，包含低延迟与业务可用性差异、TCP 慢启动、路径 MTU 和配置漂移案例。[实战记录](references/playbook.md)
