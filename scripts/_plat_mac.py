"""macOS network services, launchd, BSD ping and reversible proxy settings."""
from __future__ import annotations

import ctypes as C
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

from _plat_base import CommonPlatform, command, result

DEFAULT_STACK = "gvisor"
SERVICE_LABEL = "io.github.clash-verge-rev.clash-verge-service"
BUNDLE_LABEL = "io.github.clash-verge-rev.clash-verge-rev.service"
LANES = ("webproxy", "securewebproxy", "socksfirewallproxy")
PREFIX = dict(zip(LANES, ("HTTP", "HTTPS", "SOCKS")))
BYPASS = ("127.0.0.1", "localhost", "*.local", "169.254/16")
PROXY_KEYS = {p + suffix for p in PREFIX.values() for suffix in ("Enable", "Proxy", "Port")} | {"ExceptionsList"}


def candidate_dirs(home):
    support = home / "Library/Application Support"
    return [support / "io.github.clash-verge-rev.clash-verge-rev", home / ".config/clash-verge",
            support / "mihomo-party", home / ".config/clash.meta", home / ".config/clash"]


def ping_command(host, count, size, nofrag):
    cmd = ["ping", "-c", str(count), "-W", "2000"]
    if size is not None:
        cmd += ["-s", str(size)]
    if nofrag:
        cmd.append("-D")
    return [*cmd, host]


def default_route():
    route = command("route", "-n", "get", "default", optional=True)
    def field(key):
        match = re.search(rf"^\s*{key}:\s*(\S+)", route, re.M)
        return match[1] if match else None
    return {"gateway": field("gateway"), "iface": field("interface")}


def wifi_info():
    iface = default_route()["iface"]
    if not iface:
        return {}
    summary = command("ipconfig", "getsummary", iface, optional=True)
    match = re.search(r"^\s*SSID\s*:\s*(.*?)\s*$", summary, re.M)
    ssid = match[1] if match else None
    if not ssid or ssid in ("<redacted>", "(null)"):
        line = command("networksetup", "-getairportnetwork", iface, optional=True)
        match = re.match(r"Current (?:Wi-Fi|AirPort) Network:\s*(.+)$", line, re.I)
        ssid = match[1].strip() if match else None
    if not ssid or ssid in ("<redacted>", "(null)"):
        return {}
    info = {"ssid": ssid}
    raw = command("system_profiler", "SPAirPortDataType", "-json", optional=True)
    try:
        radios = json.loads(raw).get("SPAirPortDataType", [])
    except ValueError:
        return info
    for radio in radios:
        for dev in radio.get("spairport_airport_interfaces", []):
            if dev.get("_name") != iface:
                continue
            network = dev.get("spairport_current_network_information") or {}
            for key, label in (("signal", "spairport_signal_noise"), ("channel", "spairport_network_channel"),
                               ("rate", "spairport_network_rate")):
                if label in network:
                    info[key] = str(network[label])
    return info


def verge_running():
    # Match the UI executable. The helper and standalone mihomo cannot own Verge's switch.
    return bool(command("pgrep", "-ix", "clash-verge|Clash Verge|Clash Verge Rev", optional=True))


def tun_diagnostics(device=None):
    root = Path("/Library/PrivilegedHelperTools")
    choices = [(SERVICE_LABEL, root / SERVICE_LABEL),
               (BUNDLE_LABEL, root / (BUNDLE_LABEL + ".bundle") / "Contents/MacOS/clash-verge-service"),
               (BUNDLE_LABEL, root / BUNDLE_LABEL / "clash-verge-service")]
    installed = [(label, path) for label, path in choices if path.is_file()]
    label = installed[0][0] if installed else SERVICE_LABEL
    loaded = False
    for candidate in dict.fromkeys([label, SERVICE_LABEL, BUNDLE_LABEL]):
        try:
            rc = subprocess.run(["launchctl", "print", "system/" + candidate],
                                capture_output=True, timeout=5).returncode
        except (OSError, subprocess.TimeoutExpired):
            break
        if rc == 0:
            label, loaded = candidate, True
            break
    interfaces = command("ifconfig", "-a", optional=True)
    up = [name for name, flags in re.findall(r"^(utun\d+):\s+flags=\w+<([^>]+)>", interfaces, re.M)
          if "UP" in flags.split(",")]
    return {"helper_installed": bool(installed), "helper_running": loaded, "helper_label": label,
            "utun_up": bool(up), "utun_iface": device if device in up else next(iter(up), None),
            "app_running": verge_running() or bool(command("pgrep", "-ix", "mihomo|verge-mihomo", optional=True))}


