#!/usr/bin/env python3
"""
Simple DeFiLlama data collection script.

- Fetches protocols, chains, and yield pools from DeFiLlama
- Centralizes HTTP/retry logic in a client class
- Easy to extend later for DB storage (Postgres), scheduling, etc.
"""

import time
import logging
from typing import Any, Dict, List, Optional
import json
from pathlib import Path
from datetime import datetime

import requests

# ---------------- Config ----------------

BASE_URL = "https://api.llama.fi"
YIELDS_BASE_URL = "https://yields.llama.fi"

DEFAULT_TIMEOUT = 20
MAX_RETRIES = 3
RETRY_BACKOFF = 2.0  # seconds

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "Data"

PROTOCOLS_PATH = DATA_DIR / "protocols.json"
CHAINS_PATH = DATA_DIR / "chains.json"
POOLS_PATH = DATA_DIR / "yield_pools.json"

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
)
logger = logging.getLogger("defi_llama_scrape")


# -------- Protocol segment classification (infra / defi / other) --------

def infer_protocol_segment(category: Optional[str], name: Optional[str] = None) -> str:
    """Classify a protocol as 'infra', 'defi', or 'other'.

    This is a lightweight heuristic based primarily on DeFiLlama's
    `category` field, with a small name-based fallback.

    - "infra"  → chains, rollups, bridges, infrastructure, staking infra, etc.
    - "defi"   → lending, dexes, derivatives, stablecoins, yield, etc.
    - "other"  → NFT, gaming, misc.
    """
    cat = (category or "").lower()
    nm = (name or "").lower()

    infra_keywords = [
        "chain",        # Chain, Layer 1 Chain
        "rollup",
        "infrastructure",
        "bridge",
        "cross-chain",
        "cross chain",
        "liquid staking",
        "lsd",
        "oracle",
        "indexing",
        "rpc",
        "node",
        "data",
        "restaking",
    ]

    defi_keywords = [
        "lending",
        "dex", "dexes",
        "derivative",
        "perp", "perpetual",
        "stablecoin",
        "yield",
        "cdp",
        "farm",
        "amm",
        "options",
        "vault",
        "money market",
    ]

    def contains_any(s: str, keywords: List[str]) -> bool:
        return any(k in s for k in keywords)

    # Primary decision based on category
    if contains_any(cat, infra_keywords):
        return "infra"
    if contains_any(cat, defi_keywords):
        return "defi"

    # Fallback on name if category is vague or missing
    if contains_any(nm, infra_keywords):
        return "infra"
    if contains_any(nm, defi_keywords):
        return "defi"

    return "other"


# ---------------- Client ----------------

class DeFiLlamaClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        yields_base_url: str = YIELDS_BASE_URL,
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = MAX_RETRIES,
    ):
        self.base_url = base_url
        self.yields_base_url = yields_base_url
        self.timeout = timeout
        self.max_retries = max_retries

    def _request(self, method: str, url: str, **kwargs) -> Any:
        """
        Basic retry logic around requests.
        """
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = requests.request(
                    method,
                    url,
                    timeout=self.timeout,
                    **kwargs,
                )
                resp.raise_for_status()
                return resp.json()
            except Exception as e:
                if attempt == self.max_retries:
                    logger.error(f"Request failed after {attempt} attempts: {url} ({e})")
                    raise
                wait = RETRY_BACKOFF * attempt
                logger.warning(f"Request error ({e}) on {url}, retrying in {wait:.1f}s...")
                time.sleep(wait)

    # -------- Protocols --------

    def get_protocols(self) -> List[Dict[str, Any]]:
        """
        Returns the list of all DeFi protocols.
        Endpoint: GET /protocols
        """
        url = f"{self.base_url}/protocols"
        return self._request("GET", url)

    def get_protocol(self, slug: str) -> Dict[str, Any]:
        """
        Returns details for a single protocol by slug.
        Endpoint: GET /protocol/{slug}
        """
        url = f"{self.base_url}/protocol/{slug}"
        return self._request("GET", url)

    def get_protocol_tvl_history(self, slug: str) -> List[Dict[str, Any]]:
        """
        Returns historical TVL for a protocol.
        Endpoint: GET /tvl/{slug}
        """
        url = f"{self.base_url}/tvl/{slug}"
        return self._request("GET", url)

    # -------- Chains --------

    def get_chains(self) -> List[Dict[str, Any]]:
        """
        Returns TVL data for chains.
        Endpoint: GET /chains
        """
        url = f"{self.base_url}/chains"
        return self._request("GET", url)

    # -------- Yields --------

    def get_yield_pools(self) -> Dict[str, Any]:
        """
        Returns all yield pools.
        Endpoint: GET https://yields.llama.fi/pools
        Response shape: {"data": [ ... ]}
        """
        url = f"{self.yields_base_url}/pools"
        return self._request("GET", url)

    def get_yield_pool_history(self, pool_id: str) -> Dict[str, Any]:
        """
        Returns historical APY/TVL for a specific pool.
        Endpoint: GET https://yields.llama.fi/pool/{id}
        """
        url = f"{self.yields_base_url}/pool/{pool_id}"
        return self._request("GET", url)


