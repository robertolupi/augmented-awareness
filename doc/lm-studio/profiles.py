"""Generate machine-local LM Studio choices without editing the active configuration."""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SERVER = ROOT / ".venv/bin/aww-mcp"
SYNTHETIC = ROOT / "tests/fixtures/reflection/profile.toml"


def aww(config: Path, profile: str, *, count=False):
    args = ["--config", str(config), "--profile", profile]
    if count:
        args.append("--count-calls")
    return {"command": str(SERVER), "args": args}


def main():
    if not SERVER.is_file():
        raise SystemExit("Run uv sync in the project root first.")
    policy = HERE / "reflection.toml"
    if not policy.exists():
        with policy.open("xb") as stream:
            stream.write((HERE / "reflection.example.toml").read_bytes())
    journal = aww(policy, "journal")
    choices = {
        "chat": {},
        "synthetic": {"aww": aww(SYNTHETIC, "journal", count=True)},
        "closed": {"aww": aww(SYNTHETIC, "closed", count=True)},
        "journal": {"aww": journal},
    }
    for name, servers in choices.items():
        folder = HERE / "local" / name
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "mcp.json"
        target.write_text(json.dumps({"mcpServers": servers}, indent=2) + "\n")
        print(target)


if __name__ == "__main__":
    main()
