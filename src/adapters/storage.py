"""Object storage adapter (raw uploaded CSVs/PDFs)."""
from pathlib import Path


class LocalStorage:
    def __init__(self, base_dir: str):
        self.base = Path(base_dir).resolve()
        self.base.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, key: str) -> Path:
        raw_key = str(key or "").replace("\\", "/")
        candidate = (self.base / raw_key).resolve()
        if not candidate.is_relative_to(self.base) or candidate == self.base:
            raise ValueError("Invalid storage key: path traversal detected")
        return candidate

    def put(self, key: str, data: bytes) -> str:
        path = self._resolve_safe_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return f"file://{path}"

    def get(self, key: str) -> bytes:
        return self._resolve_safe_path(key).read_bytes()

    def list(self, prefix: str = "") -> list:
        return [
            str(p.relative_to(self.base))
            for p in self.base.rglob("*") if p.is_file() and str(p.relative_to(self.base)).startswith(prefix)
        ]
