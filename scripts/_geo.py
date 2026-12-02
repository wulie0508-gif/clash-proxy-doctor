#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Name-based regional labels and local MMDB lookups for the subscription entry IP."""
from __future__ import annotations

import ipaddress
import socket
import re
import struct
from pathlib import Path

# ----------------------------------------------------------------- 国旗

def flag_of(iso: str | None) -> str:
    """ISO 3166-1 alpha-2 → 国旗 emoji。"""
    if not iso or not re.fullmatch(r"[A-Za-z]{2}", iso):
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in iso.upper())


def _flag_iso(name: str) -> str | None:
    """从名称里的国旗 emoji 反解 ISO。"""
    for i in range(len(name) - 1):
        a, b = ord(name[i]), ord(name[i + 1])
        if 0x1F1E6 <= a <= 0x1F1FF and 0x1F1E6 <= b <= 0x1F1FF:
            return chr(a - 0x1F1E6 + ord("A")) + chr(b - 0x1F1E6 + ord("A"))
    return None


# ----------------------------------------------------------------- 区域词典

COUNTRY_ZH = {
    "CN": "中国", "HK": "中国香港", "TW": "中国台湾", "MO": "中国澳门",
    "JP": "日本", "KR": "韩国", "SG": "新加坡", "MY": "马来西亚", "TH": "泰国",
    "VN": "越南", "PH": "菲律宾", "ID": "印度尼西亚", "IN": "印度", "PK": "巴基斯坦",
    "BD": "孟加拉", "LK": "斯里兰卡", "NP": "尼泊尔", "KH": "柬埔寨", "MM": "缅甸",
    "MN": "蒙古", "KZ": "哈萨克斯坦", "UZ": "乌兹别克斯坦",
    "US": "美国", "CA": "加拿大", "MX": "墨西哥", "BR": "巴西", "AR": "阿根廷",
    "CL": "智利", "PE": "秘鲁", "CO": "哥伦比亚", "VE": "委内瑞拉",
    "GB": "英国", "IE": "爱尔兰", "FR": "法国", "DE": "德国", "NL": "荷兰",
    "BE": "比利时", "LU": "卢森堡", "CH": "瑞士", "AT": "奥地利", "IT": "意大利",
    "ES": "西班牙", "PT": "葡萄牙", "GR": "希腊", "SE": "瑞典", "NO": "挪威",
    "DK": "丹麦", "FI": "芬兰", "IS": "冰岛", "PL": "波兰", "CZ": "捷克",
    "SK": "斯洛伐克", "HU": "匈牙利", "RO": "罗马尼亚", "BG": "保加利亚",
    "RS": "塞尔维亚", "HR": "克罗地亚", "SI": "斯洛文尼亚", "UA": "乌克兰",
    "RU": "俄罗斯", "BY": "白俄罗斯", "LT": "立陶宛", "LV": "拉脱维亚",
    "EE": "爱沙尼亚", "MD": "摩尔多瓦", "CY": "塞浦路斯", "MT": "马耳他",
    "TR": "土耳其", "IL": "以色列", "AE": "阿联酋", "SA": "沙特阿拉伯",
    "QA": "卡塔尔", "KW": "科威特", "BH": "巴林", "OM": "阿曼", "JO": "约旦",
    "LB": "黎巴嫩", "IR": "伊朗", "IQ": "伊拉克", "EG": "埃及", "ZA": "南非",
    "NG": "尼日利亚", "KE": "肯尼亚", "MA": "摩洛哥", "TN": "突尼斯",
    "AU": "澳大利亚", "NZ": "新西兰", "FJ": "斐济", "GU": "关岛",
}

