"""Cliente da API da CoinMarketCap."""
import logging
import time

import requests

import config

log = logging.getLogger("cmc")

BASE_URL = "https://pro-api.coinmarketcap.com"


class CMCError(Exception):
    pass


class CoinMarketCap:
    def __init__(self, api_key: str = config.CMC_API_KEY):
        if not api_key:
            raise CMCError("CMC_API_KEY não configurada no arquivo .env")
        self.session = requests.Session()
        self.session.headers.update({
            "X-CMC_PRO_API_KEY": api_key,
            "Accept": "application/json",
        })

    def _get(self, path: str, params: dict, retries: int = 3) -> dict:
        for attempt in range(1, retries + 1):
            try:
                r = self.session.get(BASE_URL + path, params=params, timeout=30)
                if r.status_code == 429:
                    wait = 30 * attempt
                    log.warning("Limite da CMC atingido, aguardando %ss", wait)
                    time.sleep(wait)
                    continue
                data = r.json()
                status = data.get("status", {})
                if status.get("error_code"):
                    raise CMCError(status.get("error_message", "erro desconhecido"))
                return data
            except (requests.RequestException, ValueError) as e:
                log.warning("Falha na CMC (tentativa %s): %s", attempt, e)
                time.sleep(5 * attempt)
        raise CMCError("Não foi possível falar com a CoinMarketCap")

    @staticmethod
    def _parse(c: dict) -> dict:
        q = c["quote"][config.CONVERT]
        tags = c.get("tags") or []
        if tags and isinstance(tags[0], dict):
            tags = [t.get("slug", "") for t in tags]
        return {
            "id": c["id"],
            "symbol": c["symbol"].upper(),
            "name": c["name"],
            "rank": c.get("cmc_rank"),
            "tags": tags,
            "price": q.get("price") or 0.0,
            "volume_24h": q.get("volume_24h") or 0.0,
            "volume_change_24h": q.get("volume_change_24h") or 0.0,
            "market_cap": q.get("market_cap") or 0.0,
            "pc_1h": q.get("percent_change_1h") or 0.0,
            "pc_24h": q.get("percent_change_24h") or 0.0,
            "pc_7d": q.get("percent_change_7d") or 0.0,
            "pc_30d": q.get("percent_change_30d") or 0.0,
            "pc_60d": q.get("percent_change_60d") or 0.0,
            "pc_90d": q.get("percent_change_90d") or 0.0,
        }

    def top_listings(self, limit: int = config.TOP_N) -> list[dict]:
        """Retorna as top N moedas por capitalização (1 crédito a cada 200 moedas)."""
        data = self._get("/v1/cryptocurrency/listings/latest", {
            "start": 1,
            "limit": limit,
            "convert": config.CONVERT,
            "sort": "market_cap",
        })
        return [self._parse(c) for c in data.get("data", [])]

    def quotes(self, symbols: list[str]) -> list[dict]:
        """Cotação de moedas específicas (usado para posições fora do top 200)."""
        if not symbols:
            return []
        data = self._get("/v2/cryptocurrency/quotes/latest", {
            "symbol": ",".join(sorted(set(s.upper() for s in symbols))),
            "convert": config.CONVERT,
        })
        out = []
        for _, items in (data.get("data") or {}).items():
            items = items if isinstance(items, list) else [items]
            if items:
                # se houver várias moedas com o mesmo símbolo, fica com a de maior ranking
                best = sorted(items, key=lambda x: x.get("cmc_rank") or 10**9)[0]
                out.append(self._parse(best))
        return out