def service_for_device(order, device):
    name = None
    matches = []
    for line in order.splitlines():
        header = re.match(r"^\((\d+|\*)\)\s*(.+?)\s*$", line)
        if header:
            name = header[2] if header[1] != "*" and not header[2].startswith("*") else None
        elif name:
            dev = re.search(r"\bDevice:\s*([^\s,)]+)\s*\)", line)
            if dev:
                if dev[1] == device:
                    matches.append(name)
                name = None
    if len(matches) != 1:
        raise RuntimeError("默认路由接口未对应唯一启用的网络服务，已停止修改")
    return matches[0]


def active_service():
    route = command("route", "-n", "get", "default")
    iface = re.search(r"^\s*interface:\s*(\S+)", route, re.M)
    if not iface:
        raise RuntimeError("没有可识别的 IPv4 默认路由")
    return service_for_device(command("networksetup", "-listnetworkserviceorder"), iface[1])


def proxy_state(service):
    state = {}
    for lane in LANES:
        output = command("networksetup", "-get" + lane, service)
        fields = dict(line.split(": ", 1) if ": " in line else (line.rstrip(":"), "")
                      for line in output.splitlines() if ":" in line)
        if fields.get("Enabled") not in ("Yes", "No") or not {"Server", "Port"} <= fields.keys():
            raise RuntimeError(f"无法读取 {lane} 完整状态")
        state[lane] = {"enabled": fields["Enabled"] == "Yes", "server": fields["Server"].strip(),
                       "port": int(fields["Port"] or 0),
                       "authenticated": fields.get("Authenticated Proxy Enabled", "0") in ("1", "Yes")}
    bypass = command("networksetup", "-getproxybypassdomains", service)
    state["bypass"] = [] if bypass.startswith("There aren't any bypass domains set") else bypass.splitlines()
    return state


class _AuthorizationNeeded(RuntimeError):
    pass


def _preferences(service, *, service_id=None, replace=None):
    try:
        return _native_preferences(service, service_id, replace, interactive=False)
    except _AuthorizationNeeded:
        desktop_user = os.stat("/dev/console").st_uid == os.geteuid()
        if os.geteuid() == 0 or os.getenv("CI") == "true" or not (desktop_user or sys.stdin.isatty()):
            raise RuntimeError("精确恢复网络偏好需要系统授权，请在已登录的 macOS 会话中重新执行") from None
        return _native_preferences(service, service_id, replace, interactive=True)