# 名称关键词 → ISO。长的放前面，避免「美国」被「美」之类的短词抢先命中。
NAME_KEYS: list[tuple[str, str]] = [
    # 中文（含常见别称）
    ("中国香港", "HK"), ("香港", "HK"), ("深港", "HK"), ("沪港", "HK"), ("京港", "HK"),
    ("中国台湾", "TW"), ("台湾", "TW"), ("台北", "TW"), ("新北", "TW"), ("彰化", "TW"),
    ("中国澳门", "MO"), ("澳门", "MO"),
    ("日本", "JP"), ("东京", "JP"), ("大阪", "JP"), ("埼玉", "JP"), ("名古屋", "JP"),
    ("韩国", "KR"), ("首尔", "KR"), ("春川", "KR"),
    ("新加坡", "SG"), ("狮城", "SG"), ("樟宜", "SG"),
    ("马来西亚", "MY"), ("吉隆坡", "MY"), ("泰国", "TH"), ("曼谷", "TH"),
    ("越南", "VN"), ("胡志明", "VN"), ("菲律宾", "PH"), ("马尼拉", "PH"),
    ("印度尼西亚", "ID"), ("印尼", "ID"), ("雅加达", "ID"), ("印度", "IN"),
    ("巴基斯坦", "PK"), ("孟加拉", "BD"), ("斯里兰卡", "LK"), ("尼泊尔", "NP"),
    ("柬埔寨", "KH"), ("缅甸", "MM"), ("蒙古", "MN"), ("哈萨克", "KZ"),
    ("美国", "US"), ("美西", "US"), ("美东", "US"), ("洛杉矶", "US"), ("硅谷", "US"),
    ("圣何塞", "US"), ("西雅图", "US"), ("纽约", "US"), ("达拉斯", "US"), ("凤凰城", "US"),
    ("阿什本", "US"), ("芝加哥", "US"), ("迈阿密", "US"), ("拉斯维加斯", "US"),
    ("加拿大", "CA"), ("多伦多", "CA"), ("蒙特利尔", "CA"), ("温哥华", "CA"),
    ("墨西哥", "MX"), ("巴西", "BR"), ("圣保罗", "BR"), ("阿根廷", "AR"),
    ("智利", "CL"), ("秘鲁", "PE"), ("哥伦比亚", "CO"),
    ("英国", "GB"), ("伦敦", "GB"), ("曼彻斯特", "GB"), ("爱尔兰", "IE"),
    ("法国", "FR"), ("巴黎", "FR"), ("德国", "DE"), ("法兰克福", "DE"), ("柏林", "DE"),
    ("荷兰", "NL"), ("阿姆斯特丹", "NL"), ("比利时", "BE"), ("卢森堡", "LU"),
    ("瑞士", "CH"), ("苏黎世", "CH"), ("奥地利", "AT"), ("维也纳", "AT"),
    ("意大利", "IT"), ("米兰", "IT"), ("西班牙", "ES"), ("马德里", "ES"),
    ("葡萄牙", "PT"), ("希腊", "GR"), ("瑞典", "SE"), ("斯德哥尔摩", "SE"),
    ("挪威", "NO"), ("丹麦", "DK"), ("芬兰", "FI"), ("冰岛", "IS"),
    ("波兰", "PL"), ("华沙", "PL"), ("捷克", "CZ"), ("匈牙利", "HU"),
    ("罗马尼亚", "RO"), ("保加利亚", "BG"), ("塞尔维亚", "RS"), ("克罗地亚", "HR"),
    ("乌克兰", "UA"), ("俄罗斯", "RU"), ("莫斯科", "RU"), ("白俄罗斯", "BY"),
    ("立陶宛", "LT"), ("拉脱维亚", "LV"), ("爱沙尼亚", "EE"), ("摩尔多瓦", "MD"),
    ("塞浦路斯", "CY"), ("马耳他", "MT"), ("土耳其", "TR"), ("伊斯坦布尔", "TR"),
    ("以色列", "IL"), ("阿联酋", "AE"), ("迪拜", "AE"), ("沙特", "SA"),
    ("卡塔尔", "QA"), ("科威特", "KW"), ("巴林", "BH"), ("阿曼", "OM"),
    ("约旦", "JO"), ("黎巴嫩", "LB"), ("伊朗", "IR"), ("伊拉克", "IQ"),
    ("埃及", "EG"), ("南非", "ZA"), ("尼日利亚", "NG"), ("肯尼亚", "KE"),
    ("摩洛哥", "MA"), ("突尼斯", "TN"),
    ("澳大利亚", "AU"), ("悉尼", "AU"), ("墨尔本", "AU"), ("新西兰", "NZ"),
    ("中国", "CN"), ("回国", "CN"), ("上海", "CN"), ("北京", "CN"),
    # 英文 / 拼音
    ("hong kong", "HK"), ("hongkong", "HK"), ("taiwan", "TW"), ("taipei", "TW"),
    ("japan", "JP"), ("tokyo", "JP"), ("osaka", "JP"), ("korea", "KR"), ("seoul", "KR"),
    ("singapore", "SG"), ("malaysia", "MY"), ("thailand", "TH"), ("vietnam", "VN"),
    ("philippines", "PH"), ("indonesia", "ID"), ("india", "IN"),
    ("united states", "US"), ("america", "US"), ("los angeles", "US"), ("seattle", "US"),
    ("silicon valley", "US"), ("san jose", "US"), ("new york", "US"), ("dallas", "US"),
    ("canada", "CA"), ("toronto", "CA"), ("brazil", "BR"), ("argentina", "AR"),
    ("united kingdom", "GB"), ("london", "GB"), ("france", "FR"), ("paris", "FR"),
    ("germany", "DE"), ("frankfurt", "DE"), ("netherlands", "NL"), ("amsterdam", "NL"),
    ("switzerland", "CH"), ("italy", "IT"), ("spain", "ES"), ("sweden", "SE"),
    ("norway", "NO"), ("denmark", "DK"), ("finland", "FI"), ("poland", "PL"),
    ("russia", "RU"), ("turkey", "TR"), ("israel", "IL"), ("dubai", "AE"),
    ("australia", "AU"), ("sydney", "AU"), ("new zealand", "NZ"),
]

