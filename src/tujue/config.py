import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "cache"
PAPERS = ROOT / "data" / "papers.jsonl"
CHUNKS = ROOT / "data" / "chunks.jsonl"
LOCK = ROOT / "data" / "corpus.lock.json"   # committed: fixes the paper list


def env(name, default=""):
    if os.environ.get(name):
        return os.environ[name]
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text("utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip("\"'")
    return default


def load(name):
    return yaml.safe_load((ROOT / "config" / f"{name}.yaml").read_text("utf-8"))


def read_jsonl(path):
    import json
    if not path.exists():
        raise SystemExit(f"{path.name} is missing: run the earlier stage first.")
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]


def write_jsonl(path, rows):
    import json
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "utf-8")
