from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parents[1]


def gateway_auth(config, state, default_env='TECHNICAL_GATEWAY_API_KEY'):
    """Authentication is an explicit setting, independent of saved credentials."""
    required = config.get('require_api_key', False)
    if not isinstance(required, bool):
        raise ValueError('require_api_key must be a JSON boolean')
    if not required:
        return False, None
    token = os.environ.get(config.get('api_key_env', default_env), '').strip()
    token_path = Path(state)/'token.txt'
    if not token:
        if not token_path.exists():
            with token_path.open('x', encoding='utf-8') as stream:
                stream.write(secrets.token_urlsafe(32)+'\n')
        token = token_path.read_text(encoding='utf-8').strip()
    if len(token)<24:
        raise ValueError('API key must contain at least 24 characters')
    return True, token

def now():
    return datetime.now(timezone.utc).isoformat()

def contained(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Path escapes the configured data root")
    return path

def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