# 两字母代码：只认大写、前后不是字母数字，避免 "US" 命中 "business"、"GB" 命中 "100GB"
_CODE_RE = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(COUNTRY_ZH) + r")(?![A-Za-z0-9])")


def parse_region(name: str) -> tuple[str | None, str]:
    """节点名 → (ISO, 取证方式)。取不到返回 (None, '未识别')。"""
    flag = _flag_iso(name)
    if flag:
        return flag, "国旗"
    low = name.lower()
    for word, iso in NAME_KEYS:
        if word.isascii():
            if word in low:
                return iso, "关键词"
        elif word in name:
            return iso, "关键词"
    code = _CODE_RE.search(name)
    if code:
        return code[1], "代码"
    return None, "未识别"


def region_label(iso: str | None, fallback: str = "") -> str:
    if not iso:
        return fallback or "未知"
    return COUNTRY_ZH.get(iso, iso)


class MMDB:
    """MaxMind DB 只读解析器（GeoLite2-Country / GeoLite2-ASN 通用）。"""

    MARKER = b"\xab\xcd\xefMaxMind.com"

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.buf = self.path.read_bytes()
        pos = self.buf.rfind(self.MARKER)
        if pos < 0:
            raise ValueError("不是 MaxMind DB 文件")
        # Metadata pointers are relative to the start of the metadata section.
        self.ptr_base = pos + len(self.MARKER)
        try:
            self.meta, _ = self._decode(self.ptr_base)
            self.node_count = int(self.meta["node_count"])
            self.record_size = int(self.meta["record_size"])
            self.ip_version = int(self.meta["ip_version"])
            if (self.meta["binary_format_major_version"] != 2 or self.record_size not in (24, 28, 32)
                    or self.ip_version not in (4, 6) or self.node_count < 1):
                raise ValueError("不支持的 MMDB 格式")
        except (IndexError, KeyError, TypeError, struct.error) as exc:
            raise ValueError("MMDB 元数据无效") from exc
        self.db_type = str(self.meta.get("database_type", ""))
        self.node_size = self.record_size * 2 // 8
        self.tree_size = self.node_count * self.node_size
        self.ptr_base = self.tree_size + 16
        if self.ptr_base > pos:
            raise ValueError("MMDB 搜索树不完整")
        self._v4_root = 0
        if self.ip_version == 6:
            for _ in range(96):
                if self._v4_root >= self.node_count:
                    break
                self._v4_root = self._node(self._v4_root, 0)

    # -- 搜索树 --------------------------------------------------------
    def _node(self, node: int, bit: int) -> int:
        off = node * self.node_size
        b = self.buf
        rs = self.record_size
        if rs == 24:
            left = int.from_bytes(b[off:off + 3], "big")
            right = int.from_bytes(b[off + 3:off + 6], "big")
        elif rs == 28:
            x = b[off:off + 7]
            left = ((x[3] & 0xF0) << 20) | (x[0] << 16) | (x[1] << 8) | x[2]
            right = ((x[3] & 0x0F) << 24) | (x[4] << 16) | (x[5] << 8) | x[6]
        else:                              # 32
            h = rs // 8
            left = int.from_bytes(b[off:off + h], "big")
            right = int.from_bytes(b[off + h:off + 2 * h], "big")
        return right if bit else left

    def lookup(self, ip: str | None):
        if not ip:
            return None
        try:
            addr = ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            return None
        if addr.version == 4:
            if self.ip_version == 6:
                if self._v4_root is None:
                    return None
                node, nbits = self._v4_root, 32
            else:
                node, nbits = 0, 32
        else:
            if self.ip_version == 4:
                return None
            node, nbits = 0, 128
        value = int(addr)
        for i in range(nbits - 1, -1, -1):
            if node >= self.node_count:
                break
            node = self._node(node, (value >> i) & 1)
        if node <= self.node_count:
            return None
        try:
            data, _ = self._decode(self.tree_size + node - self.node_count)
            return data
        except (IndexError, ValueError, TypeError, struct.error):
            return None

    # -- 数据段 --------------------------------------------------------
    def _decode(self, pos, depth=0, budget=None):
        if budget is None:
            budget = [65536, 4 * 1024 * 1024]
        budget[0] -= 1
        if depth > 96 or budget[0] < 0 or not 0 <= pos < len(self.buf):
            raise ValueError("MMDB 记录无效或超出范围")
        b = self.buf
        ctrl = b[pos]
        pos += 1
        dtype = ctrl >> 5
        if dtype == 1:
            width = ((ctrl >> 3) & 3) + 1
            end = pos + width
            if end > len(b):
                raise ValueError("MMDB 指针不完整")
            high = (ctrl & 7) if width < 4 else 0
            offset = (high << (8 * width)) | int.from_bytes(b[pos:end], "big")
            offset += (0, 2048, 526336, 0)[width - 1]
            value, _ = self._decode(self.ptr_base + offset, depth + 1, budget)
            return value, end
        size = ctrl & 0x1F
        if dtype == 0:                     # 扩展类型
            dtype = b[pos] + 7
            pos += 1
        if size >= 29:
            if size == 29:
                size = 29 + b[pos]; pos += 1
            elif size == 30:
                size = 285 + int.from_bytes(b[pos:pos + 2], "big"); pos += 2
            else:
                size = 65821 + int.from_bytes(b[pos:pos + 3], "big"); pos += 3
        if dtype not in (7, 11, 14):
            budget[1] -= size
            if pos + size > len(b) or budget[1] < 0:
                raise ValueError("MMDB 字段不完整或超出范围")
        if dtype == 2:
            return b[pos:pos + size].decode("utf-8", "replace"), pos + size
        if dtype == 3:
            return struct.unpack(">d", b[pos:pos + 8])[0], pos + 8
        if dtype == 4:
            return b[pos:pos + size], pos + size
        if dtype in (5, 6, 9, 10):
            return int.from_bytes(b[pos:pos + size], "big"), pos + size
        if dtype == 7:
            out = {}
            for _ in range(size):
                key, pos = self._decode(pos, depth + 1, budget)
                if not isinstance(key, str):
                    raise ValueError("MMDB 的映射键无效")
                val, pos = self._decode(pos, depth + 1, budget)
                out[key] = val
            return out, pos
        if dtype == 8:
            return int.from_bytes(b[pos:pos + size], "big", signed=True), pos + size
        if dtype == 11:
            items = []
            for _ in range(size):
                val, pos = self._decode(pos, depth + 1, budget)
                items.append(val)
            return items, pos
        if dtype == 14:
            return size != 0, pos
        if dtype == 15:
            return struct.unpack(">f", b[pos:pos + 4])[0], pos + 4
        return None, pos + size


