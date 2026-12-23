#!/usr/bin/env python3
"""
Умный синхронизатор и менеджер конфигурации Xray (VLESS / Reality / TLS / Fragment).

Особенности:
  - Отфильтровывает фейковые информационные узлы из подписки (например banner-заглушки
    crystalvps.top с «обновите/смените клиент», loopback/0.0.0.0, пустым pbk).
  - Никогда не перезаписывает рабочий конфиг по одному лишь таймауту TCP-пинга: каждый
    кандидат проверяется реальным тестовым экземпляром xray + HTTPS-запросом 204.
  - Защищает ручной / сторонний VPS: если UUID активного конфига отсутствует в подписке
    и нет закреплённого узла из подписки, сторонний конфиг не трогается.
  - Отслеживает изменение параметров VPS (адрес, порт, pbk, sid, sni, flow) по стабильному
    каноническому ключу сервера и аккуратно обновляет /etc/xray/config.json.
  - Сохраняет log, inbounds (10808 SOCKS5 / 10809 HTTP), routing и dns из существующего конфига.
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import copy
import grp
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, unquote, urljoin, urlparse
import urllib.error
import urllib.request

SUB_URL_FILE = Path("/etc/xray/subscription.url")
ENV_FILE = Path("/etc/xray/subscription.env")
CONFIG_PATH = Path("/etc/xray/config.json")
BACKUP_PATH = Path("/etc/xray/config.json.bak")
NODES_CACHE_PATH = Path("/etc/xray/nodes-cache.json")
STATUS_PATH = Path("/etc/xray/vpn-status.json")
XRAY_BIN = "/usr/bin/xray"

USER_AGENTS = [
    "v2rayN/7.12.7",
    "v2rayNG/1.9.39",
    "HiddifyNext/2.5.7",
    "v2rayN/6.42",
    "hiddify/2.0.5",
]

BOGUS_REMARK_RE = re.compile(
    r"(обновите|смените\s+клиент|осталось\s*:?\s*0|истек|истёк|трафик\s*:|тариф|expired|update\s+client|‼)",
    re.IGNORECASE,
)



def keep_fragment_setting(env: dict) -> bool:
    """
    KEEP_FRAGMENT из subscription.env. Если параметра нет (старая установка, чужой конфиг),
    НЕ навязываем фрагментацию: берём фактическое состояние текущего /etc/xray/config.json,
    а при его отсутствии — выключено (фрагмент ломает часть серверов; включается тумблером в Hub).
    """
    v = env.get("KEEP_FRAGMENT")
    if v is not None and str(v).strip() != "":
        return str(v).strip() != "0"
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        for ob in cfg.get("outbounds", []):
            fm = (ob.get("streamSettings") or {}).get("finalmask") or {}
            if fm.get("tcp"):
                return True
    except Exception:
        pass
    return False


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    if not ENV_FILE.exists():
        return env
    try:
        raw_text = ENV_FILE.read_text(encoding="utf-8")
    except OSError:
        return env
    for raw in raw_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def save_env(updates: dict[str, str]) -> None:
    env = load_env()
    for k, v in updates.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = str(v)
    lines = ["# Параметры автосинхронизации Xray (управляется из Theme Hub -> VPN / VPS)"]
    for k in sorted(env.keys()):
        val = env[k].replace('"', '\\"')
        lines.append(f'{k}="{val}"')
    atomic_write(ENV_FILE, "\n".join(lines) + "\n", mode=0o600)


def atomic_write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def canonical_node_key(name: str) -> str:
    """Убирает меняющиеся суффиксы вроде 'осталось 65д', трафика и предупреждений '‼️...'."""
    if not name:
        return ""
    parts = [p.strip() for p in name.split("|")]
    kept: list[str] = []
    for p in parts:
        pl = p.lower()
        if not p:
            continue
        if "‼" in p:
            continue
        if re.search(r"^(?:осталось|expires?|ttl|left)\b", pl):
            continue
        if re.fullmatch(r"\d+(?:[.,]\d+)?\s*(?:gb|гб|mb|мб|tb|тб|д|дн|days?|h|ч)(?:/.*)?", pl):
            continue
        if re.search(r"(?:обновите|смените\s+клиент|crystalvps\.top)", pl):
            continue
        kept.append(p)
    return " | ".join(kept) if kept else name.strip()


def _is_loopback_or_unspec(host: str) -> bool:
    hl = (host or "").strip().lower()
    if not hl or hl in ("localhost", "localhost.localdomain"):
        return True
    try:
        ip = ipaddress.ip_address(hl.strip("[]"))
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return False


def is_bogus_node(node: dict, sub_url: str = "") -> bool:
    """Отсекает фейковые баннер-узлы, заглушки и битые записи подписки."""
    addr = (node.get("address") or "").strip().lower()
    port = int(node.get("port") or 0)
    if _is_loopback_or_unspec(addr) or port <= 1 or port > 65535:
        return True
    sec = (node.get("security") or "none").lower()
    if sec == "reality" and not (node.get("pbk") or "").strip():
        return True
    sub_host = (urlparse(sub_url).hostname or "").strip().lower() if sub_url else ""
    name = node.get("name") or ""
    if sub_host and addr == sub_host and (sec == "none" or BOGUS_REMARK_RE.search(name)):
        return True
    # Не отбрасываем валидные Reality-узлы с непустым pbk только из-за баннера в имени
    # (провайдеры вроде CrystalVPS иногда дописывают «‼️ обновите клиент» в remark рабочих серверов;
    # реальная работоспособность всё равно проверяется через probe_node_via_xray).
    if sec == "none" and "‼" in name and ("обновите" in name.lower() or "смените клиент" in name.lower()):
        return True
    return False


def parse_vless(uri: str) -> dict | None:
    try:
        u = urlparse(uri.strip())
        if u.scheme.lower() != "vless" or not u.username or not u.hostname:
            return None
        q = {k.lower(): v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items() if v}
        security = (q.get("security", "none") or "none").lower()
        net_type = (q.get("type", "tcp") or "tcp").lower()
        if net_type == "httpupgrade":
            pass
        elif net_type not in ("tcp", "raw", "ws", "grpc", "xhttp", "splithttp"):
            return None
        if security not in ("reality", "tls", "none"):
            return None
        name = unquote(u.fragment or "") or f"{u.hostname}:{u.port or 443}"
        fm_obj = None
        raw_fm = unquote(q.get("fm", "") or "")
        if raw_fm:
            try:
                parsed_fm = json.loads(raw_fm)
                if isinstance(parsed_fm, dict):
                    fm_obj = parsed_fm
            except Exception:
                fm_obj = None
        return {
            "name": name,
            "canonical_key": canonical_node_key(name),
            "address": u.hostname,
            "port": int(u.port or 443),
            "id": u.username,
            "encryption": q.get("encryption", "none") or "none",
            "flow": q.get("flow", ""),
            "network": "tcp" if net_type == "raw" else net_type,
            "security": security,
            "sni": q.get("sni", "") or q.get("host", "") or u.hostname,
            "pbk": q.get("pbk", ""),
            "sid": q.get("sid", ""),
            "fp": q.get("fp", "firefox") or "firefox",
            "spx": unquote(q.get("spx", "/") or "/"),
            "host": q.get("host", ""),
            "path": unquote(q.get("path", "") or ""),
            "serviceName": unquote(q.get("servicename", "") or ""),
            "mode": q.get("mode", ""),
            "fm": fm_obj,
        }
    except Exception:
        return None


def decode_sub_lines(raw: str) -> list[str]:
    text = raw.strip()
    if "vless://" not in text:
        padded = text + "=" * (-len(text) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                decoded = decoder(padded).decode("utf-8", errors="replace")
                if "vless://" in decoded:
                    text = decoded
                    break
            except Exception:
                pass
    return [line.strip() for line in text.splitlines() if line.strip().startswith("vless://")]


MAX_SUB_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap for subscription response


def validate_subscription_url(url: str) -> str:
    """Разрешает подписки только по HTTPS (защита от подмены узлов в пути)."""
    u = (url or "").strip()
    parsed = urlparse(u)
    scheme = (parsed.scheme or "").lower()
    if scheme == "http":
        raise ValueError("Небезопасная подписка http:// запрещена по умолчанию: замените ссылку на https://")
    if scheme != "https" or not parsed.hostname:
        raise ValueError("URL подписки должен начинаться с https://")
    return u


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Запрещает редирект HTTPS-подписки на небезопасный HTTP или иную схему."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        parsed = urlparse(target)
        if (parsed.scheme or "").lower() != "https" or not parsed.hostname:
            raise urllib.error.HTTPError(
                target,
                code,
                "Запрещён редирект подписки на небезопасный протокол (требуется https://)",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, target)


def fetch_subscription(url: str, http_port: int = 10809, prefer_proxy: bool = False) -> str:
    url = validate_subscription_url(url)
    last_err = None
    fallback_data = ""
    direct = ("direct", urllib.request.ProxyHandler({}))
    proxy = (
        "local-proxy",
        urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{http_port}", "https": f"http://127.0.0.1:{http_port}"}),
    )
    proxy_variants = [proxy, direct] if prefer_proxy else [direct, proxy]
    for mode, handler in proxy_variants:
        opener = urllib.request.build_opener(handler, _HttpsOnlyRedirectHandler())
        for ua in USER_AGENTS:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
                with opener.open(req, timeout=15) as resp:
                    raw_bytes = resp.read(MAX_SUB_BYTES + 1)
                if len(raw_bytes) > MAX_SUB_BYTES:
                    raise RuntimeError(f"Ответ подписки превышает лимит {MAX_SUB_BYTES} байт")
                data = raw_bytes.decode("utf-8", errors="replace").strip()
                if not data:
                    continue
                uris = decode_sub_lines(data)
                if uris:
                    print(f"[xray-sub] fetched via {mode}/{ua} ({len(data)} bytes, {len(uris)} vless)")
                    return data
                fallback_data = data
                last_err = f"{mode}/{ua}: нет vless:// ({len(data)} bytes)"
            except urllib.error.HTTPError as e:
                if "небезопасный протокол" in str(e.reason):
                    raise RuntimeError(str(e.reason)) from e
                last_err = f"{mode}/{ua}: {e}"
            except Exception as e:
                last_err = f"{mode}/{ua}: {e}"
    if fallback_data:
        print(f"[xray-sub] ответ получен без vless:// ({last_err})")
        return fallback_data
    raise RuntimeError(f"Не удалось скачать подписку: {last_err}")


def build_xray_config(node: dict, base_cfg: dict | None = None, keep_fragment: bool = True) -> dict:
    user_obj: dict = {
        "id": node["id"],
        "encryption": node.get("encryption", "none") or "none",
    }
    if node.get("flow"):
        user_obj["flow"] = node["flow"]

    net = node.get("network", "tcp") or "tcp"
    sec = node.get("security", "none") or "none"
    stream_settings: dict = {
        "network": net,
        "security": sec,
    }
    if sec == "reality":
        stream_settings["realitySettings"] = {
            "show": False,
            "fingerprint": node.get("fp", "firefox") or "firefox",
            "serverName": node.get("sni", "") or node["address"],
            "publicKey": node.get("pbk", ""),
            "shortId": node.get("sid", ""),
            "spiderX": node.get("spx", "/") or "/",
        }
    elif sec == "tls":
        tls_obj = {
            "serverName": node.get("sni", "") or node["address"],
            "fingerprint": node.get("fp", "firefox") or "firefox",
        }
        stream_settings["tlsSettings"] = tls_obj

    if net == "ws":
        ws_obj: dict = {"path": node.get("path") or "/"}
        if node.get("host"):
            ws_obj["headers"] = {"Host": node["host"]}
        stream_settings["wsSettings"] = ws_obj
    elif net == "grpc":
        grpc_obj: dict = {"serviceName": node.get("serviceName") or ""}
        if node.get("mode"):
            grpc_obj["multiMode"] = node["mode"] == "multi"
        stream_settings["grpcSettings"] = grpc_obj
    elif net in ("xhttp", "splithttp"):
        xh_obj: dict = {"path": node.get("path") or "/"}
        if node.get("host"):
            xh_obj["host"] = node["host"]
        if node.get("mode"):
            xh_obj["mode"] = node["mode"]
        stream_settings["xhttpSettings"] = xh_obj

    if keep_fragment and net == "tcp":
        if isinstance(node.get("fm"), dict):
            stream_settings["finalmask"] = copy.deepcopy(node["fm"])
        else:
            stream_settings["finalmask"] = {
                "tcp": [
                    {
                        "type": "fragment",
                        "settings": {
                            "delay": "0",
                            "length": "10-20",
                            "packets": "tlshello",
                        },
                    }
                ]
            }

    default_inbounds = [
        {
            "listen": "127.0.0.1",
            "port": 10808,
            "protocol": "socks",
            "settings": {"udp": True},
        },
        {
            "listen": "127.0.0.1",
            "port": 10809,
            "protocol": "http",
        },
    ]

    cfg: dict = {}
    if isinstance(base_cfg, dict):
        cfg["log"] = copy.deepcopy(base_cfg.get("log") or {"loglevel": "warning"})
        cfg["inbounds"] = copy.deepcopy(base_cfg.get("inbounds") or default_inbounds)
        if "routing" in base_cfg:
            cfg["routing"] = copy.deepcopy(base_cfg["routing"])
        if "dns" in base_cfg:
            cfg["dns"] = copy.deepcopy(base_cfg["dns"])
    else:
        cfg["log"] = {"loglevel": "warning"}
        cfg["inbounds"] = default_inbounds

    vless_tag = None
    extra_outbounds: list[dict] = []
    if isinstance(base_cfg, dict):
        for ob in base_cfg.get("outbounds") or []:
            if not isinstance(ob, dict):
                continue
            if (ob.get("protocol") or "").lower() == "vless" and vless_tag is None:
                if ob.get("tag"):
                    vless_tag = ob["tag"]
            elif (ob.get("protocol") or "").lower() != "vless":
                extra_outbounds.append(copy.deepcopy(ob))

    vless_outbound: dict = {
        "protocol": "vless",
        "settings": {
            "vnext": [
                {
                    "address": node["address"],
                    "port": int(node["port"]),
                    "users": [user_obj],
                }
            ]
        },
        "streamSettings": stream_settings,
    }
    if vless_tag:
        vless_outbound["tag"] = vless_tag

    cfg["outbounds"] = [vless_outbound] + extra_outbounds
    return cfg


def get_ports_from_cfg(cfg: dict | None) -> tuple[int, int]:
    socks_p, http_p = 10808, 10809
    if not isinstance(cfg, dict):
        return socks_p, http_p
    for ib in cfg.get("inbounds") or []:
        proto = (ib.get("protocol") or "").lower()
        port = ib.get("port")
        if isinstance(port, int) and port > 0:
            if proto == "socks":
                socks_p = port
            elif proto == "http":
                http_p = port
    return socks_p, http_p


def extract_current_outbound(cfg: dict | None) -> dict | None:
    if not isinstance(cfg, dict):
        return None
    for ob in cfg.get("outbounds") or []:
        if (ob.get("protocol") or "").lower() != "vless":
            continue
        vnext = (ob.get("settings") or {}).get("vnext") or []
        if not vnext:
            continue
        srv = vnext[0]
        users = srv.get("users") or [{}]
        u0 = users[0] if users else {}
        ss = ob.get("streamSettings") or {}
        sec = (ss.get("security") or "none").lower()
        rs = ss.get("realitySettings") or {}
        ts = ss.get("tlsSettings") or {}
        sni = rs.get("serverName") or ts.get("serverName") or ""
        fm = ss.get("finalmask") or {}
        has_frag = bool(fm.get("tcp"))
        return {
            "address": srv.get("address", ""),
            "port": int(srv.get("port") or 443),
            "id": u0.get("id", ""),
            "flow": u0.get("flow", ""),
            "network": ss.get("network", "tcp"),
            "security": sec,
            "sni": sni,
            "pbk": rs.get("publicKey", ""),
            "sid": rs.get("shortId", ""),
            "fragment": has_frag,
        }
    return None


def probe_live_proxy(http_port: int = 10809, timeout: float = 5.0) -> tuple[bool, float]:
    handler = urllib.request.ProxyHandler(
        {"http": f"http://127.0.0.1:{http_port}", "https": f"http://127.0.0.1:{http_port}"}
    )
    opener = urllib.request.build_opener(handler)
    for url in (
        "https://cp.cloudflare.com/generate_204",
        "https://www.gstatic.com/generate_204",
        "https://connectivitycheck.gstatic.com/generate_204",
        "https://www.google.com/generate_204",
    ):
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
            with opener.open(req, timeout=timeout) as resp:
                code = resp.getcode()
                if code in (200, 204):
                    return True, (time.monotonic() - t0) * 1000.0
        except Exception:
            continue
    return False, float("inf")


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def probe_node_via_xray(node: dict, keep_fragment: bool = True, timeout: float = 6.5) -> tuple[bool, float]:
    """Поднимает временный xray на случайном порту и проверяет реальный HTTPS 204 через узел."""
    if not Path(XRAY_BIN).is_file():
        return False, float("inf")
    sp = _free_local_port()
    hp = _free_local_port()
    cfg = build_xray_config(node, base_cfg=None, keep_fragment=keep_fragment)
    cfg["inbounds"][0]["port"] = sp
    cfg["inbounds"][1]["port"] = hp
    cfg["log"] = {"loglevel": "none"}

    fd, tmp_path = tempfile.mkstemp(prefix="xray-probe-", suffix=".json")
    proc = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        os.chmod(tmp_path, 0o600)
        proc = subprocess.Popen(
            [XRAY_BIN, "run", "-config", tmp_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Ждём готовности HTTP inbound (до 1.5с)
        deadline = time.monotonic() + 1.5
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return False, float("inf")
            try:
                with socket.create_connection(("127.0.0.1", hp), timeout=0.15):
                    ready = True
                    break
            except OSError:
                time.sleep(0.05)
        if not ready:
            return False, float("inf")
        return probe_live_proxy(hp, timeout=max(2.0, timeout - 1.5))
    except Exception:
        return False, float("inf")
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def tcp_ping(node: dict, timeout: float = 2.5) -> float:
    t0 = time.monotonic()
    try:
        with socket.create_connection((node["address"], int(node["port"])), timeout=timeout):
            return (time.monotonic() - t0) * 1000.0
    except OSError:
        return float("inf")


def _chmod_xray_secret(path: Path, xray_readable: bool = True) -> None:
    """Выставляет безопасные права на секреты Xray: 0640 root:xray для конфига/бэкапа или 0600."""
    if not path.exists():
        return
    if xray_readable and os.geteuid() == 0:
        try:
            xray_gid = grp.getgrnam("xray").gr_gid
            os.chown(path, 0, xray_gid)
            os.chmod(path, 0o640)
            return
        except (KeyError, OSError):
            pass
    os.chmod(path, 0o600)


def _sanitize_outbound_meta(cur_out: dict | None) -> dict | None:
    if not cur_out:
        return None
    out = dict(cur_out)
    uid = out.pop("id", None)
    if uid:
        out["uuid_short"] = f"{uid[:8]}…{uid[-4:]}" if len(uid) > 12 else uid
    out.pop("pbk", None)
    out.pop("sid", None)
    out.pop("password", None)
    out.pop("privateKey", None)
    return out


def validate_and_apply_config(new_cfg: dict, restart: bool = True) -> None:
    new_json = json.dumps(new_cfg, indent=2, ensure_ascii=False) + "\n"
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".xray-test-", suffix=".json", dir=str(CONFIG_PATH.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new_json)
        os.chmod(tmp_path, 0o600)
        res = subprocess.run([XRAY_BIN, "run", "-test", "-config", tmp_path], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"xray -test отклонил конфиг:\n{res.stdout}\n{res.stderr}".strip())
        if CONFIG_PATH.exists():
            shutil.copy2(CONFIG_PATH, BACKUP_PATH)
            _chmod_xray_secret(BACKUP_PATH, xray_readable=True)
        _chmod_xray_secret(Path(tmp_path), xray_readable=True)
        os.replace(tmp_path, CONFIG_PATH)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    if restart:
        subprocess.run(["systemctl", "enable", "xray.service"], capture_output=True)
        res = subprocess.run(["systemctl", "restart", "xray.service"], capture_output=True, text=True)
        if res.returncode != 0:
            sp_port, hp_port = get_ports_from_cfg(new_cfg)
            busy = []
            for p_check in (sp_port, hp_port):
                try:
                    with socket.create_connection(("127.0.0.1", int(p_check)), timeout=0.25):
                        busy.append(str(p_check))
                except OSError:
                    pass
            if busy:
                raise RuntimeError(
                    f"Не удалось запустить xray.service: порт(ы) {', '.join(busy)} уже заняты другим VPN-клиентом "
                    f"(v2rayN/Nekoray/Hiddify/xray). Закройте его и повторите."
                )
            raise RuntimeError(f"Не удалось запустить xray.service: {(res.stderr or res.stdout).strip()}")


def write_status_file(
    last_result: str,
    env: dict[str, str],
    healthy: bool | None = None,
    latency_ms: float | None = None,
    cfg: dict | None = None,
) -> None:
    sub_host = ""
    has_sub = False
    if SUB_URL_FILE.exists():
        try:
            u = SUB_URL_FILE.read_text(encoding="utf-8").strip()
            if u.startswith(("http://", "https://")):
                has_sub = True
                sub_host = urlparse(u).hostname or ""
        except OSError:
            pass
    if cfg is None and CONFIG_PATH.is_file():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            cfg = None
    socks_p, http_p = get_ports_from_cfg(cfg)
    cur_out = _sanitize_outbound_meta(extract_current_outbound(cfg))
    data = {
        "last_sync_ts": int(time.time()),
        "last_result": last_result,
        "sync_mode": env.get("SYNC_MODE", "adapt"),
        "auto_failover": env.get("AUTO_FAILOVER", "1") != "0",
        "keep_fragment": keep_fragment_setting(env),
        "node_filter": env.get("NODE_FILTER", ""),
        "pinned_key": env.get("PINNED_KEY", "") or env.get("LAST_NODE_KEY", ""),
        "has_sub_url": has_sub,
        "sub_host": sub_host,
        "healthy": healthy,
        "latency_ms": round(latency_ms, 1) if latency_ms and latency_ms < float("inf") else None,
        "http_port": http_p,
        "socks_port": socks_p,
        "has_backup": BACKUP_PATH.is_file(),
        "current_outbound": cur_out,
    }
    try:
        atomic_write(STATUS_PATH, json.dumps(data, ensure_ascii=False, indent=2) + "\n", mode=0o644)
    except OSError:
        pass


def save_nodes_cache(nodes: list[dict]) -> None:
    safe_nodes = [
        {
            "index": i,
            "name": n["name"],
            "canonical_key": n["canonical_key"],
            "address": n["address"],
            "port": n["port"],
            "security": n["security"],
            "sni": n["sni"],
            "network": n.get("network", "tcp"),
        }
        for i, n in enumerate(nodes)
    ]
    try:
        atomic_write(NODES_CACHE_PATH, json.dumps({"updated": int(time.time()), "nodes": safe_nodes}, ensure_ascii=False, indent=2) + "\n", mode=0o644)
    except OSError:
        pass


def fetch_valid_nodes(sub_url: str, http_port: int, prefer_proxy: bool) -> list[dict]:
    raw = fetch_subscription(sub_url, http_port=http_port, prefer_proxy=prefer_proxy)
    uris = decode_sub_lines(raw)
    parsed = [n for n in (parse_vless(u) for u in uris) if n]
    valid: list[dict] = []
    skipped = 0
    for n in parsed:
        if is_bogus_node(n, sub_url):
            skipped += 1
            continue
        valid.append(n)
    if skipped:
        print(f"[xray-sub] отфильтровано фейковых/битых узлов: {skipped}")
    return valid


def _match_node(cur_out: dict | None, nodes: list[dict], env: dict[str, str]) -> dict | None:
    if not nodes:
        return None
    target_key = (env.get("PINNED_KEY") or env.get("LAST_NODE_KEY") or "").strip()
    if target_key:
        for n in nodes:
            if n["canonical_key"] == target_key:
                return n
    if not cur_out:
        return None
    cur_addr = cur_out.get("address", "")
    cur_port = int(cur_out.get("port") or 443)
    cur_id = cur_out.get("id", "")
    cur_sni = cur_out.get("sni", "")
    # 1. Точное совпадение
    for n in nodes:
        if n["address"] == cur_addr and n["port"] == cur_port and n["id"] == cur_id:
            return n
    # 2. Совпадение по UUID + SNI (ротация адреса/IP VPS)
    for n in nodes:
        if cur_id and n["id"] == cur_id and cur_sni and n["sni"] == cur_sni:
            return n
    # 3. Единственный узел с тем же UUID
    same_id = [n for n in nodes if cur_id and n["id"] == cur_id]
    if len(same_id) == 1:
        return same_id[0]
    return None


def cmd_sync(force_from_sub: bool = False) -> int:
    env = load_env()
    sync_mode = env.get("SYNC_MODE", "adapt").lower()
    if sync_mode not in ("adapt", "pinned", "manual"):
        sync_mode = "adapt"
    auto_failover = env.get("AUTO_FAILOVER", "1") != "0"
    keep_fragment = keep_fragment_setting(env)
    node_filter = env.get("NODE_FILTER", "")

    old_cfg: dict | None = None
    if CONFIG_PATH.exists():
        try:
            old_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            old_cfg = None
    _, http_port = get_ports_from_cfg(old_cfg)
    cur_out = extract_current_outbound(old_cfg)
    cur_healthy, cur_ms = probe_live_proxy(http_port)

    if sync_mode == "manual" and not force_from_sub:
        msg = f"Ручной режим: активен {cur_out['address']}:{cur_out['port']}" if cur_out else "Ручной режим"
        print(f"[xray-sub] {msg}")
        write_status_file(msg, env, cur_healthy, cur_ms)
        return 0

    if not SUB_URL_FILE.exists():
        msg = "URL подписки не задан — конфиг не изменён"
        print(f"[xray-sub] {msg}")
        write_status_file(msg, env, cur_healthy, cur_ms)
        return 0

    sub_url = SUB_URL_FILE.read_text(encoding="utf-8").strip()
    try:
        sub_url = validate_subscription_url(sub_url)
    except ValueError as exc:
        msg = str(exc)
        print(f"[xray-sub] {msg}", file=sys.stderr)
        write_status_file(msg, env, cur_healthy, cur_ms)
        return 1

    try:
        nodes = fetch_valid_nodes(sub_url, http_port=http_port, prefer_proxy=cur_healthy)
    except Exception as exc:
        msg = f"Ошибка загрузки подписки (конфиг сохранён): {exc}"
        print(f"[xray-sub] {msg}", file=sys.stderr)
        write_status_file(msg, env, cur_healthy, cur_ms)
        return 1

    if not nodes:
        msg = "В подписке не найдено ни одного реального VLESS-узла — конфиг сохранён"
        print(f"[xray-sub] {msg}", file=sys.stderr)
        write_status_file(msg, env, cur_healthy, cur_ms)
        return 1

    save_nodes_cache(nodes)

    pinned_key = (env.get("PINNED_KEY") or "").strip()
    matched = _match_node(cur_out, nodes, env)

    # Защита ручного/стороннего VPS: если UUID текущего конфига нет ни у одного узла подписки и ничего не закреплено
    if (
        not force_from_sub
        and cur_out
        and not pinned_key
        and cur_out.get("id")
        and all(n["id"] != cur_out["id"] for n in nodes)
    ):
        msg = "Текущий конфиг — сторонний VPS (UUID нет в подписке); не перезаписываем."
        print(f"[xray-sub] {msg}")
        write_status_file(msg, env, cur_healthy, cur_ms)
        return 0

    # 1. Нашли текущий сервер в подписке — подстраиваем ТОЛЬКО если текущий упал или запросили принудительно
    if matched is not None:
        candidate = build_xray_config(matched, base_cfg=old_cfg, keep_fragment=keep_fragment)
        if old_cfg == candidate and cur_healthy:
            msg = f"Конфигурация VPS не изменилась, туннель работает ({cur_ms:.0f} мс): {matched['address']}"
            print(f"[xray-sub] {msg}")
            save_env({"LAST_NODE_KEY": matched["canonical_key"]})
            write_status_file(msg, load_env(), True, cur_ms)
            return 0

        if cur_healthy and not force_from_sub:
            msg = f"Текущий VPS работает стабильно ({cur_ms:.0f} мс: {cur_out['address']}) — замена не требуется"
            print(f"[xray-sub] {msg}")
            write_status_file(msg, env, True, cur_ms)
            return 0

        if old_cfg != candidate:
            print(f"[xray-sub] параметры VPS обновились ({matched['address']}:{matched['port']}), проверяем туннель…")
            ok_new, new_ms = probe_node_via_xray(matched, keep_fragment=keep_fragment)
            if ok_new:
                validate_and_apply_config(candidate, restart=True)
                save_env({"LAST_NODE_KEY": matched["canonical_key"]})
                msg = f"Конфигурация VPS подстроена -> {matched['address']}:{matched['port']} ({new_ms:.0f} мс)"
                print(f"[xray-sub] {msg}")
                write_status_file(msg, load_env(), True, new_ms)
                return 0
            if cur_healthy:
                msg = f"Новый вариант VPS не прошёл проверку 204 — сохранён рабочий конфиг ({cur_ms:.0f} мс)"
                print(f"[xray-sub] {msg}")
                write_status_file(msg, env, True, cur_ms)
                return 0

    # 2. Текущий узел не отвечает (или адаптивный первый старт) -> ищем живой резерв
    if cur_healthy and not force_from_sub:
        msg = f"Текущий туннель работает ({cur_ms:.0f} мс) — остаёмся на нём"
        print(f"[xray-sub] {msg}")
        write_status_file(msg, env, True, cur_ms)
        return 0

    if not force_from_sub and (sync_mode != "adapt" or not auto_failover):
        msg = "Туннель не отвечает, но автопереключение отключено (режим pinned/no-failover)"
        print(f"[xray-sub] {msg}")
        write_status_file(msg, env, False, None)
        return 1

    reality_nodes = [n for n in nodes if n["security"] == "reality"]
    pool = reality_nodes or nodes
    if node_filter:
        fl = node_filter.lower()
        filtered = [n for n in pool if fl in n["name"].lower() or fl in n["address"].lower()]
        if filtered:
            pool = filtered

    with ThreadPoolExecutor(max_workers=min(8, len(pool))) as ex:
        pings = list(ex.map(tcp_ping, pool))
    ordered = [n for ms, n in sorted(zip(pings, pool), key=lambda x: x[0]) if ms < float("inf")]
    if not ordered:
        ordered = pool[:5]

    for cand in ordered[:5]:
        print(f"[xray-sub] тестируем узел: {cand['name']} ({cand['address']}:{cand['port']})…")
        ok_c, c_ms = probe_node_via_xray(cand, keep_fragment=keep_fragment)
        if ok_c:
            cfg_c = build_xray_config(cand, base_cfg=old_cfg, keep_fragment=keep_fragment)
            validate_and_apply_config(cfg_c, restart=True)
            save_env({"LAST_NODE_KEY": cand["canonical_key"]})
            msg = f"Переключено на живой узел: {cand['address']}:{cand['port']} ({c_ms:.0f} мс)"
            print(f"[xray-sub] {msg}")
            write_status_file(msg, load_env(), True, c_ms)
            return 0

    msg = "Ни один узел из подписки не прошёл реальную проверку — текущий конфиг НЕ тронут"
    print(f"[xray-sub] {msg}", file=sys.stderr)
    write_status_file(msg, env, cur_healthy, cur_ms)
    return 1


def cmd_apply_uri(uri: str, mode: str = "manual", skip_probe: bool = False) -> int:
    node = parse_vless(uri)
    if not node:
        print("Неверный формат ссылки vless://", file=sys.stderr)
        return 2
    if is_bogus_node(node):
        print("Узел содержит недопустимый адрес или пустой Reality PublicKey", file=sys.stderr)
        return 2

    env = load_env()
    keep_fragment = keep_fragment_setting(env)
    old_cfg = None
    if CONFIG_PATH.exists():
        try:
            old_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            old_cfg = None

    ms = float("inf")
    if not skip_probe:
        if not Path(XRAY_BIN).is_file():
            print(f"Не найден бинарник Xray ({XRAY_BIN}). Установите пакет xray.", file=sys.stderr)
            return 1
        ok, ms = probe_node_via_xray(node, keep_fragment=keep_fragment)
        if not ok:
            # Автоматический fallback: пробуем противоположный режим фрагментации
            ok_alt, ms_alt = probe_node_via_xray(node, keep_fragment=not keep_fragment)
            if ok_alt:
                ok, ms = ok_alt, ms_alt
                keep_fragment = not keep_fragment
        if not ok:
            print(f"Узел {node['address']}:{node['port']} не прошёл реальную проверку туннеля (HTTPS 204)", file=sys.stderr)
            return 1

    new_cfg = build_xray_config(node, base_cfg=old_cfg, keep_fragment=keep_fragment)
    try:
        validate_and_apply_config(new_cfg, restart=True)
    except RuntimeError:
        # Если старый config.json содержал несовместимые routing/inbounds — применяем чистый конфиг
        if old_cfg is not None:
            new_cfg = build_xray_config(node, base_cfg=None, keep_fragment=keep_fragment)
            validate_and_apply_config(new_cfg, restart=True)
        else:
            raise
    sync_mode = "manual" if mode == "manual" else "adapt"
    save_env({
        "SYNC_MODE": sync_mode,
        "KEEP_FRAGMENT": "1" if keep_fragment else "0",
        "PINNED_KEY": "",
        "LAST_NODE_KEY": node["canonical_key"],
    })
    msg = f"Применён VPS {node['address']}:{node['port']}" + (f" ({ms:.0f} мс)" if ms < float("inf") else "")
    write_status_file(msg, load_env(), True, ms if ms < float("inf") else None)
    print(msg)
    return 0


def cmd_select_node(index: int) -> int:
    env = load_env()
    keep_fragment = keep_fragment_setting(env)
    old_cfg = None
    if CONFIG_PATH.exists():
        try:
            old_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            old_cfg = None
    _, http_port = get_ports_from_cfg(old_cfg)
    cur_healthy, _ = probe_live_proxy(http_port)

    if not SUB_URL_FILE.exists():
        print("Не найден /etc/xray/subscription.url", file=sys.stderr)
        return 1
    sub_url = SUB_URL_FILE.read_text(encoding="utf-8").strip()
    nodes = fetch_valid_nodes(sub_url, http_port=http_port, prefer_proxy=cur_healthy)
    save_nodes_cache(nodes)
    if index < 0 or index >= len(nodes):
        print(f"Индекс узла {index} вне диапазона (0..{len(nodes) - 1})", file=sys.stderr)
        return 2
    node = nodes[index]
    ok, ms = probe_node_via_xray(node, keep_fragment=keep_fragment)
    if not ok:
        print(f"Узел {node['address']}:{node['port']} не отвечает по туннелю", file=sys.stderr)
        return 1
    new_cfg = build_xray_config(node, base_cfg=old_cfg, keep_fragment=keep_fragment)
    try:
        validate_and_apply_config(new_cfg, restart=True)
    except RuntimeError:
        # Если старый config.json содержал несовместимые routing/inbounds — применяем чистый конфиг
        if old_cfg is not None:
            new_cfg = build_xray_config(node, base_cfg=None, keep_fragment=keep_fragment)
            validate_and_apply_config(new_cfg, restart=True)
        else:
            raise
    save_env({"PINNED_KEY": node["canonical_key"], "LAST_NODE_KEY": node["canonical_key"]})
    msg = f"Выбран узел подписки: {node['address']}:{node['port']} ({ms:.0f} мс)"
    write_status_file(msg, load_env(), True, ms)
    print(msg)
    return 0


def cmd_save_settings(args: argparse.Namespace) -> int:
    updates: dict[str, str] = {}
    if args.sync_mode in ("adapt", "pinned", "manual"):
        updates["SYNC_MODE"] = args.sync_mode
    if args.auto_failover is not None:
        updates["AUTO_FAILOVER"] = "1" if args.auto_failover == "1" else "0"
    if args.keep_fragment is not None:
        updates["KEEP_FRAGMENT"] = "1" if args.keep_fragment == "1" else "0"
    if args.node_filter is not None:
        updates["NODE_FILTER"] = args.node_filter.strip()

    if args.sub_url and args.sub_url.strip():
        try:
            validated_url = validate_subscription_url(args.sub_url)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        atomic_write(SUB_URL_FILE, validated_url + "\n", mode=0o600)

    if updates:
        save_env(updates)

    # При изменении keep_fragment обновляем finalmask в текущем config.json
    if args.keep_fragment is not None and CONFIG_PATH.exists():
        keep_frag = args.keep_fragment == "1"
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            ss = cfg["outbounds"][0]["streamSettings"]
            changed = False
            if ss.get("network", "tcp") == "tcp":
                if keep_frag and not (ss.get("finalmask") or {}).get("tcp"):
                    ss["finalmask"] = {
                        "tcp": [{"type": "fragment", "settings": {"delay": "0", "length": "10-20", "packets": "tlshello"}}]
                    }
                    changed = True
                elif not keep_frag and "finalmask" in ss:
                    ss.pop("finalmask", None)
                    changed = True
            if changed:
                validate_and_apply_config(cfg, restart=True)
        except Exception:
            pass

    if args.timer in ("enable", "disable"):
        if args.timer == "enable":
            subprocess.run(["systemctl", "enable", "--now", "xray-sub-update.timer"], check=False)
        else:
            subprocess.run(["systemctl", "disable", "--now", "xray-sub-update.timer"], check=False)

    env = load_env()
    _, hp = get_ports_from_cfg(json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else None)
    healthy, ms = probe_live_proxy(hp)
    write_status_file("Настройки VPN/VPS сохранены", env, healthy, ms)
    return 0


def cmd_rollback() -> int:
    if not BACKUP_PATH.is_file():
        print("Резервная копия /etc/xray/config.json.bak не найдена", file=sys.stderr)
        return 1
    cfg = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
    res = subprocess.run([XRAY_BIN, "run", "-test", "-config", str(BACKUP_PATH)], capture_output=True, text=True)
    if res.returncode != 0:
        print(f"Бэкап не прошёл проверку xray -test:\n{res.stderr}", file=sys.stderr)
        return 1
    shutil.copy2(BACKUP_PATH, CONFIG_PATH)
    _chmod_xray_secret(CONFIG_PATH, xray_readable=True)
    subprocess.run(["systemctl", "restart", "xray.service"], check=True)
    _, hp = get_ports_from_cfg(cfg)
    healthy, ms = probe_live_proxy(hp)
    write_status_file("Выполнен откат к config.json.bak", load_env(), healthy, ms, cfg=cfg)
    print("OK: откат к резервной копии выполнен")
    return 0


def cmd_check() -> int:
    """Читает статус и тестирует прокси без root-прав (вызывается из Theme Hub)."""
    status_meta: dict = {}
    if STATUS_PATH.is_file():
        try:
            status_meta = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except Exception:
            status_meta = {}

    cfg = None
    if CONFIG_PATH.is_file():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            cfg = None
    if cfg is not None:
        socks_p, http_p = get_ports_from_cfg(cfg)
        cur_out = _sanitize_outbound_meta(extract_current_outbound(cfg))
    else:
        socks_p = int(status_meta.get("socks_port") or DEFAULT_SOCKS_PORT)
        http_p = int(status_meta.get("http_port") or DEFAULT_HTTP_PORT)
        cur_out = _sanitize_outbound_meta(status_meta.get("current_outbound"))

    svc_active = subprocess.run(["systemctl", "is-active", "--quiet", "xray.service"]).returncode == 0
    tmr_active = subprocess.run(["systemctl", "is-active", "--quiet", "xray-sub-update.timer"]).returncode == 0
    healthy, latency_ms = probe_live_proxy(http_p, timeout=4.0) if svc_active else (False, float("inf"))

    cached_nodes: list = []
    if NODES_CACHE_PATH.is_file():
        try:
            cached_nodes = json.loads(NODES_CACHE_PATH.read_text(encoding="utf-8")).get("nodes") or []
        except Exception:
            cached_nodes = []

    out = {
        "xray_installed": Path(XRAY_BIN).is_file(),
        "service_active": svc_active,
        "timer_active": tmr_active,
        "has_backup": BACKUP_PATH.is_file(),
        "http_port": http_p,
        "socks_port": socks_p,
        "healthy": healthy,
        "latency_ms": round(latency_ms, 1) if latency_ms < float("inf") else None,
        "current_outbound": cur_out,
        "status_meta": status_meta,
        "cached_nodes": cached_nodes,
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Xray VPS/VPN smart synchronizer")
    sub = ap.add_subparsers(dest="cmd")

    p_sync = sub.add_parser("sync", help="Проверить и синхронизировать конфиг VPS по подписке")
    p_sync.add_argument("--force-from-sub", action="store_true")

    sub.add_parser("check", help="Вывести JSON статуса без прав root")

    p_uri = sub.add_parser("apply-uri", help="Импортировать vless:// URI")
    p_uri.add_argument("uri")
    p_uri.add_argument("--mode", default="manual", choices=("manual", "adapt"))
    p_uri.add_argument("--skip-probe", action="store_true")

    p_sel = sub.add_parser("select-node", help="Выбрать узел из подписки по индексу")
    p_sel.add_argument("index", type=int)

    p_sav = sub.add_parser("save-settings", help="Сохранить политику подписки и таймера")
    p_sav.add_argument("--sub-url", default="")
    p_sav.add_argument("--sync-mode", default="")
    p_sav.add_argument("--auto-failover", default=None)
    p_sav.add_argument("--keep-fragment", default=None)
    p_sav.add_argument("--node-filter", default=None)
    p_sav.add_argument("--timer", default="")

    sub.add_parser("rollback", help="Откатить config.json из .bak")

    args = ap.parse_args()
    cmd = args.cmd or "sync"
    if cmd == "sync":
        return cmd_sync(force_from_sub=getattr(args, "force_from_sub", False))
    if cmd == "check":
        return cmd_check()
    if cmd == "apply-uri":
        return cmd_apply_uri(args.uri, mode=args.mode, skip_probe=args.skip_probe)
    if cmd == "select-node":
        return cmd_select_node(args.index)
    if cmd == "save-settings":
        return cmd_save_settings(args)
    if cmd == "rollback":
        return cmd_rollback()
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"{exc}", file=sys.stderr)
        raise SystemExit(1)
