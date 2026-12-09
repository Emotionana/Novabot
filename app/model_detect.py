"""模型自动检测。

优先复用已经配置的 DSH Agent 地址，探测 /novabot/api/health；
发现可用就把该地址写入当前账号，避免重启后一直显示“未配置”。
"""

from __future__ import annotations

import asyncio
import contextlib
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
    settings.set("llm.agent_enabled", True)
    settings.set("llm.agent_type", "dsh")
    settings.set("llm.agent_endpoint", found)
    with contextlib.suppress(Exception):
        settings.set("platform.dsh_url", found.split("/novabot/api/", 1)[0])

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
        if str(st.get("llm.default") or "").strip() and str(st.get("llm.agent_enabled")):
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


def parse_dsh_custom_models(settings_path: Path) -> list[dict]:
    """解析 DSH settings.yaml 的 llm-custom.providers 模型列表（仅读非敏感名称与 ID，绝不读密钥）。"""
    if not settings_path.is_file():
        return []
    models: list[dict] = []
    try:
        lines = settings_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    in_custom = False
    in_providers = False
    cur_provider = ""
    cur_display = ""
    in_models = False
    cur_id = ""
    cur_name = ""

    def flush() -> None:
        nonlocal cur_id, cur_name
        if cur_provider and cur_id:
            models.append({
                "provider": cur_provider,
                "provider_name": cur_display or cur_provider,
                "id": cur_id,
                "name": cur_name or cur_id,
                "source": "dsh-custom",
            })
        cur_id = ""
        cur_name = ""

    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0:
            flush()
            in_custom = stripped == "llm-custom:"
            in_providers = False
            cur_provider = ""
            in_models = False
            continue
        if not in_custom:
            continue
        if indent == 2:
            flush()
            in_providers = stripped == "providers:"
            cur_provider = ""
            in_models = False
            continue
        if not in_providers:
            continue
        if indent == 4 and stripped.endswith(":"):
            flush()
            cur_provider = stripped[:-1].strip().strip("'\"")
            cur_display = cur_provider
            in_models = False
            continue
        if indent == 6:
            if stripped.startswith("displayName:"):
                cur_display = stripped.split(":", 1)[1].strip().strip("'\"")
            elif stripped == "models:":
                in_models = True
            else:
                flush()
                in_models = False
            continue
        if in_models and indent >= 8:
            if stripped.startswith("- id:"):
                flush()
                cur_id = stripped[5:].strip().strip("'\"")
            elif stripped.startswith("id:"):
                cur_id = stripped[3:].strip().strip("'\"")
            elif stripped.startswith("name:"):
                cur_name = stripped[5:].strip().strip("'\"")
    flush()
    return models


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
    user_home = Path(home or Path.home()).resolve()
    profiles_dir = user_home / ".dsh" / "profiles"
    cand_files: list[Path] = [profiles_dir / "desktop" / "settings.yaml"]
    if profiles_dir.is_dir():
        for child in sorted(profiles_dir.iterdir()):
            sf = child / "settings.yaml"
            if sf.is_file() and sf not in cand_files:
                cand_files.append(sf)
    for sf in cand_files:
        for m in parse_dsh_custom_models(sf):
            add(m["provider"], m["id"], m["name"], m["provider_name"], m["source"])

    providers: list[dict] = []
    p_seen: set[str] = set()
    for m in out:
        pid = m["provider"]
        if pid not in p_seen:
            p_seen.add(pid)
            providers.append({"id": pid, "name": m["provider_name"]})

    return {"ok": True, "models": out, "providers": providers}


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
