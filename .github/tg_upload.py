#!/usr/bin/env python3
import asyncio
import hashlib
import html
import os
import re
import sys
import time
import tomllib
from pathlib import Path

from telethon import TelegramClient, helpers
from telethon.crypto import aes
from telethon.errors import FloodWaitError, RPCError
from telethon.network import MTProtoSender
from telethon.sessions import MemorySession
from telethon.tl.functions.upload import SaveBigFilePartRequest, SaveFilePartRequest
from telethon.tl.types import InputFile, InputFileBig

BUILD_DIR = Path("build")
CONFIG_PATH = Path("config.toml")
BUILD_MD_PATH = Path("build.md")
MAX_ALBUM_SIZE = 10
MAX_CAPTION_LEN = 1024
PART_SIZE = 512 * 1024
PARALLEL_CONNECTIONS = max(1, int(os.environ.get("TG_UPLOAD_WORKERS", "8")))
MAX_PART_RETRIES = 5


def load_app_configs(config_path: Path) -> list[dict]:
    if not config_path.exists():
        return []
    data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    default_source = data.get("patches-source", "https://github.com/MorpheApp/morphe-patches")
    apps = []
    for table_name, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        app_name = cfg.get("app-name", table_name)
        patches_source = cfg.get("patches-source", default_source)
        apps.append({
            "table": table_name,
            "app_name": app_name,
            "prefix": app_name.lower().replace(" ", "-") + "-",
            "patches_source": patches_source,
        })
    return apps


def parse_build_md(build_md_path: Path) -> tuple[dict[str, str], dict[str, tuple[str, str, str]]]:
    app_versions: dict[str, str] = {}
    patch_info: dict[str, tuple[str, str, str]] = {}
    if not build_md_path.exists():
        return app_versions, patch_info

    lines = build_md_path.read_text(encoding="utf-8").splitlines()
    for i, raw in enumerate(lines):
        line = raw.strip()
        m_patch = re.match(r"^Patches:\s+(\S+)/patches-(.+?)\.[^.\s]+$", line)
        if m_patch:
            src, ver = m_patch.group(1), m_patch.group(2)
            tag_url = f"{src.rstrip('/')}/releases" if src.startswith(("http://", "https://")) else f"https://github.com/{src}/releases"
            if i + 1 < len(lines):
                m_cl = re.search(r"\((https?://[^)]+)\)", lines[i + 1])
                if m_cl:
                    tag_url = m_cl.group(1)
            patch_info[src.lower()] = (src, ver, tag_url)
            continue

        if ":" in line and not line.startswith((">", "[", "CLI:", "Patches:", "Skipped:")):
            key, val = line.split(":", 1)
            key, val = key.strip(), val.strip()
            if key and val and " " not in key and " " not in val:
                app_versions[key.lower()] = val

    return app_versions, patch_info


def match_app(filename: str, apps: list[dict]) -> dict | None:
    low = filename.lower()
    for app in sorted(apps, key=lambda a: len(a["prefix"]), reverse=True):
        if low.startswith(app["prefix"]):
            return app
    return None


def extract_version_from_filename(filename: str) -> str:
    m = re.search(
        r"-(?:(?:nomount-module|corepatch)-)?v(\d.+?)(?:-(?:all|arm64-v8a|arm-v7a|x86_64|x86))?(?:-corepatch)?\.(?:zip|apk)$",
        filename,
    )
    return m.group(1) if m else ""


def filter_arm64_preferred(files: list[Path]) -> list[Path]:
    """Skip -all variants when a matching -arm64-v8a build exists; keep universal-only apps."""
    names = {p.name for p in files}
    result: list[Path] = []
    for p in files:
        arm64_name = re.sub(r"-all(?=(?:-corepatch)?\.(?:zip|apk)$)", "-arm64-v8a", p.name, count=1)
        if arm64_name != p.name and arm64_name in names:
            continue
        result.append(p)
    return result


