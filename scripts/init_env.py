"""Generate a private configuration once without printing the secret."""

import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
target = root / ".env"
if not target.exists():
    template = (root / ".env.example").read_text(encoding="utf-8")
    with target.open("x", encoding="utf-8") as config:
        target.chmod(0o600)
        config.write(template.replace("API_KEY=", "API_KEY=" + secrets.token_hex(32), 1))
    print("Created .env")
else:
    print("Kept existing .env")
