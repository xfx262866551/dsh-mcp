"""Optional local prices. No network calls or defaults for missing usage."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import re

from .discovery import local
from .policy import Denied, _unique, scrub


@dataclass(frozen=True)
class Rates:
    currency: str
    prices: dict

    def quote(self, key, inputs, outputs):
        if key not in self.prices or any(type(v) is not int or not 0 <= v <= 10**12
                                         for v in (inputs, outputs)):
            return None
        a,b = self.prices[key]
        return (a*inputs+b*outputs)/1_000_000


def load(home):
    path = home/"mcp-prices.json"
    try:
        if not local(path):
            raise ValueError
        if not path.exists():
            return Rates("",{})
        if path.stat().st_size > 262144:
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8-sig"),object_pairs_hook=_unique,
                          parse_float=Decimal)
        if (set(data)!={"currency","models"} or not re.fullmatch("[A-Z]{3}",data["currency"])
                or not isinstance(data["models"],list)):
            raise ValueError
        prices = {}
        for row in data["models"]:
            if set(row)!={"provider","model","input_per_million","output_per_million"}:
                raise ValueError
            key = (row["provider"],row["model"])
            if any(not isinstance(k,str) or not k.strip() or scrub(k)!=k for k in key) or key in prices:
                raise ValueError
            pair = []
            for field in ("input_per_million","output_per_million"):
                raw = row[field]
                if not re.fullmatch(r"\d{1,8}(\.\d{1,8})?",str(raw)):
                    raise ValueError
                pair.append(Decimal(raw))
            prices[key] = tuple(pair)
        return Rates(data["currency"],prices)
    except (ValueError,KeyError,TypeError,InvalidOperation,RuntimeError,OSError):
        raise Denied("Invalid local mcp-prices.json. Check currency, unique models and rates.") from None


def rank(pool,primary,rates,inputs,outputs):
    """Compare within the selected provider. Never force a cross-provider price switch."""
    def cost(row):
        return rates.quote((row["provider"],row["model"]),inputs,outputs)
    same = [c for c in pool if c["provider"]==primary["provider"]]
    if not same or cost(primary) is None:
        return [primary], "missing_base_price" if cost(primary) is None else "no_healthy_alternative"
    known = [c for c in same if cost(c) is not None]
    if not known:
        return [primary], "no_priced_alternative"
    return sorted(known,key=cost),"lowest_estimated_cost"


def amount(rate, candidate, result):
    usage = result.get("usage") or {}
    if (result.get("usage_incomplete") or any(usage.get(k) for k in
            ("cacheReadTokens","cacheWriteTokens","reasoningTokens"))):
        return None
    a,b = usage.get("inputTokens"),usage.get("outputTokens")
    price = rate.quote((candidate["provider"],candidate["model"]),a,b)
    if price is None or (usage.get("totalTokens") is not None and usage["totalTokens"]!=a+b):
        return None
    return format(price,"f")


def summary(rates, attempts):
    amounts = [a.get("estimated_cost") for a in attempts]
    complete = bool(amounts) and None not in amounts
    return dict(currency=rates.currency or None, priced_attempts=sum(v is not None for v in amounts),
                estimated_cost=format(sum(Decimal(v) for v in amounts),"f") if complete else None)