def build_caption(
    title: str,
    files: list[Path],
    apps: list[dict],
    app_versions: dict[str, str],
    patch_info: dict[str, tuple[str, str, str]],
    release_tag: str,
    repo: str,
) -> str:
    header = f"<b>{html.escape(title)}</b>"
    if release_tag and repo:
        rel_url = f"https://github.com/{repo}/releases/tag/{release_tag}"
        header += f' - <a href="{html.escape(rel_url)}">Build #{html.escape(release_tag)}</a>'
    elif release_tag:
        header += f" - Build #{html.escape(release_tag)}"

    seen: set[str] = set()
    entries: list[str] = []
    for path in files:
        app = match_app(path.name, apps)
        if app:
            key = app["table"].lower()
            if key in seen:
                continue
            seen.add(key)
            display_name = app["app_name"]
            app_ver = app_versions.get(key) or extract_version_from_filename(path.name)
            p_src_key = app["patches_source"].lower()
            fallback_url = f"{app['patches_source'].rstrip('/')}/releases" if app["patches_source"].startswith(("http://", "https://")) else f"https://github.com/{app['patches_source']}/releases"
            p_src, p_ver, p_url = patch_info.get(
                p_src_key,
                (app["patches_source"], "?", fallback_url),
            )
            ver_str = f" <code>v{html.escape(app_ver)}</code>" if app_ver else ""
            p_ver_str = p_ver if p_ver.startswith("v") else f"v{p_ver}"
            p_owner = p_src.rstrip("/").rsplit("/", 2)[-2] if "/" in p_src else p_src
            p_label = html.escape(f"{p_owner}'s patches", quote=False)
            entries.append(
                f"• <b>{html.escape(display_name)}</b>{ver_str}\n"
                f' -&gt; <a href="{html.escape(p_url)}">{p_label}</a> <code>{html.escape(p_ver_str)}</code>'
            )
        else:
            if path.name in seen:
                continue
            seen.add(path.name)
            entries.append(f"• <code>{html.escape(path.name)}</code>")

    caption = header + "\n\n" + "\n".join(entries)
    plain_len = len(re.sub(r"<[^>]+>", "", caption))
    if plain_len > MAX_CAPTION_LEN:
        caption = header + "\n\n" + "\n".join(
            f"• <b>{html.escape(e.split('<b>')[1].split('</b>')[0])}</b>"
            for e in entries if "<b>" in e
        )
    return caption


class ParallelUploader:
    """Uploads a file across multiple parallel MTProtoSender connections on the client's DC."""

    def __init__(self, client: TelegramClient, connections: int = PARALLEL_CONNECTIONS) -> None:
        self.client = client
        self.connections = connections
        self._dc = None
        self._senders: list[MTProtoSender] = []

    async def __aenter__(self) -> "ParallelUploader":
        self._dc = await self.client._get_dc(self.client.session.dc_id)
        self._senders = list(
            await asyncio.gather(*(self._connect_sender() for _ in range(self.connections)))
        )
        print(f"[tg] Opened {len(self._senders)} parallel MTProto connections (DC {self._dc.id})", flush=True)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._senders:
            await asyncio.gather(*(s.disconnect() for s in self._senders), return_exceptions=True)
            self._senders.clear()

    async def _connect_sender(self) -> MTProtoSender:
        sender = MTProtoSender(self.client.session.auth_key, loggers=self.client._log)
        await sender.connect(
            self.client._connection(
                self._dc.ip_address,
                self._dc.port,
                self._dc.id,
                loggers=self.client._log,
                proxy=self.client._proxy,
            )
        )
        return sender

    async def _send_part(self, worker_id: int, req, filename: str) -> None:
        for attempt in range(1, MAX_PART_RETRIES + 1):
            sender = self._senders[worker_id]
            if not sender.is_connected():
                sender = await self._connect_sender()
                self._senders[worker_id] = sender
            try:
                res = await self.client._call(sender, req)
                if not res:
                    raise RuntimeError(f"SavePart returned False for {filename} part {req.file_part}")
                return
            except FloodWaitError as e:
                if attempt >= MAX_PART_RETRIES:
                    raise
                wait = e.seconds + 1
                print(f"[tg] FloodWait {wait}s on {filename} part {req.file_part}, retrying...", flush=True)
                await asyncio.sleep(wait)
            except RPCError as e:
                m = re.search(r"FLOOD(?:_PREMIUM)?_WAIT_(\d+)", str(e))
                if m and attempt < MAX_PART_RETRIES:
                    wait = int(m.group(1)) + 1
                    print(f"[tg] FloodWait {wait}s on {filename} part {req.file_part}, retrying...", flush=True)
                    await asyncio.sleep(wait)
                else:
                    raise
            except (ConnectionError, OSError, asyncio.TimeoutError) as e:
                if attempt >= MAX_PART_RETRIES:
                    raise
                print(
                    f"[tg] Worker {worker_id} error ({e}), reconnecting ({attempt}/{MAX_PART_RETRIES})...",
                    flush=True,
                )
                await asyncio.sleep(min(2 * attempt, 10))
                try:
                    await sender.disconnect()
                except Exception:
                    pass
                self._senders[worker_id] = await self._connect_sender()

    async def upload_file(self, path: Path) -> InputFile | InputFileBig:
        file_size = path.stat().st_size
        if file_size == 0:
            raise ValueError(f"Cannot upload empty file: {path}")

        file_id = helpers.generate_random_long()
        part_count = (file_size + PART_SIZE - 1) // PART_SIZE
        is_big = file_size > 10 * 1024 * 1024
        hash_md5 = hashlib.md5()

        size_mb = file_size / 1048576
        t0 = time.monotonic()
        uploaded_bytes = 0
        last_pct = 0
        next_idx = 0

        print(f"[tg] Uploading {path.name} ({size_mb:.1f} MB)...", flush=True)

        with path.open("rb") as f:
            def read_next() -> tuple[int, bytes] | None:
                nonlocal next_idx
                if next_idx >= part_count:
                    return None
                data = f.read(PART_SIZE)
                if not data:
                    return None
                idx = next_idx
                next_idx += 1
                if not is_big:
                    hash_md5.update(data)
                return idx, data

            async def worker(worker_id: int) -> None:
                nonlocal uploaded_bytes, last_pct
                while True:
                    item = read_next()
                    if item is None:
                        return
                    part_idx, data = item
                    req = (
                        SaveBigFilePartRequest(file_id, part_idx, part_count, data)
                        if is_big
                        else SaveFilePartRequest(file_id, part_idx, data)
                    )
                    await self._send_part(worker_id, req, path.name)
                    uploaded_bytes += len(data)
                    pct = int(uploaded_bytes * 100 / file_size)
                    if (pct >= last_pct + 25 and pct < 100) or (uploaded_bytes >= file_size and last_pct < 100):
                        last_pct = 100 if uploaded_bytes >= file_size else pct
                        elapsed = max(time.monotonic() - t0, 0.1)
                        speed = (uploaded_bytes / 1048576) / elapsed
                        print(
                            f"[tg] {path.name}: {last_pct}% ({uploaded_bytes / 1048576:.1f}/{size_mb:.1f} MB, {speed:.1f} MB/s)",
                            flush=True,
                        )

            async with asyncio.TaskGroup() as tg:
                for i in range(min(len(self._senders), part_count)):
                    tg.create_task(worker(i))

        if is_big:
            return InputFileBig(file_id, part_count, path.name)
        return InputFile(file_id, part_count, path.name, hash_md5.hexdigest())


