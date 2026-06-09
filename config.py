import secrets
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # WireGuard public key — permanent identity of this node.
    # Set automatically on first run by wireguard/keygen.py.
    node_id: str = ""
    wg_private_ip: str = "10.0.0.1"
    display_name: str = "Node"
    location_hint: str = ""
    # Must equal the unanimously agreed network-wide allocation.
    disk_allocated_bytes: int = 10 * 1024**3  # 10 GB

    database_url: str = "sqlite+aiosqlite:///./ultra_store.db"
    chunk_storage_dir: str = "./chunk_data"

    # Random secret used to sign session tokens. Persisted in .env so tokens
    # survive restarts. Rotated only when explicitly changed.
    secret_key: str = Field(default_factory=lambda: secrets.token_hex(32))
    session_ttl_seconds: int = 86_400  # 24 hours

    # Port this node listens on (both client and peer APIs).
    node_port: int = 8000

    # Gossip heartbeat interval.
    gossip_interval_seconds: int = 30
    # Periodic checksum reconciliation interval.
    sync_interval_seconds: int = 3_600


settings = Settings()
