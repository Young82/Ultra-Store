"""WireGuard interface management.

Manages the wg config file and applies peer changes via the `wg` CLI.
Falls back to a no-op dev mode when WireGuard tools are not installed
(e.g. during development on a machine without WireGuard).
"""

import logging
import platform
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

logger = logging.getLogger(__name__)

_WG_CONFIG_PATH = Path("/etc/wireguard/ultra-store.conf")
_WG_INTERFACE = "ultra-store"

# Windows: WireGuard installs wg.exe next to wireguard.exe
_WG_BIN = shutil.which("wg") or (
    r"C:\Program Files\WireGuard\wg.exe"
    if platform.system() == "Windows"
    else "/usr/bin/wg"
)
_DEV_MODE = not shutil.which("wg")


class PeerConfig(NamedTuple):
    public_key: str
    allowed_ip: str      # e.g. "10.0.0.3/32"
    endpoint: str | None  # e.g. "203.0.113.1:51820" — None if not reachable directly


def _run(cmd: list[str]) -> bool:
    """Run a subprocess command. Returns True on success."""
    if _DEV_MODE:
        logger.debug("[DEV] wg command skipped: %s", " ".join(cmd))
        return True
    try:
        subprocess.run(cmd, check=True, capture_output=True)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        logger.error("WireGuard command failed: %s — %s", " ".join(cmd), exc)
        return False


def add_peer(peer: PeerConfig) -> bool:
    """Add or update a WireGuard peer at the kernel level."""
    cmd = [
        _WG_BIN,
        "set",
        _WG_INTERFACE,
        "peer",
        peer.public_key,
        "allowed-ips",
        peer.allowed_ip,
    ]
    if peer.endpoint:
        cmd += ["endpoint", peer.endpoint]
    return _run(cmd)


def remove_peer(public_key: str) -> bool:
    """Remove a WireGuard peer from the interface."""
    return _run([_WG_BIN, "set", _WG_INTERFACE, "peer", public_key, "remove"])


def write_config(
    private_key: str,
    listen_port: int,
    peers: list[PeerConfig],
    wg_address: str,
) -> None:
    """Write a complete WireGuard config file (overwrites existing)."""
    lines = [
        "[Interface]",
        f"PrivateKey = {private_key}",
        f"ListenPort = {listen_port}",
        f"Address = {wg_address}/24",
        "",
    ]
    for peer in peers:
        lines += [
            "[Peer]",
            f"PublicKey = {peer.public_key}",
            f"AllowedIPs = {peer.allowed_ip}",
        ]
        if peer.endpoint:
            lines.append(f"Endpoint = {peer.endpoint}")
        lines.append("")

    config_text = "\n".join(lines)
    if _DEV_MODE:
        logger.debug("[DEV] WireGuard config (not written):\n%s", config_text)
        return

    _WG_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    _WG_CONFIG_PATH.write_text(config_text)
    _WG_CONFIG_PATH.chmod(0o600)
    logger.info("WireGuard config written to %s", _WG_CONFIG_PATH)


def sync_config() -> bool:
    """Reload the interface from the config file using wg syncconf."""
    if _DEV_MODE:
        logger.debug("[DEV] wg syncconf skipped")
        return True
    return _run([_WG_BIN, "syncconf", _WG_INTERFACE, str(_WG_CONFIG_PATH)])


def is_dev_mode() -> bool:
    return _DEV_MODE