def _native_preferences(service, service_id, replace, interactive):
    """Read/restore the exact keys, including absent endpoints, using Apple's SystemConfiguration.
    Keychain credentials and unrelated PAC/WPAD settings are outside this edit.
    """
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    sc = C.CDLL("/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration")
    ptr, size, flag = C.c_void_p, C.c_long, C.c_ubyte

    def bind(lib, name, result, *args):
        func = getattr(lib, name)
        func.restype, func.argtypes = result, list(args)
        return func

    release = bind(cf, "CFRelease", None, ptr)
    make_string = bind(cf, "CFStringCreateWithCString", ptr, ptr, C.c_char_p, C.c_uint32)
    as_data = bind(cf, "CFPropertyListCreateData", ptr, ptr, ptr, size, size, ptr)
    data_len = bind(cf, "CFDataGetLength", size, ptr)
    data_bytes = bind(cf, "CFDataGetBytePtr", ptr, ptr)
    with ExitStack() as stack:
        def own(obj):
            if not obj:
                raise RuntimeError("SystemConfiguration 无法读取或创建网络偏好")
            stack.callback(release, obj)
            return obj

        def string(text):
            return own(make_string(None, text.encode(), 0x08000100))

        def decode(obj):
            data = own(as_data(None, obj, 200, 0, None))
            return plistlib.loads(C.string_at(data_bytes(data), data_len(data)))

        title = string("clash-proxy-doctor")
        if not interactive:
            prefs = own(bind(sc, "SCPreferencesCreate", ptr, ptr, ptr, ptr)(None, title, None))
        else:
            security = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
            auth = ptr()
            if bind(security, "AuthorizationCreate", C.c_int, ptr, ptr, C.c_uint32, C.POINTER(ptr))(
                    None, None, 0, C.byref(auth)) != 0:
                raise RuntimeError("无法获取系统网络设置授权")
            stack.callback(bind(security, "AuthorizationFree", C.c_int, ptr, C.c_uint32), auth, 0)
            prefs = own(bind(sc, "SCPreferencesCreateWithAuthorization", ptr, ptr, ptr, ptr, ptr)(
                None, title, None, auth))
        if replace is not None:
            if not bind(sc, "SCPreferencesLock", flag, ptr, flag)(prefs, False):
                raise _AuthorizationNeeded("无法锁定网络设置，请检查权限或其他网络设置操作")
            stack.callback(bind(sc, "SCPreferencesUnlock", flag, ptr), prefs)

        current = own(bind(sc, "SCNetworkSetCopyCurrent", ptr, ptr)(prefs))
        services = own(bind(sc, "SCNetworkSetCopyServices", ptr, ptr)(current))
        at = bind(cf, "CFArrayGetValueAtIndex", ptr, ptr, size)
        get_name = bind(sc, "SCNetworkServiceGetName", ptr, ptr)
        get_id = bind(sc, "SCNetworkServiceGetServiceID", ptr, ptr)
        for idx in range(bind(cf, "CFArrayGetCount", size, ptr)(services)):
            item = at(services, idx)
            item_name = get_name(item)
            if not item_name or decode(item_name) != service:
                continue
            identity = decode(get_id(item))
            if service_id and identity != service_id:
                raise RuntimeError("网络服务标识已改变，请切回快照所属的网络位置")
            proto = own(bind(sc, "SCNetworkServiceCopyProtocol", ptr, ptr, ptr)(item, string("Proxies")))
            raw = bind(sc, "SCNetworkProtocolGetConfiguration", ptr, ptr)(proto)
            original = decode(raw) if raw else {}
            saved = {k: v for k, v in original.items() if k in PROXY_KEYS}
            if replace is not None:
                merged = {k: v for k, v in original.items() if k not in PROXY_KEYS}
                merged.update({k: v for k, v in replace.items() if k in PROXY_KEYS})
                blob = plistlib.dumps(merged, fmt=plistlib.FMT_BINARY)
                data = own(bind(cf, "CFDataCreate", ptr, ptr, C.c_char_p, size)(None, blob, len(blob)))
                config = own(bind(cf, "CFPropertyListCreateWithData", ptr, ptr, ptr, size, ptr, ptr)(
                    None, data, 0, None, None))
                if not bind(sc, "SCNetworkProtocolSetConfiguration", flag, ptr, ptr)(proto, config):
                    raise RuntimeError("系统拒绝写入网络服务")
                for operation in ("SCPreferencesCommitChanges", "SCPreferencesApplyChanges"):
                    if not bind(sc, operation, flag, ptr)(prefs):
                        raise _AuthorizationNeeded("网络偏好提交或应用失败，请检查系统授权")
            return identity, saved
    raise RuntimeError("当前网络位置中找不到快照所属的网络服务")