async def send_batch(
    client: TelegramClient,
    uploader: ParallelUploader,
    channel: str | int,
    title: str,
    files: list[Path],
    apps: list[dict],
    app_versions: dict[str, str],
    patch_info: dict[str, tuple[str, str, str]],
    release_tag: str,
    repo: str,
) -> None:
    if not files:
        print(f"[tg] Skipping empty batch: {title}", flush=True)
        return

    total_chunks = (len(files) + MAX_ALBUM_SIZE - 1) // MAX_ALBUM_SIZE
    for idx in range(0, len(files), MAX_ALBUM_SIZE):
        chunk = files[idx : idx + MAX_ALBUM_SIZE]
        part_num = idx // MAX_ALBUM_SIZE + 1
        chunk_title = f"{title} ({part_num}/{total_chunks})" if total_chunks > 1 else title
        caption = build_caption(chunk_title, chunk, apps, app_versions, patch_info, release_tag, repo)
        captions = [""] * (len(chunk) - 1) + [caption] if len(chunk) > 1 else caption

        print(f"[tg] Starting batch {chunk_title} ({len(chunk)} files)...", flush=True)
        uploaded = [await uploader.upload_file(p) for p in chunk]
        await client.send_file(
            channel,
            uploaded,
            caption=captions,
            force_document=True,
            parse_mode="html",
        )
        print(f"[tg] Sent {chunk_title}", flush=True)


async def main() -> None:
    api_id = int(os.environ["TG_API_ID"])
    api_hash = os.environ["TG_API_HASH"]
    bot_token = os.environ["TG_BOT_TOKEN"]
    raw_channel = os.environ["TG_CHANNEL"].strip()
    channel: str | int = int(raw_channel) if raw_channel.lstrip("-").isdigit() else raw_channel

    release_tag = os.environ.get("RELEASE_TAG", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    only_arm64 = os.environ.get("TG_ONLY_ARM64", "false").lower() == "true"

    backend = "cryptg" if getattr(aes, "cryptg", None) else ("libssl" if getattr(aes, "_libssl", None) else "pyaes (SLOW)")
    print(f"[tg] AES backend: {backend}", flush=True)

    if not BUILD_DIR.exists():
        print("[tg] build/ directory not found, exiting.", file=sys.stderr)
        sys.exit(1)

    all_files = sorted(p for p in BUILD_DIR.iterdir() if p.is_file())
    if only_arm64:
        all_files = filter_arm64_preferred(all_files)

    modules = [p for p in all_files if p.name.endswith(".zip") and "nomount-module" in p.name]
    nonroot = [p for p in all_files if p.name.endswith(".apk") and "corepatch" not in p.name]
    corepatch = [p for p in all_files if p.name.endswith(".apk") and "corepatch" in p.name]

    apps = load_app_configs(CONFIG_PATH)
    app_versions, patch_info = parse_build_md(BUILD_MD_PATH)

    client = TelegramClient(MemorySession(), api_id, api_hash, flood_sleep_threshold=60)
    await client.start(bot_token=bot_token)
    try:
        entity = await client.get_input_entity(channel)
        async with ParallelUploader(client) as uploader:
            await send_batch(client, uploader, entity, "📦 RVMM-NM Modules", modules, apps, app_versions, patch_info, release_tag, repo)
            await send_batch(client, uploader, entity, "🍌 RVMM Non-Root APKs", nonroot, apps, app_versions, patch_info, release_tag, repo)
            await send_batch(client, uploader, entity, "🍉 RVMM-CorePatch APKs", corepatch, apps, app_versions, patch_info, release_tag, repo)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
