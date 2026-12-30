"""Read the workspace's DeepSeek settings and Windows-protected key."""
import base64
import json
import os
from pathlib import Path
import subprocess

SETTINGS = Path(__file__).with_name("DeepSeek.json")
BASE_URL = "https://api.deepseek.com"


def deepseek_config(load_key=True):
    if not SETTINGS.is_file():
        return None
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    if not load_key:
        return BASE_URL, settings["model"], None
    key_path = (SETTINGS.parent / settings["credential"]).resolve()
    if not key_path.is_file():
        return None
    cipher = key_path.read_text(encoding="ascii").strip()
    if cipher.startswith("v2:"):
        try:
            import win32crypt
            _, secret = win32crypt.CryptUnprotectData(bytes.fromhex(cipher[3:]), None, None, None, 1)
            return BASE_URL, settings["model"], secret.decode("ascii")
        except Exception:
            raise RuntimeError("无法解密当前 Windows 用户保存的 DeepSeek 密钥。") from None
    env = {**os.environ, "KG_DEEPSEEK_DPAPI": str(key_path)}
    script = """
    $ErrorActionPreference = 'Stop'
    $cipher = [IO.File]::ReadAllText($env:KG_DEEPSEEK_DPAPI)
    $secure = ConvertTo-SecureString -String $cipher
    $value = [System.Net.NetworkCredential]::new('', $secure).Password
    [Console]::Out.Write($value)
    """
    command = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        ["pwsh.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
        env=env, capture_output=True, timeout=15, check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise RuntimeError("无法读取当前 Windows 用户保存的 DeepSeek 密钥。")
    return BASE_URL, settings["model"], result.stdout.decode("ascii").strip()
