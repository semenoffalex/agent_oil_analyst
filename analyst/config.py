"""Configuration loading: route lists, denylist, ingest settings, env.

Pure reads from YAML files and environment variables. No model calls.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"


@dataclass(frozen=True)
class RouteLists:
    """Closed EN+RU route lists (ADR 0005). A miss is a miss."""

    forecast_verbs: dict[str, list[str]] = field(default_factory=dict)
    time_sensitive: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> "RouteLists":
        path = path or CONFIG_DIR / "route_lists.yaml"
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(
            forecast_verbs=raw.get("forecast_verbs", {}),
            time_sensitive=raw.get("time_sensitive", {}),
        )


@dataclass(frozen=True)
class Denylist:
    """Yellow-press denylist (ADR 0008). Not an allowlist."""

    domains: tuple[str, ...] = ()

    @classmethod
    def load(cls, path: Path | None = None) -> "Denylist":
        path = path or CONFIG_DIR / "denylist.yaml"
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(domains=tuple(d.lower() for d in raw.get("domains", [])))


@dataclass(frozen=True)
class RAGConfig:
    embedding_model: str = "intfloat/multilingual-e5-base"
    """RAG vector store configuration (ADR 0012)."""

    chroma_path: str = "./data/chroma"
    samples_path: str = "./data/samples"
    retrieve_k: int = 5


def load_rag_config(env: EnvConfig | None = None) -> RAGConfig:
    """Build RAGConfig from environment (or defaults)."""
    if env is None:
        env = EnvConfig(
            deepseek_api_key="",
            deepseek_model="deepseek-v4-flash",
            deepseek_base_url="https://api.deepseek.com",
            deepseek_thinking=0,
            chainlit_host="0.0.0.0",
            chainlit_port=8000,
            chroma_path=Path("./data/chroma"),
            samples_path=Path("./data/samples"),
            reports_path=Path("./data/reports"),
            retrieve_k=5,
            yfinance_default_symbol="BZ=F",
            yfinance_wti_symbol="CL=F",
        )
    return RAGConfig(
        embedding_model=env.embedding_model,
        chroma_path=str(env.chroma_path),
        samples_path=str(env.samples_path),
        retrieve_k=env.retrieve_k,
    )

def load_denylist(path: Path | None = None) -> set[str]:
    """Load the denylist as a set of domain strings.

    Convenience wrapper around Denylist.load() for use by web.py.
    """
    return set(Denylist.load(path).domains)


@dataclass(frozen=True)
class IngestConfig:
    max_tokens: int = 512
    overlap_tokens: int = 50
    agencies: dict[str, dict[str, Any]] = field(default_factory=dict)


def load_ingest_config(path: Path | None = None) -> IngestConfig:
    path = path or CONFIG_DIR / "ingest.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    chunking = raw.get("chunking", {})
    return IngestConfig(
        max_tokens=int(chunking.get("max_tokens", 512)),
        overlap_tokens=int(chunking.get("overlap_tokens", 50)),
        agencies=raw.get("agencies", {}),
    )


@dataclass(frozen=True)
class EnvConfig:
    """Everything from `.env` (ADR 0052: keys and model id only in .env)."""

    deepseek_api_key: str
    deepseek_model: str
    deepseek_base_url: str
    deepseek_thinking: int
    chainlit_host: str
    chainlit_port: int
    chroma_path: Path
    samples_path: Path
    reports_path: Path
    retrieve_k: int
    yfinance_default_symbol: str
    yfinance_wti_symbol: str
    embedding_model: str = "intfloat/multilingual-e5-base"


def load_env(env_file: Path | None = None) -> EnvConfig:
    """Load config from environment, optionally after reading an .env file.

    We parse the .env file manually (no python-dotenv dependency): the format
    is `KEY=VALUE` lines with `#` comments. Existing environment variables win.
    """
    if env_file is not None and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())

    return EnvConfig(
        deepseek_api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
        deepseek_model=os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash"),
        deepseek_base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        deepseek_thinking=int(os.environ.get("DEEPSEEK_THINKING", "0")),
        chainlit_host=os.environ.get("CHAINLIT_HOST", "0.0.0.0"),
        chainlit_port=int(os.environ.get("CHAINLIT_PORT", "8000")),
        chroma_path=Path(os.environ.get("CHROMA_PATH", "./data/chroma")),
        samples_path=Path(os.environ.get("SAMPLES_PATH", "./data/samples")),
        reports_path=Path(os.environ.get("REPORTS_PATH", "./data/reports")),
        retrieve_k=int(os.environ.get("RETRIEVE_K", "5")),
        yfinance_default_symbol=os.environ.get("YFINANCE_DEFAULT_SYMBOL", "BZ=F"),
        yfinance_wti_symbol=os.environ.get("YFINANCE_WTI_SYMBOL", "CL=F"),
        embedding_model=os.environ.get("EMBEDDING_MODEL", "intfloat/multilingual-e5-base"),
    )