@contextmanager
def _locked(directory):
    import fcntl
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / ".sysproxy.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _save(path, data):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _matches(state, action, port, host="127.0.0.1"):
    if action == "off":
        return all(not state[k]["enabled"] for k in LANES)
    return all(state[k]["enabled"] and state[k]["server"] == host and
               state[k]["port"] == port for k in LANES) and set(BYPASS) <= set(state["bypass"])


def _set_service(service, action, port, before, identity, raw, host="127.0.0.1"):
    """Apply to an identity pinned before changing the Verge preference."""
    if _matches(before, action, port, host):
        return
    domains = list(dict.fromkeys([*before["bypass"], *BYPASS]))
    if action == "on" and any(before[k]["authenticated"] for k in LANES):
        # Only change addresses, ports, flags and bypasses. Do not replace a Keychain entry.
        target = dict(raw, ExceptionsList=domains)
        for pre in PREFIX.values():
            target.update({pre + "Enable": 1, pre + "Proxy": host, pre + "Port": port})
        _preferences(service, service_id=identity, replace=target)
    else:
        for lane in LANES:
            if action == "on":
                command("networksetup", "-set" + lane, service, host, str(port))
            elif before[lane]["enabled"]:
                command("networksetup", "-set" + lane + "state", service, "off")
        if action == "on" and domains != before["bypass"]:
            command("networksetup", "-setproxybypassdomains", service, *domains)
    if not _matches(proxy_state(service), action, port, host):
        raise RuntimeError("系统代理复检与请求状态不符")


def _restore_service(snapshot):
    service = snapshot["service"]
    identity, raw = _preferences(service, service_id=snapshot["id"])
    if raw != snapshot["raw"]:
        _preferences(service, service_id=identity, replace=snapshot["raw"])
    if (_preferences(service, service_id=identity)[1] != snapshot["raw"]
            or proxy_state(service) != snapshot["state"]):
        raise RuntimeError("系统代理与快照不一致，快照已保留")


def _configure(platform, action, port, settings, write_verge):
    path = Path.home() / ".cache/clash-proxy-doctor/sysproxy-snapshot.json"
    directory = str(settings["verge_dir"]) if settings["verge_dir"] else None
    managed = settings["sysproxy"] == "true" and verge_running()
    if action == "on" and managed:
        actual = proxy_state(active_service())
        print("  由 Verge 管理，已核对 HTTP、HTTPS、SOCKS 和绕过列表")
        if not _matches(actual, "on", port):
            raise RuntimeError("系统状态与 Verge 开关不一致，请在 Verge 中重新应用")
        return
    print("  macOS 可能显示系统授权或钥匙串提示。", flush=True)
    with _locked(path.parent):
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if action == "restore":
            if not saved:
                raise ValueError("没有可还原的系统代理快照")
            if saved["directory"] != directory:
                raise ValueError("当前客户端配置目录与快照不同，请切回原目录")
            _, raw = _preferences(saved["service"], service_id=saved["id"])
            if managed and (raw != saved["raw"] or proxy_state(saved["service"]) != saved["state"]):
                raise RuntimeError("由 Verge 管理，请退出 Verge 后再次运行 sysproxy restore")
            write_verge(settings, saved["verge"])
            if managed:
                if (_preferences(saved["service"], service_id=saved["id"])[1] != saved["raw"]
                        or proxy_state(saved["service"]) != saved["state"]):
                    raise RuntimeError("Verge 代理状态已变化，快照已保留")
            else:
                platform.sysproxy_restore(saved)
            path.unlink()
            print("  系统代理、绕过列表和 Verge 开关已还原并复检")
            return

        prior = platform.sysproxy_snapshot()
        service, identity = prior["service"], prior["id"]
        prior.update(directory=directory, verge=settings["sysproxy"])
        if saved and (saved["id"] != identity or saved["directory"] != directory):
            raise RuntimeError("已有另一网络服务或客户端的快照，请先还原")
        if not saved:
            _save(path, prior)
        write_verge(settings, action)
        if managed:
            print("  由 Verge 管理，已更新 Verge 开关并复检")
            if not _matches(proxy_state(service), action, port):
                raise RuntimeError("Verge 尚未应用新状态，请在应用中核对；可用 restore 还原")
            return
        try:
            platform._apply_pinned(prior, "127.0.0.1", port, action == "on")
        except (ValueError, OSError, RuntimeError):
            write_verge(settings, prior["verge"])
            platform.sysproxy_restore(prior)
            raise
        print(f"  {service}：HTTP、HTTPS、SOCKS 和绕过列表已复检；restore 可还原快照")


