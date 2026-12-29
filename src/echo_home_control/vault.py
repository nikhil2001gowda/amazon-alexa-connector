"""Encrypted token vault: AES-256-GCM, key from env/secure vault only.
Never store token plain, in chat, or in git. File mode 600."""
from __future__ import annotations
import base64, os
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

def state_dir() -> Path:
    env = os.environ.get("ECHO_HOME_CONTROL_STATE")
    if env:
        return Path(env)
    # Source checkout: project work/ (existing vault lives there).
    project_work = Path(__file__).resolve().parents[2] / "work"
    if (project_work / "token.vault").exists() or (project_work.parent / "pyproject.toml").exists():
        return project_work
    if (Path.cwd() / "work" / "token.vault").exists():
        return Path.cwd() / "work"
    # Installed package: per-user state, never site-packages.
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        return base / "EchoHomeControl"
    return Path.home() / ".local" / "state" / "echo-home-control"

def ensure_vault_key() -> bytes:
    """Key from env, else work/vault.key (600, gitignored work/); generate
    once if absent. Key value is never printed/logged."""
    raw = os.environ.get("ECHO_HOME_CONTROL_VAULT_KEY", "")
    if raw:
        return _decode(raw)
    kf = state_dir() / "vault.key"
    if kf.exists():
        return _decode(kf.read_text().strip())
    key = os.urandom(32)
    kf.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(kf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(base64.urlsafe_b64encode(key).decode())
    os.chmod(kf, 0o600)
    return key

def _decode(raw: str) -> bytes:
    key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    if len(key) != 32:
        raise ValueError("vault key must be 32 bytes, base64url")
    return key

def _key() -> bytes:
    return ensure_vault_key()

def save_token(path: Path, token: bytes) -> None:
    nonce = os.urandom(12)
    ct = AESGCM(_key()).encrypt(nonce, token, b"echo-home-control-v1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(nonce + ct); os.chmod(path, 0o600)

def load_token(path: Path) -> bytes:
    data = path.read_bytes()
    return AESGCM(_key()).decrypt(data[:12], data[12:], b"echo-home-control-v1")