# ----------------------------------------------------------------- 库文件定位

def _candidate_paths() -> list[Path]:
    from _env import candidate_dirs
    home = Path.home()
    return list(dict.fromkeys([*candidate_dirs(), home / ".config/mihomo", home / ".config/clash",
                               home / "Library/Application Support/clash-nyanpasu",
                               home / "Library/Application Support/clashx", Path("/etc/mihomo")]))


class GeoDB:
    """国家库 + ASN 库的组合查询，带懒加载与失败降级。"""

    def __init__(self, country: Path | None = None, asn: Path | None = None):
        self.country = self._open(country, "Country.mmdb")
        self.asn = self._open(asn, "ASN.mmdb")

    @staticmethod
    def _open(explicit: Path | None, filename: str) -> MMDB | None:
        if explicit:
            try:
                return MMDB(explicit.expanduser())
            except (OSError, ValueError):
                return None
        for folder in _candidate_paths():
            path = folder / filename
            if path.is_file():
                try:
                    return MMDB(path)
                except (OSError, ValueError):
                    continue
        return None

    @property
    def ready(self) -> bool:
        return bool(self.country or self.asn)

    def sources(self) -> str:
        parts = []
        if self.country:
            parts.append(f"国家库 {self.country.path.parent.name}")
        if self.asn:
            parts.append(f"ASN 库 {self.asn.path.parent.name}")
        return " / ".join(parts) or "未找到离线地理库"

    def country_of(self, ip: str | None) -> tuple[str | None, str]:
        """返回 (ISO, 中文名)。服务商伪国家码单独标注。"""
        rec = self.country.lookup(ip) if self.country else None
        if not rec:
            return None, "库中无记录"
        if isinstance(rec, str):
            node = {"iso_code": rec}
        elif isinstance(rec, dict):
            node = rec.get("country") or {}
        else:
            node = {}
        iso = node.get("iso_code") if isinstance(node, dict) else None
        if not iso:
            return None, "无国家字段"
        if not isinstance(iso, str) or not re.fullmatch("[A-Z]{2}", iso):
            return None, f"服务商网段({iso})"
        names = node.get("names") or {}
        zh = names.get("zh-CN") or COUNTRY_ZH.get(iso) or names.get("en") or iso
        return iso, zh

    def asn_of(self, ip: str | None) -> tuple[int | None, str]:
        rec = self.asn.lookup(ip) if self.asn else None
        if not isinstance(rec, dict):
            return None, ""
        return rec.get("autonomous_system_number"), str(rec.get("autonomous_system_organization") or "")


def resolve_ip(host: str) -> str | None:
    """域名 → IPv4。节点 server 常是域名，解析不到就认了。"""
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    try:
        return socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)[0][4][0]
    except (OSError, UnicodeError):
        return None


# ----------------------------------------------------------------- 共用小工具

BUILTIN = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "PASS-RULE", "COMPATIBLE", "GLOBAL"}


def is_node(name: str, entry: dict) -> bool:
    """判断 /proxies 里的一条是不是真出口节点。

    不能只靠 type 白名单：mihomo 的 PASS-RULE 类型不在旧名单里，
    直接按 type 过滤会把内置策略漏成"节点"。有 all 字段的一定是组。
    """
    if entry.get("all") or name in BUILTIN:
        return False
    if entry.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance", "Relay",
                             "Direct", "Reject", "RejectDrop", "Pass", "PassRule",
                             "Compatible"):
        return False
    return not any(bad in name for bad in AD_WORDS)


# 机场用来占位的广告 / 流量条伪节点
AD_WORDS = ("下载专用", "剩余流量", "剩余", "过期", "官网", "套餐",
            "流量重置", "到期", "订阅", "网址", "客服", "群组", "电报")