# ---------------- Normalization helpers ----------------

def normalize_protocol(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": raw.get("name"),
        "slug": raw.get("slug"),
        "symbol": raw.get("symbol"),
        "category": raw.get("category"),
        "chain": raw.get("chain"),
        "tvl_usd": raw.get("tvl"),
        "url": raw.get("url"),
        "listed_at": raw.get("listedAt"),
        "change_1d": raw.get("change_1d"),
        "change_7d": raw.get("change_7d"),
        "change_1m": raw.get("change_1m"),
        # New: high-level segment for analytics (infra vs defi vs other)
        "segment": infer_protocol_segment(raw.get("category"), raw.get("name")),
    }


def normalize_chain(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": raw.get("name"),
        "tvl_usd": raw.get("tvl"),
        "token_symbol": raw.get("tokenSymbol"),
        "gecko_id": raw.get("gecko_id"),
    }


def normalize_yield_pool(raw: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize yield pool data into a simpler form.

    The raw structure is like:
    {
      "pool": "0x..",
      "project": "Aave V2",
      "symbol": "USDC",
      "chain": "Ethereum",
      "tvlUsd": 12345.67,
      "apy": 3.45,
      ...
    }
    """
    return {
        "id": raw.get("pool"),
        "project": raw.get("project"),
        "symbol": raw.get("symbol"),
        "chain": raw.get("chain"),
        "tvl_usd": raw.get("tvlUsd"),
        "apy": raw.get("apy"),
        "apy_base": raw.get("apyBase"),
        "apy_reward": raw.get("apyReward"),
        "il_risk": raw.get("ilRisk"),
        "exposure": raw.get("exposure"),
        "reward_tokens": raw.get("rewardTokens"),
        "pool_meta": raw.get("poolMeta"),
        "url": raw.get("url"),
    }


# ---------------- I/O helpers ----------------

def save_json(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    logger.info(f"Saved JSON → {path}")


# ---------------- Main run ----------------

def main():
    client = DeFiLlamaClient()

    # Protocols
    logger.info("Fetching protocols from DeFiLlama...")
    raw_protocols = client.get_protocols()
    logger.info(f"Fetched {len(raw_protocols)} raw protocols")

    protocols = [normalize_protocol(p) for p in raw_protocols]
    save_json(PROTOCOLS_PATH, protocols)

    # Chains
    logger.info("Fetching chains from DeFiLlama...")
    raw_chains = client.get_chains()
    logger.info(f"Fetched {len(raw_chains)} raw chains")

    chains = [normalize_chain(c) for c in raw_chains]
    save_json(CHAINS_PATH, chains)

    # Yield pools
    logger.info("Fetching yield pools from DeFiLlama...")
    raw_pools = client.get_yield_pools()
    pools_data = raw_pools.get("data", []) if isinstance(raw_pools, dict) else []
    logger.info(f"Fetched {len(pools_data)} raw yield pools")

    pools = [normalize_yield_pool(p) for p in pools_data]
    save_json(POOLS_PATH, pools)

    logger.info("DeFiLlama snapshot complete.")


if __name__ == "__main__":
    main()