class MacPlatform(CommonPlatform):
    name = "macos"
    DEFAULT_STACK = DEFAULT_STACK
    candidate_dirs = staticmethod(candidate_dirs)
    ping_command = staticmethod(ping_command)
    wifi_info = staticmethod(wifi_info)
    default_route = staticmethod(default_route)
    def tun_diagnostics(self):
        return tun_diagnostics()

    def tun_diagnostics_for(self, device):
        return tun_diagnostics(device)

    def app_running(self):
        return verge_running() or bool(command("pgrep", "-ix", "mihomo|verge-mihomo", optional=True))

    def link_mtu(self):
        iface = self.default_route()["iface"]
        if not iface:
            return None
        line = command("ifconfig", iface, optional=True)
        match = re.search(r"\bmtu (\d+)", line)
        return int(match[1]) if match else None

    def listening_ports(self):
        text = command("lsof", "-nP", "-a", "-iTCP", "-sTCP:LISTEN", "-Fn", optional=True)
        return sorted({int(n) for n in re.findall(r"^n.*:(\d+)$", text, re.M)})

    def measurement_proxy(self, url):
        from urllib.parse import urlsplit
        from urllib.request import proxy_bypass_macosx_sysconf

        target = urlsplit(url)
        if proxy_bypass_macosx_sysconf(target.hostname):
            return None
        raw = command("scutil", "--proxy")
        settings = dict(re.findall(r"^  (\w+) : ([^\n]+)$", raw, re.M))
        if any(settings.get(key) == "1" for key in ("ProxyAutoConfigEnable", "ProxyAutoDiscoveryEnable")):
            raise RuntimeError("系统使用自动代理（PAC/WPAD），无法为该目标确认浏览器路径")
        for prefix, scheme in ((target.scheme.upper(), "http"), ("SOCKS", "socks5h")):
            if settings.get(prefix + "Enable") == "1":
                host = settings.get(prefix + "Proxy")
                port = settings.get(prefix + "Port")
                if not host or not port or not port.isdigit():
                    raise RuntimeError("系统代理地址或端口不完整")
                if ":" in host and not host.startswith("["):
                    host = f"[{host}]"
                return f"{scheme}://{host}:{port}"
        return None

    def sysproxy_get(self):
        service = active_service()
        lane = proxy_state(service)["webproxy"]
        return {"enabled": lane["enabled"], "server": lane["server"], "port": lane["port"], "service": service}

    def sysproxy_snapshot(self):
        service = active_service()
        identity, raw = _preferences(service)
        return {"service": service, "id": identity, "raw": raw, "state": proxy_state(service)}

    def _apply_pinned(self, snap, host, port, on):
        if active_service() != snap["service"] or _preferences(snap["service"], service_id=snap["id"])[0] != snap["id"]:
            raise RuntimeError("默认服务已改变，请重新核对")
        _set_service(snap["service"], "on" if on else "off", port, snap["state"], snap["id"], snap["raw"], host)
        return result("已复检系统代理", snap["service"])

    def sysproxy_set(self, host, port, on):
        return self._apply_pinned(self.sysproxy_snapshot(), host, port, on)

    def sysproxy_restore(self, snap):
        _restore_service(snap)
        return result("已复检快照", snap["service"])

    def configure_proxy(self, action, port, settings, write_verge):
        _configure(self, action, port, settings, write_verge)


Backend = MacPlatform
