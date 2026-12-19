"""模型自动检测。

优先复用已经配置的 DSH Agent 地址，探测 /novabot/api/health；
发现可用就把该地址写入当前账号，避免重启后一直显示“未配置”。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from .settings import Settings

log = logging.getLogger(__name__)

PROBE_TIMEOUT = 2.0


def agent_chat_url(base: str) -> str:
    base = (base or "").strip().rstrip("/")
    if not base:
        return ""
    if "/novabot/api/" in base:
        return base if base.endswith("/chat") else base + "/chat"
    return base + "/novabot/api/chat"


def agent_health_url(base: str) -> str:
    base = (base or "").strip().rstrip("/")
    if not base:
        return ""
    if "/novabot/api/" in base:
        root = base.split("/novabot/api/", 1)[0]
        return root + "/novabot/api/health"
    return base + "/novabot/api/health"


def _dedupe(values) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip().rstrip("/")
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _listening_ports() -> list[int]:
    """优先使用纯 Win32 API 定位 DeepSeek Harness 监听端口，避免每轮拉起 netstat 全表盲扫。"""
    if os.name == "nt":
        try:
            from .platform_probe import _dsh_process_ports

            dsh_ports = _dsh_process_ports()
            if dsh_ports:
                return [p for p in dsh_ports if p != 19100]
        except Exception:  # noqa: BLE001
            pass
        return []
    ports: set[int] = set()
    try:
        out = subprocess.run(["ss", "-ltn"], capture_output=True, text=True, timeout=3).stdout
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 4:
                continue
            port = int(parts[3].rsplit(":", 1)[-1])
            if 1024 < port < 65536:
                ports.add(port)
    except Exception:  # noqa: BLE001
        return []
    ports.discard(19100)
    return sorted(ports)


def candidates(db) -> list[str]:
    values: list[str] = []
    g = Settings(db)
    for key in ("llm.agent_endpoint", "platform.dsh_url"):
        with contextlib.suppress(Exception):
            values.append(str(g.get(key) or ""))
    rows = db.query("SELECT id FROM accounts WHERE enabled = 1 ORDER BY sort_order, id") if db.table_exists("accounts") else []
    for row in rows:
        try:
            st = Settings(db, account_id=row["id"])
            values.append(str(st.get("llm.agent_endpoint") or ""))
            values.append(str(st.get("platform.dsh_url") or ""))
        except Exception:  # noqa: BLE001
            pass
    for env in ("NOVABOT_DSH_URL", "NOVABOT_AGENT_ENDPOINT", "DSH_URL"):
        values.append(os.environ.get(env, ""))
    return _dedupe(agent_chat_url(v) if not str(v).strip().endswith("/chat") else v for v in values if str(v).strip())


async def probe(endpoint: str, *, client: httpx.AsyncClient | None = None) -> bool:
    url = agent_health_url(endpoint)
    if not url:
        return False
    own = client is None
    client = client or httpx.AsyncClient(timeout=PROBE_TIMEOUT)
    try:
        r = await client.get(url)
        if r.status_code != 200:
            return False
        data = r.json()
        return bool(data.get("ok") and data.get("name") == "novabot")
    except Exception:  # noqa: BLE001
        return False
    finally:
        if own:
            await client.aclose()


async def discover(client: httpx.AsyncClient) -> str:
    """扫描本机监听端口，找 /novabot/api/health 返回 Novabot 的 DSH。"""
    ports = _listening_ports()
    if not ports:
        return ""
    endpoints = [f"http://127.0.0.1:{p}/novabot/api/chat" for p in ports]
    results = await asyncio.gather(*(probe(e, client=client) for e in endpoints), return_exceptions=True)
    for endpoint, ok in zip(endpoints, results, strict=True):
        if ok is True:
            log.info("在本机端口发现 DSH：%s", endpoint)
            return endpoint
    return ""


async def detect_and_apply(db, *, refresh=None) -> dict:
    """探测可用 Agent；成功后写入账号并尝试刷新运行中的 pipeline。"""
    found = ""
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT) as client:
        for endpoint in candidates(db):
            if await probe(endpoint, client=client):
                found = endpoint
                break
        if not found:
            found = await discover(client)
    if not found:
        return {"ok": False, "error": "没有探测到可用的 Novabot Agent（DSH）", "endpoint": ""}

    settings = Settings(db)
    with contextlib.suppress(Exception):
        settings.get("llm.agent_auto")
    cur_global_type = str(settings.get("llm.agent_type") or "").strip().lower()
    cur_global_bridge = bool(settings.get("llm.bridge_router_enabled"))
    # 刷新 DSH 桥接地址，绝不覆盖用户已明确选择的 trae / custom 自定义地址，也不改写其他主底座类型
    if cur_global_type in ("", "dsh", "antigravity"):
        settings.set("llm.agent_endpoint", found)
    with contextlib.suppress(Exception):
        settings.set("platform.dsh_url", found.split("/novabot/api/", 1)[0])
    if not cur_global_bridge and cur_global_type in ("", "dsh"):
        settings.set("llm.agent_enabled", True)
        if not cur_global_type:
            settings.set("llm.agent_type", "dsh")

    updated = []
    rows = db.query("SELECT id FROM accounts WHERE enabled = 1 ORDER BY sort_order, id") if db.table_exists("accounts") else []
    for row in rows:
        acc = str(row["id"])
        st = Settings(db, account_id=acc)
        try:
            auto = bool(st.get("llm.agent_auto"))
        except Exception:  # noqa: BLE001
            auto = True
        if not auto:
            continue
        # 已经明确配置了别的直连模型时不覆盖；空模型/未配置才自动挂 Agent
        # 明确选了 TRAE / 其他桥接时，不被 DSH 自动探测覆盖。
        bridge_on = bool(st.get("llm.bridge_router_enabled"))
        agent_type = str(st.get("llm.agent_type") or "").strip().lower()
        if bridge_on or agent_type not in ("", "dsh"):
            continue
        # Plan A：DSH + 自定义 provider，只更新 DSH 端点，不动 provider/model。
        if str(st.get("llm.dsh_provider") or "").strip():
            st.set("llm.agent_enabled", True)
            st.set("llm.agent_type", "dsh")
            st.set("llm.agent_endpoint", found)
            updated.append(acc)
            continue
        if str(st.get("llm.default") or "").strip() and not bool(st.get("llm.agent_enabled")):
            continue
        st.set("llm.agent_enabled", True)
        st.set("llm.agent_type", "dsh")
        st.set("llm.agent_endpoint", found)
        updated.append(acc)
    if callable(refresh):
        try:
            await refresh()
        except Exception as e:  # noqa: BLE001
            log.warning("刷新模型连接失败：%s", e)
    return {"ok": True, "endpoint": found, "accounts": updated}


async def probe_loop(db, refresh=None, interval: float = 60.0) -> None:
    """后台每 60 秒探测；DSH 重启或换端口后尽快自动接上。"""
    while True:
        try:
            g = Settings(db)
            auto = bool(g.get("llm.agent_auto"))
            if auto:
                result = await detect_and_apply(db, refresh=refresh)
                if result.get("ok"):
                    log.info("模型自动检测：%s（更新 %s 个账号）", result["endpoint"], len(result["accounts"]))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.debug("模型自动检测失败：%s", e)
        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# 多底座实时模型列表自动检测（DSH 原生+自定义 API / 反重力 agy / OpenAI & Ollama）
# ---------------------------------------------------------------------------

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_AGY_MODELS_CACHE: dict = {"ts": 0.0, "cmd": "", "data": None}
_AGY_EFFORT_SUFFIXES = ("xhigh", "medium", "high", "low", "neon", "carbon", "argon")


_TRAE_CHANNEL_PREFIXES = ("traecode/", "traework/", "cn-cli/", "intl-cli/", "intl-work/")
_TRAE_CHANNEL_LABELS = {
    "traecode": "Trae Code",
    "traework": "Trae Work",
    "cn-cli": "CodeBuddy CN",
    "intl-cli": "CodeBuddy Intl",
    "intl-work": "WorkBuddy",
}
_TRAE_CHANNEL_ORDER = {"traecode": 0, "traework": 1, "cn-cli": 2, "intl-cli": 3, "intl-work": 4, "": 5}


def _parse_dsh_settings_providers(settings_path: Path) -> list[dict]:
    """解析 DSH settings.yaml 中的 llm-custom.providers（含本地 baseURL 与 models；apiKey 仅内存内供本机探测，绝不外泄）。"""
    if not settings_path.is_file():
        return []
    try:
        raw_text = settings_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    # 优先用 PyYAML 解析（兼容任意缩进/字段顺序/引号风格）
    try:
        import yaml  # type: ignore[import-untyped]

        doc = yaml.safe_load(raw_text)
        if isinstance(doc, dict):
            custom = doc.get("llm-custom")
            provs = custom.get("providers") if isinstance(custom, dict) else None
            if isinstance(provs, dict):
                out: list[dict] = []
                for pid_raw, spec in provs.items():
                    if not isinstance(spec, dict):
                        continue
                    pid = str(pid_raw or "").strip()
                    if not pid:
                        continue
                    display = str(spec.get("displayName") or spec.get("name") or pid).strip()
                    base_url = str(spec.get("baseURL") or spec.get("baseUrl") or spec.get("base_url") or "").strip()
                    api_key = str(spec.get("apiKey") or spec.get("api_key") or "").strip()
                    if not api_key:
                        env_name = str(spec.get("apiKeyEnv") or spec.get("api_key_env") or "").strip()
                        if env_name:
                            api_key = os.environ.get(env_name, "").strip()
                    models_out: list[dict] = []
                    for item in spec.get("models") or []:
                        if isinstance(item, dict):
                            mid = str(item.get("id") or item.get("model") or "").strip()
                            if mid:
                                models_out.append({
                                    "provider": pid,
                                    "provider_name": display,
                                    "id": mid,
                                    "name": str(item.get("name") or mid).strip(),
                                    "source": "dsh-custom",
                                })
                        elif isinstance(item, str) and item.strip():
                            mid = item.strip()
                            models_out.append({
                                "provider": pid,
                                "provider_name": display,
                                "id": mid,
                                "name": mid,
                                "source": "dsh-custom",
                            })
                    is_trae = (
                        pid.lower() in ("trae", "newapi", "trae-gateway", "traecode")
                        or "trae" in display.lower()
                        or any(m["id"].startswith(_TRAE_CHANNEL_PREFIXES) for m in models_out)
                    )
                    out.append({
                        "id": pid,
                        "name": display,
                        "base_url": base_url,
                        "api_key": api_key,
                        "is_trae": is_trae,
                        "models": models_out,
                    })
                return out
    except Exception:  # noqa: BLE001
        pass

    # 无 PyYAML 或 YAML 有语法瑕疵时的轻量缩进解析兜底
    providers: list[dict] = []
    cur_prov: dict | None = None
    in_custom = False
    in_providers = False
    in_models = False
    cur_id = ""
    cur_name = ""

    def flush_model() -> None:
        nonlocal cur_id, cur_name
        if cur_prov is not None and cur_id:
            cur_prov["models"].append({
                "provider": cur_prov["id"],
                "provider_name": cur_prov["name"],
                "id": cur_id,
                "name": cur_name or cur_id,
                "source": "dsh-custom",
            })
        cur_id = ""
        cur_name = ""

    def flush_prov() -> None:
        nonlocal cur_prov
        flush_model()
        if cur_prov is not None:
            pid = cur_prov["id"]
            display = cur_prov["name"]
            cur_prov["is_trae"] = (
                pid.lower() in ("trae", "newapi", "trae-gateway", "traecode")
                or "trae" in display.lower()
                or any(m["id"].startswith(_TRAE_CHANNEL_PREFIXES) for m in cur_prov["models"])
            )
            providers.append(cur_prov)
            cur_prov = None

    for raw in raw_text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0:
            flush_prov()
            in_custom = stripped == "llm-custom:"
            in_providers = False
            in_models = False
            continue
        if not in_custom:
            continue
        if indent == 2:
            flush_prov()
            in_providers = stripped == "providers:"
            in_models = False
            continue
        if not in_providers:
            continue
        if indent == 4 and stripped.endswith(":"):
            flush_prov()
            pid = stripped[:-1].strip().strip("'\"")
            cur_prov = {"id": pid, "name": pid, "base_url": "", "api_key": "", "is_trae": False, "models": []}
            in_models = False
            continue
        if cur_prov is None:
            continue
        if indent == 6:
            if stripped.startswith("displayName:"):
                cur_prov["name"] = stripped.split(":", 1)[1].strip().strip("'\"") or cur_prov["id"]
            elif stripped.startswith(("baseURL:", "baseUrl:", "base_url:")):
                cur_prov["base_url"] = stripped.split(":", 1)[1].strip().strip("'\"")
            elif stripped.startswith(("apiKey:", "api_key:")):
                cur_prov["api_key"] = stripped.split(":", 1)[1].strip().strip("'\"")
            elif stripped == "models:":
                in_models = True
            else:
                flush_model()
                in_models = False
            continue
        if in_models and indent >= 8:
            if stripped.startswith("- id:"):
                flush_model()
                cur_id = stripped[5:].strip().strip("'\"")
            elif stripped.startswith("- name:"):
                flush_model()
                cur_name = stripped[7:].strip().strip("'\"")
            elif stripped.startswith("id:"):
                cur_id = stripped[3:].strip().strip("'\"")
            elif stripped.startswith("name:"):
                cur_name = stripped[5:].strip().strip("'\"")
    flush_prov()
    return providers


def parse_dsh_custom_models(settings_path: Path) -> list[dict]:
    """解析 DSH settings.yaml 的 llm-custom.providers 模型列表（仅读非敏感名称与 ID，绝不返回密钥）。"""
    out: list[dict] = []
    for p in _parse_dsh_settings_providers(settings_path):
        out.extend(p.get("models") or [])
    return out


def _dsh_settings_files(home: Path | None = None) -> list[Path]:
    user_home = Path(home or Path.home()).resolve()
    profiles_dir = user_home / ".dsh" / "profiles"
    cand_files: list[Path] = []
    desktop_sf = profiles_dir / "desktop" / "settings.yaml"
    if desktop_sf.is_file():
        cand_files.append(desktop_sf)
    if profiles_dir.is_dir():
        for child in sorted(profiles_dir.iterdir()):
            sf = child / "settings.yaml"
            if sf.is_file() and sf not in cand_files:
                cand_files.append(sf)
    return cand_files


def detect_dsh_trae_provider(home: Path | None = None) -> str:
    """自动识别 DSH settings.yaml 中 TRAE 对应的 provider ID（如 `trae` 或 `newapi`）。"""
    for sf in _dsh_settings_files(home):
        for p in _parse_dsh_settings_providers(sf):
            if p.get("is_trae") and p.get("id"):
                return str(p["id"])
    return "newapi"


def _is_localhost_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return u.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))


def normalize_trae_models(raw_items: list[dict]) -> list[dict]:
    """整理 TRAE / CodeBuddy 网关模型列表：保留全部站点通道模型，去除与通道前缀重复的裸 ID。"""
    prefixed_bare: set[str] = set()
    parsed: list[tuple[int, int, dict]] = []
    seen_ids: set[str] = set()

    for item in raw_items or []:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or item.get("model") or "").strip()
        if not mid:
            continue
        if "/" in mid:
            ch, bare = mid.split("/", 1)
            if ch in _TRAE_CHANNEL_LABELS and bare:
                prefixed_bare.add(bare.lower())

    for idx, item in enumerate(raw_items or []):
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or item.get("model") or "").strip()
        if not mid or mid in seen_ids:
            continue
        ch = ""
        bare = mid
        if "/" in mid:
            head, tail = mid.split("/", 1)
            if head in _TRAE_CHANNEL_LABELS and tail:
                ch = head
                bare = tail
        # 已有通道前缀版本（如 traecode/glm-5.2、traework/glm-5.3）时，跳过冗余裸名
        if not ch and mid.lower() in prefixed_bare:
            continue
        seen_ids.add(mid)
        raw_name = str(item.get("name") or "").strip()
        display_name = bare if (not raw_name or raw_name == mid) else raw_name
        ch_label = _TRAE_CHANNEL_LABELS.get(ch, "TRAE")
        label = f"{ch_label} · {display_name}" if ch else f"TRAE · {display_name}"
        parsed.append((
            _TRAE_CHANNEL_ORDER.get(ch, 5),
            idx,
            {
                "id": mid,
                "name": display_name,
                "label": label,
                "channel": ch or "default",
                "channel_label": ch_label,
            },
        ))

    parsed.sort(key=lambda x: (x[0], x[1]))
    return [row for _, _, row in parsed]


def _trae_model_candidates(
    *,
    endpoint: str = "",
    token: str = "",
    root: Path | None = None,
    home: Path | None = None,
) -> list[tuple[str, str, str]]:
    """收集本机所有可能的 TRAE / trae-gateway 模型列表探测目标 [(models_url, token, source_tag)]。"""
    cands: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(url: str, tok: str, src: str) -> None:
        u = (url or "").strip().rstrip("/")
        if not u or not _is_localhost_url(u):
            return
        if u.endswith("/novabot/api/chat"):
            u = u[: -len("/novabot/api/chat")] + "/v1/models"
        elif u.endswith("/v1/chat/completions"):
            u = u[: -len("/v1/chat/completions")] + "/v1/models"
        elif u.endswith("/v1"):
            u = u + "/models"
        elif not u.endswith("/models"):
            u = u + "/v1/models"
        key = (u, tok or "")
        if key in seen:
            return
        seen.add(key)
        cands.append((u, tok or "", src))

    # 1. 用户已配置的 TRAE 桥地址
    if endpoint:
        add(endpoint, token, "configured_bridge")

    # 2. 本地 trae-plugin 目录下的 novabot-trae-bridge 与 trae-gateway 配置
    roots: list[Path] = []
    project_root = Path(root).resolve() if root else Path(__file__).resolve().parent.parent
    roots.append(project_root / "trae-plugin")

    # 检查 dsh-launcher/config.json 记录的 traeRoot
    user_home = Path(home or Path.home()).resolve()
    launcher_cfgs = [
        project_root / "trae-plugin" / "dsh-launcher" / "config.json",
        user_home / ".dsh" / "profiles" / "desktop" / "node_modules" / "dsh-trae-launcher" / "config.json",
    ]
    for lc in launcher_cfgs:
        if lc.is_file():
            try:
                ldata = json.loads(lc.read_text(encoding="utf-8-sig"))
                tr = str(ldata.get("traeRoot") or "").strip()
                if tr:
                    tr_p = Path(tr).resolve()
                    if tr_p not in roots:
                        roots.append(tr_p)
            except Exception:  # noqa: BLE001
                pass

    for rdir in roots:
        # 2a. trae-gateway/config.json（最全：含全部站点的 /v1/models）
        gw_cfg = rdir / "trae-gateway" / "config.json"
        if gw_cfg.is_file():
            try:
                gdata = json.loads(gw_cfg.read_text(encoding="utf-8-sig"))
                host = str(gdata.get("host") or "127.0.0.1").strip() or "127.0.0.1"
                port = int(gdata.get("port") or 8788)
                gkey = str(gdata.get("apiKey") or "").strip()
                add(f"http://{host}:{port}/v1/models", gkey, "trae_gateway_config")
            except Exception:  # noqa: BLE001
                pass
        # 2b. novabot-trae-bridge/config.json
        br_cfg = rdir / "novabot-trae-bridge" / "config.json"
        if br_cfg.is_file():
            try:
                bdata = json.loads(br_cfg.read_text(encoding="utf-8-sig"))
                listen = str(bdata.get("listen") or "127.0.0.1:9230").strip()
                bkey = str(bdata.get("apiKey") or "").strip()
                add(f"http://{listen}/v1/models", bkey, "trae_bridge_config")
                up_url = str(bdata.get("upstreamBaseUrl") or "").strip()
                up_key = str(bdata.get("upstreamApiKey") or "").strip()
                if up_url:
                    add(up_url, up_key, "trae_bridge_upstream")
            except Exception:  # noqa: BLE001
                pass

    # 3. DSH settings.yaml 中 TRAE 提供商的本机 baseURL
    for sf in _dsh_settings_files(home):
        for p in _parse_dsh_settings_providers(sf):
            if p.get("is_trae") and p.get("base_url"):
                add(str(p["base_url"]), str(p.get("api_key") or ""), "dsh_trae_provider")

    # 4. 常见本机默认端口兜底
    for port in (9230, 9231, 9220, 8788):
        add(f"http://127.0.0.1:{port}/v1/models", token, f"local_port_{port}")
        if token:
            add(f"http://127.0.0.1:{port}/v1/models", "", f"local_port_{port}")

    return cands


async def discover_trae_models(
    *,
    endpoint: str = "",
    token: str = "",
    root: Path | None = None,
    home: Path | None = None,
) -> dict:
    """自动探测本机 TRAE 桥 / trae-gateway 并拉取全部可用模型（含 traecode / traework / codebuddy 等全部通道）。"""
    cands = _trae_model_candidates(endpoint=endpoint, token=token, root=root, home=home)
    if not cands:
        return {"ok": False, "error": "未找到本机 TRAE 桥或 trae-gateway 候选地址", "models": []}

    best_raw: list[dict] = []
    best_source = ""
    best_endpoint = ""
    last_err = ""

    async with httpx.AsyncClient(timeout=4.0) as client:
        for url, tok, src in cands:
            headers = {}
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
                headers["X-Platform-Token"] = tok
            try:
                r = await client.get(url, headers=headers)
                if r.status_code >= 400:
                    last_err = f"HTTP {r.status_code}: {r.text[:160]}"
                    continue
                data = r.json()
                items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
                if not isinstance(items, list) or not items:
                    continue
                # 若命中仅返回 1 个兜底模型（如 bridge 上游离线只回 auto），继续看看有没有更全的候选
                if len(items) > len(best_raw):
                    best_raw = items
                    best_source = src
                    best_endpoint = url
                if len(best_raw) >= 4:
                    break
            except Exception as e:  # noqa: BLE001
                last_err = str(e)[:160]

    if not best_raw:
        return {
            "ok": False,
            "error": last_err or "未检测到运行中的本机 TRAE 桥或 trae-gateway",
            "models": [],
        }

    normalized = normalize_trae_models(best_raw)
    return {
        "ok": True,
        "source": best_source,
        "endpoint": best_endpoint,
        "total_raw": len(best_raw),
        "models": normalized,
    }


async def discover_dsh_models(
    db=None,
    *,
    endpoint: str = "",
    token: str = "",
    home: Path | None = None,
) -> dict:
    """自动发现 DSH 原生模型 + DSH 内接入的全部自定义 API 提供商与模型。"""
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(provider: str, model_id: str, name: str = "", provider_name: str = "", source: str = "dsh") -> None:
        pid = str(provider or "").strip()
        mid = str(model_id or "").strip()
        if not mid:
            return
        key = (pid, mid)
        if key in seen:
            return
        seen.add(key)
        out.append({
            "provider": pid,
            "provider_name": str(provider_name or pid or "DSH 原生").strip(),
            "id": mid,
            "name": str(name or mid).strip(),
            "source": source,
        })

    # 1. DSH 原生默认模型
    add("", "deepseek-flash", "DeepSeek-V4.1-Flash", "DSH 原生", "native")
    add("", "deepseek-v4-pro", "DeepSeek-V4-Pro", "DSH 原生", "native")

    # 2. 若 DSH 在线且插件支持 /novabot/api/models，优先拉取运行时模型目录
    ep = (endpoint or "").strip()
    if not ep and db is not None:
        with contextlib.suppress(Exception):
            ep = str(Settings(db).get("llm.agent_endpoint") or "").strip()
    if ep:
        root = ep.split("/novabot/api/", 1)[0].rstrip("/")
        if root.startswith(("http://127.0.0.1", "http://localhost")):
            headers = {}
            if token:
                headers["Authorization"] = f"Bearer {token}"
                headers["X-Platform-Token"] = token
            try:
                async with httpx.AsyncClient(timeout=3.0) as cli:
                    r = await cli.get(root + "/novabot/api/models", headers=headers)
                    if r.status_code == 200:
                        data = r.json()
                        for m in data.get("models") or []:
                            add(
                                str(m.get("provider") or ""),
                                str(m.get("id") or ""),
                                str(m.get("name") or m.get("id") or ""),
                                str(m.get("providerName") or m.get("provider_name") or m.get("provider") or "DSH"),
                                str(m.get("source") or "runtime"),
                            )
            except Exception:  # noqa: BLE001
                pass

    # 3. 兜底直读 DSH 本地 profile settings.yaml（即使 DSH 尚未重启也能立刻看到新接的 API 模型）
    local_provider_probes: list[dict] = []
    trae_provider = ""
    for sf in _dsh_settings_files(home):
        for p in _parse_dsh_settings_providers(sf):
            if p.get("is_trae") and not trae_provider:
                trae_provider = str(p["id"])
            for m in p.get("models") or []:
                add(m["provider"], m["id"], m["name"], m["provider_name"], m["source"])
            if p.get("base_url") and _is_localhost_url(str(p["base_url"])):
                local_provider_probes.append(p)

    # 4. 对 DSH settings.yaml 中指向本机端口的自定义提供商（如本地 trae-gateway / Ollama / vLLM），
    #    进一步实时拉取其 /models，自动补全 settings.yaml 未逐条手写的新模型（apiKey 仅本机内存使用，绝不输出）。
    if local_provider_probes:
        async with httpx.AsyncClient(timeout=3.0) as cli:
            for p in local_provider_probes:
                base = str(p["base_url"]).strip().rstrip("/")
                url = base + "/models" if base.endswith("/v1") else base + "/v1/models"
                headers = {}
                if p.get("api_key"):
                    headers["Authorization"] = f"Bearer {p['api_key']}"
                try:
                    r = await cli.get(url, headers=headers)
                    if r.status_code != 200:
                        continue
                    data = r.json()
                    items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
                    if not isinstance(items, list):
                        continue
                    if p.get("is_trae"):
                        for nm in normalize_trae_models(items):
                            add(str(p["id"]), nm["id"], nm["label"], str(p["name"]), "dsh-live")
                    else:
                        for it in items:
                            if isinstance(it, dict):
                                mid = str(it.get("id") or it.get("name") or "").strip()
                                if mid:
                                    add(str(p["id"]), mid, str(it.get("name") or mid), str(p["name"]), "dsh-live")
                except Exception:  # noqa: BLE001
                    pass

    # 若 DSH 已配置 TRAE 提供商但 settings.yaml 未存明文 apiKey（例如密钥保存在 DSH 密钥库），
    # 自动借用 discover_trae_models() 补全该提供商下的全部实时模型（如 traecode/* 与 traework/*）。
    if trae_provider:
        trae_live = await discover_trae_models(home=home)
        if trae_live.get("ok"):
            prov_name = next((m["provider_name"] for m in out if m["provider"] == trae_provider), "Trae")
            for nm in trae_live.get("models") or []:
                add(trae_provider, nm["id"], nm.get("label") or nm.get("name") or nm["id"], prov_name, "dsh-trae-live")

    providers: list[dict] = []
    p_seen: set[str] = set()
    for m in out:
        pid = m["provider"]
        if pid not in p_seen:
            p_seen.add(pid)
            providers.append({"id": pid, "name": m["provider_name"]})

    return {"ok": True, "models": out, "providers": providers, "trae_provider": trae_provider or "newapi"}


def parse_antigravity_models_output(raw: str) -> dict:
    """解析 `agy models` 输出为前端可用的 families / options / raw_models。"""
    families: dict[str, list[str]] = {}
    labels: dict[str, str] = {}
    raw_models: list[dict] = []

    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or "\t" not in s:
            continue
        mid, disp = [x.strip() for x in s.split("\t", 1)]
        if not mid or mid.startswith("Fetching"):
            continue

        family = mid
        effort = ""
        for suf in _AGY_EFFORT_SUFFIXES:
            if mid.endswith(f"-{suf}"):
                family = mid[: -(len(suf) + 1)]
                effort = suf
                break
        if family == "gemini-pro-orchestrator" and not effort:
            effort = "carbon"

        clean_label = re.sub(r"\s*\([^)]*\)\s*$", "", disp).strip() or family
        if family not in labels:
            labels[family] = clean_label
        eff_list = families.setdefault(family, [])
        if effort and effort not in eff_list:
            eff_list.append(effort)
        raw_models.append({
            "id": mid,
            "name": disp or mid,
            "family": family,
            "effort": effort,
        })

    # 统一 effort 排序
    order = {k: i for i, k in enumerate(("low", "medium", "high", "xhigh", "neon", "carbon", "argon"))}
    for fam, effs in families.items():
        if not effs:
            families[fam] = ["low", "medium", "high"]
        else:
            effs.sort(key=lambda x: order.get(x, 99))

    options = [[fam, labels.get(fam, fam)] for fam in families]
    return {"families": families, "options": options, "models": raw_models}


async def discover_antigravity_models(*, command: str = "", force: bool = False) -> dict:
    """动态调用 `agy models` 获取反重力账号当前全部可用模型（带 60 秒缓存，失败回退内置预设）。"""
    from .adapters.llm.antigravity import DEFAULT_COMMAND, FAMILIES

    cmd = (command or "").strip() or DEFAULT_COMMAND
    if not Path(cmd).is_file():
        found = shutil.which("agy")
        if found:
            cmd = found

    now = time.monotonic()
    if (
        not force
        and _AGY_MODELS_CACHE["data"] is not None
        and _AGY_MODELS_CACHE["cmd"] == cmd
        and (now - float(_AGY_MODELS_CACHE["ts"])) < 60.0
    ):
        return dict(_AGY_MODELS_CACHE["data"])

    def _run_cli() -> tuple[int, str]:
        proc = subprocess.run(
            [cmd, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_NO_WINDOW,
        )
        return proc.returncode, proc.stdout or ""

    if cmd and (Path(cmd).is_file() or shutil.which(cmd)):
        try:
            rc, out = await asyncio.to_thread(_run_cli)
            parsed = parse_antigravity_models_output(out)
            if rc == 0 and parsed["models"]:
                res = {"ok": True, "source": "agy_cli", **parsed}
                _AGY_MODELS_CACHE.update({"ts": now, "cmd": cmd, "data": res})
                return res
        except Exception as e:  # noqa: BLE001
            log.debug("agy models 探测失败：%s", e)

    # 回退到内置预设，保证界面始终可用
    fallback_families = {k: list(v) for k, v in FAMILIES.items()}
    fallback_options = [[k, k] for k in fallback_families]
    fallback_models = [
        {"id": f"{k}-{e}", "name": f"{k} ({e})", "family": k, "effort": e}
        for k, effs in fallback_families.items()
        for e in effs
    ]
    return {
        "ok": True,
        "source": "fallback",
        "families": fallback_families,
        "options": fallback_options,
        "models": fallback_models,
    }


async def discover_openai_models(base_url: str, api_key: str = "") -> dict:
    """从 OpenAI 兼容 API（/models）或本地 Ollama（/api/tags）拉取可用模型列表。"""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return {"ok": False, "error": "请先填写接口地址 (base_url)", "models": []}
    if not base.startswith(("http://", "https://")):
        return {"ok": False, "error": "接口地址必须以 http:// 或 https:// 开头", "models": []}

    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    models: list[dict] = []
    source = "openai"
    last_err = ""
    try:
        async with httpx.AsyncClient(timeout=12.0) as cli:
            # 1. 标准 OpenAI /models
            url_v1 = base + "/models" if base.endswith("/v1") else base + "/v1/models"
            for target in (base + "/models", url_v1):
                try:
                    r = await cli.get(target, headers=headers)
                    if r.status_code == 200:
                        data = r.json()
                        items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
                        for it in items or []:
                            if isinstance(it, dict):
                                mid = str(it.get("id") or it.get("name") or "").strip()
                                if mid:
                                    models.append({"id": mid, "name": str(it.get("name") or mid)})
                        if models:
                            break
                    else:
                        last_err = f"HTTP {r.status_code}: {r.text[:160]}"
                except Exception as e:  # noqa: BLE001
                    last_err = str(e)[:160]

            # 2. Ollama /api/tags 兜底
            if not models:
                origin = re.sub(r"/v1/?$", "", base)
                try:
                    r2 = await cli.get(origin + "/api/tags")
                    if r2.status_code == 200:
                        data2 = r2.json()
                        for it in data2.get("models") or []:
                            mid = str(it.get("name") or it.get("model") or "").strip()
                            if mid:
                                models.append({"id": mid, "name": mid})
                        if models:
                            source = "ollama"
                except Exception as e:  # noqa: BLE001
                    last_err = last_err or str(e)[:160]
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200], "models": []}

    if not models:
        return {"ok": False, "error": last_err or "未拉取到可用模型", "models": []}
    # 去重保序
    dedup: list[dict] = []
    seen: set[str] = set()
    for m in models:
        if m["id"] not in seen:
            seen.add(m["id"])
            dedup.append(m)
    return {"ok": True, "source": source, "models": dedup}
