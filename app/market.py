import asyncio
import json
from datetime import datetime, timezone
import math
import time
import httpx
import websockets
from .config import CONFIG, IST
from .models import MarketState, OptionQuote


class IndstocksClient:
    def __init__(self):
        self.base_url = CONFIG.base_url.rstrip("/")
        self.headers = {"Authorization": CONFIG.access_token}
        self.http = httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=8.0)

    async def close(self):
        await self.http.aclose()

    async def option_chain(self, expiry: str) -> dict:
        params = {"exchange":"NSE", "segment":"INDEX", "underlying-scrip":CONFIG.nifty_underlying_id,
                  "expiry":expiry, "strike_count":CONFIG.strike_count}
        r = await self.http.get("/market/option-chain", params=params)
        r.raise_for_status()
        payload = r.json()
        if payload.get("status") != "success":
            raise RuntimeError(payload)
        return payload["data"]

    async def historical_candles(self, interval: str, scrip_codes: list[str],
                                 start_time_ms: int, end_time_ms: int) -> dict:
        """Fetch documented historical OHLCV candles for up to five instruments."""
        allowed = {"1minute", "2minute", "3minute", "4minute", "5minute", "10minute",
                   "15minute", "30minute", "60minute", "120minute", "180minute", "240minute",
                   "1day", "1week", "1month"}
        if interval not in allowed:
            raise ValueError("unsupported historical candle interval")
        codes = [str(code).strip() for code in scrip_codes if str(code).strip()]
        if not codes or len(codes) > 5 or len(set(codes)) != len(codes):
            raise ValueError("historical candles require 1-5 unique scrip codes")
        if (not isinstance(start_time_ms, int) or not isinstance(end_time_ms, int)
                or start_time_ms <= 0 or end_time_ms <= start_time_ms):
            raise ValueError("historical candle window must be positive and increasing")
        request_params = {
            "scrip-codes": ",".join(codes),
            "start_time": start_time_ms,
            "end_time": end_time_ms,
        }
        endpoint = f"/market/historical/{interval}"
        response = await self.http.get(endpoint, params=request_params)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise RuntimeError("historical candle response did not report success=true")
        if not isinstance(payload.get("data"), dict):
            raise RuntimeError("historical candle response data is malformed")
        # Attach bounded request metadata for safe diagnostics. parse_candles
        # ignores this private key; no token, headers, or raw market values are
        # copied into it.
        payload["_request_diagnostics"] = {
            "endpoint": endpoint,
            "interval": interval,
            "scrip_codes": request_params["scrip-codes"],
            "start_time_ms": start_time_ms,
            "end_time_ms": end_time_ms,
            "http_status": getattr(response, "status_code", None),
        }
        return payload


    async def live_quote(self, security_id: str) -> dict:
        """Fetch a fresh full quote for an open position.

        Open-position monitoring must not depend on the option-chain snapshot.
        The provider documents /market/quotes/full as a real-time quote endpoint
        and its payload includes live_price and market_depth.
        """
        sid = str(security_id or "")
        if not sid:
            return {}
        params = {"scrip-codes": f"NFO_{sid}"}
        last_error = None
        for attempt in range(2):
            request_started = time.monotonic()
            try:
                r = await self.http.get("/market/quotes/full", params=params)
                r.raise_for_status()
                payload = r.json()
                if payload.get("status") != "success":
                    raise RuntimeError(f"quote status={payload.get('status')!r}")
                quote = _extract_live_quote(payload, sid)
                if quote.get("ltp", 0.0) > 0:
                    response_latency = time.monotonic() - request_started
                    if response_latency > CONFIG.stale_seconds:
                        raise RuntimeError(
                            f"quote response latency {response_latency:.3f}s exceeded "
                            f"stale threshold {CONFIG.stale_seconds:.3f}s"
                        )
                    quote["source"] = "full_quote"
                    quote["received_at"] = datetime.now(timezone.utc).isoformat()
                    quote["response_latency_seconds"] = response_latency
                    quote["freshness_basis"] = "request_round_trip_time_only"
                    return quote
                raise RuntimeError("full quote returned no live_price")
            except Exception as exc:
                last_error = exc
                if attempt == 0:
                    await asyncio.sleep(0.12)
        raise RuntimeError(f"live quote unavailable: {last_error}")

    async def market_depth(self, security_ids: list[str]) -> dict:
        """Return verified provider depth without ever fabricating levels.

        Transport order:
          1. documented 5-level /market/quotes/mkt endpoint (with one retry)
          2. documented /market/quotes/full endpoint (with one retry)
          3. WebSocket quote snapshot as an opportunistic provider fallback

        A successful HTTP envelope is not treated as usable depth unless the
        response actually contains depth levels for the requested instrument.
        A transient/provider error on the first endpoint does not prevent the
        independent full-quote fallback from being attempted.
        """
        codes = [f"NFO_{sid}" for sid in security_ids if sid]
        if not codes:
            return {}
        params = {"scrip-codes": ",".join(codes)}

        last_payload = {}
        for attempt in range(2):
            try:
                r = await self.http.get("/market/quotes/mkt", params=params)
                r.raise_for_status()
                payload = r.json()
                last_payload = payload
                if payload.get("status") == "success" and extract_market_depth(payload, str(security_ids[0])):
                    return payload
            except Exception:
                # Retry the documented endpoint once, then continue to the
                # independent fallback rather than failing the whole depth path.
                if attempt == 0:
                    await asyncio.sleep(0.12)

        full = await self.market_quote_fallback(security_ids)
        if extract_market_depth(full, str(security_ids[0])):
            return full

        ws = await self.websocket_quote_snapshot(security_ids)
        if extract_market_depth(ws, str(security_ids[0])):
            return ws

        # Preserve the most informative successful REST payload for diagnostics.
        return full if isinstance(full, dict) else last_payload

    async def market_quote_fallback(self, security_ids: list[str]) -> dict:
        codes = [f"NFO_{sid}" for sid in security_ids if sid]
        if not codes:
            return {}
        params = {"scrip-codes": ",".join(codes)}
        last_payload = {}
        for attempt in range(2):
            try:
                r = await self.http.get("/market/quotes/full", params=params)
                r.raise_for_status()
                payload = r.json()
                last_payload = payload
                if payload.get("status") == "success":
                    return payload
            except Exception:
                if attempt == 0:
                    await asyncio.sleep(0.12)
        return last_payload

    async def websocket_quote_snapshot(self, security_ids: list[str], timeout_seconds: float = 1.5) -> dict:
        """Read a short quote-mode snapshot without weakening the depth gate.

        INDstocks documents quote mode but does not publish its complete quote-mode
        response schema. The same hardened depth normalizer is therefore used against
        the complete message. If the stream carries no depth, this returns the raw
        message and the caller continues to WAIT rather than inventing levels.
        """
        instruments = [f"NFO:{sid}" for sid in security_ids if sid]
        if not instruments:
            return {}
        url = "wss://ws-prices.indstocks.com/api/v1/ws/prices"
        try:
            async with websockets.connect(
                url,
                additional_headers={"Authorization": CONFIG.access_token},
                ping_interval=20,
                ping_timeout=10,
                open_timeout=3,
            ) as ws:
                await ws.send(json.dumps({
                    "action": "subscribe",
                    "mode": "quote",
                    "instruments": instruments,
                }))
                loop = asyncio.get_running_loop()
                deadline = loop.time() + max(0.2, timeout_seconds)
                last_payload = {}
                while loop.time() < deadline:
                    remaining = max(0.05, deadline - loop.time())
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    except asyncio.TimeoutError:
                        break
                    try:
                        payload = decode_websocket_frame(raw)
                    except (TypeError, ValueError, UnicodeDecodeError):
                        continue
                    last_payload = payload
                    if extract_market_depth(payload, str(security_ids[0])):
                        return payload
                return last_payload
        except Exception:
            return {}

    async def contract_lot_size(self, expiry: str, strike: float, option_type: str, security_id: str | None = None) -> int:
        params = {"underlying":"NIFTY", "segment":"DERIVATIVE", "instrument_type":"OPTIDX",
                  "expiry":expiry, "option_type":option_type, "strike_from":strike, "strike_to":strike,
                  "page":1, "page_size":10}
        r = await self.http.get("/market/instruments/search", params=params)
        r.raise_for_status()
        payload = r.json()
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        instruments = data.get("instruments", []) if isinstance(data, dict) else []
        if not isinstance(instruments, list) or not instruments:
            raise RuntimeError("Selected option contract was not found in instruments search")

        matches = [
            row for row in instruments
            if isinstance(row, dict) and _instrument_matches(row, expiry, strike, option_type, security_id)
        ]
        if len(matches) != 1:
            raise RuntimeError(
                "Could not uniquely verify exact option contract "
                f"(expiry={expiry}, strike={strike}, type={option_type}); matches={len(matches)}"
            )
        lot_size = _num(matches[0], "lot_size", "lotSize")
        if not math.isfinite(lot_size) or lot_size <= 0 or not lot_size.is_integer():
            raise RuntimeError("Exact option contract returned an invalid lot size")
        return int(lot_size)

    async def place_order(self, txn_type: str, security_id: str, qty: int, price: float, remarks: str):
        payload = {"txn_type":txn_type,"exchange":"NSE","segment":"DERIVATIVE","product":"INTRADAY",
                   "order_type":"LIMIT","limit_price":round(price,2),"validity":"DAY","security_id":security_id,
                   "qty":qty,"algo_id":"99999","is_amo":False,"remarks":remarks[:100]}
        r = await self.http.post("/order", json=payload)
        r.raise_for_status()
        return r.json()

    async def cancel_order(self, order_id: str):
        r = await self.http.post("/order/cancel", json={"order_id":order_id,"segment":"DERIVATIVE"})
        r.raise_for_status()
        return r.json()

    async def order_book(self):
        r = await self.http.get("/order-book")
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("status") != "success" or not isinstance(payload.get("data"), list):
            raise RuntimeError("Broker order-book response did not match the documented success schema")
        return payload["data"]

    async def intraday_derivative_positions(self) -> list[dict]:
        """Fetch the documented derivative intraday position snapshot (read-only)."""
        r = await self.http.get(
            "/portfolio/positions",
            params={"segment": "derivative", "product": "intraday"},
        )
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise RuntimeError("Broker position response status was not success")
        positions = payload.get("data")
        if not isinstance(positions, list) or any(not isinstance(row, dict) for row in positions):
            raise RuntimeError("Broker position response did not match the documented positions schema")
        for row in positions:
            if "security_id" not in row or "net_qty" not in row:
                raise RuntimeError("Broker position row missing documented security_id/net_qty fields")
            try:
                qty = float(row["net_qty"])
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError("Broker position row has invalid net_qty") from exc
            if not math.isfinite(qty):
                raise RuntimeError("Broker position row has non-finite net_qty")
        return positions

    async def order_trades(self, order_id: str, segment: str = "DERIVATIVE") -> list[dict]:
        """Fetch documented fills for one broker order (GET-only)."""
        if not str(order_id or "").strip():
            raise ValueError("order_id is required")
        normalized_segment = str(segment).strip().upper()
        if normalized_segment not in {"EQUITY", "DERIVATIVE", "COMMODITY"}:
            raise ValueError("segment must be EQUITY, DERIVATIVE, or COMMODITY")
        # Reject local counters, exchange IDs, and malformed journal values
        # before making a broker request. Prefixes follow INDstocks docs.
        order_id_value = str(order_id).strip()
        allowed_prefixes = {
            "EQUITY": ("EQ-", "GTT-"),
            "DERIVATIVE": ("DRV-", "GTT-"),
            "COMMODITY": ("COM-", "GTT-"),
        }[normalized_segment]
        if not any(order_id_value.startswith(prefix) and len(order_id_value) > len(prefix)
                   for prefix in allowed_prefixes):
            raise ValueError(
                f"Invalid INDstocks {normalized_segment} order_id format; "
                f"expected prefix {', '.join(allowed_prefixes)}"
            )
        # httpx.AsyncClient.get() does not accept a JSON body; request() does.
        # Keep the provider's documented GET method and JSON payload unchanged.
        r = await self.http.request(
            "GET",
            "/order/trades",
            json={"order_id": order_id_value, "segment": normalized_segment},
        )
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise RuntimeError("Broker order-trades response status was not success")
        fills = payload.get("data")
        if not isinstance(fills, list) or any(not isinstance(fill, dict) for fill in fills):
            raise RuntimeError("Broker order-trades response did not match the documented fill schema")
        for fill in fills:
            if "quantity" not in fill or "price" not in fill:
                raise RuntimeError("Broker fill row missing documented quantity/price fields")
            try:
                quantity = int(fill["quantity"])
                price = float(fill["price"])
            except (TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError("Broker fill row has invalid quantity/price") from exc
            if quantity <= 0 or not math.isfinite(price) or price <= 0:
                raise RuntimeError("Broker fill row has non-positive or non-finite quantity/price")
        return fills

    async def stream(self, instruments: list[str]):
        url = "wss://ws-prices.indstocks.com/api/v1/ws/prices"
        async with websockets.connect(url, additional_headers={"Authorization":CONFIG.access_token}, ping_interval=20, ping_timeout=10) as ws:
            await ws.send(json.dumps({"action":"subscribe","mode":"quote","instruments":instruments}))
            async for raw in ws:
                yield decode_websocket_frame(raw)



def decode_websocket_frame(raw) -> dict:
    """Decode provider text/bytes frames, including one layer of JSON-string wrapping."""
    payload = raw
    for _ in range(2):
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8")
        if isinstance(payload, str):
            payload = json.loads(payload)
            continue
        break
    if not isinstance(payload, dict):
        raise ValueError("INDstocks WebSocket frame must decode to a JSON object")
    return payload


def _extract_live_quote(data: dict, security_id: str) -> dict:
    """Extract only the requested instrument's live quote from provider data."""
    sid = str(security_id)
    keys = [f"NFO_{sid}", f"NFO:{sid}", f"NFO-{sid}", sid]
    roots = [data]
    if isinstance(data.get("data"), (dict, list)):
        roots.append(data["data"])

    for root in roots:
        if not isinstance(root, dict):
            continue
        for key in keys:
            item = root.get(key)
            if isinstance(item, dict):
                ltp = _num(item, "live_price", "ltp", "last_price", "lastPrice")
                bid = _num(item, "top_bid_price", "bid_price", "bidPrice")
                ask = _num(item, "top_ask_price", "ask_price", "askPrice")
                if not math.isfinite(ltp) or ltp <= 0:
                    return {}
                if not math.isfinite(bid) or bid < 0 or not math.isfinite(ask) or ask < 0:
                    return {}
                if bid > 0 and ask > 0 and bid >= ask:
                    return {}
                return {"ltp": ltp, "bid": bid, "ask": ask}

    return {}

def _as_levels(value) -> list[dict]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        for key in ("depth", "levels", "items", "rows", "data"):
            child = value.get(key)
            if isinstance(child, list):
                return [item for item in child if isinstance(item, dict)]
    return []


def _pair_bid_ask_levels(buys, sells) -> dict:
    buys = _as_levels(buys)
    sells = _as_levels(sells)
    if not buys or not sells:
        return {}
    depth = []
    for i in range(min(5, len(buys), len(sells))):
        if isinstance(buys[i], dict) and isinstance(sells[i], dict):
            depth.append({"buy": buys[i], "sell": sells[i]})
    return {"market_depth": {"depth": depth}} if depth else {}


def _extract_market_depth_object(value, _seen=None) -> dict:
    """Find documented/common depth shapes without inventing missing levels."""
    if not isinstance(value, dict):
        return {}
    if _seen is None:
        _seen = set()
    marker = id(value)
    if marker in _seen:
        return {}
    _seen.add(marker)

    # Some INDstocks responses wrap the documented depth object one level
    # deeper, e.g. market_depth -> NFO_<security_id> -> depth. Check for a
    # direct depth/levels list before descending further so provider wrappers
    # are normalized without fabricating or weakening the 5-level gate.
    direct_levels = _as_levels(value.get("depth")) or _as_levels(value.get("levels"))
    if direct_levels:
        return {"market_depth": {"depth": direct_levels[:5]}}

    md = value.get("market_depth")
    if isinstance(md, dict):
        levels = _as_levels(md.get("depth")) or _as_levels(md.get("levels"))
        if levels:
            # INDstocks may expose the five levels as raw rows rather than
            # already-normalized buy/sell objects. Preserve them verbatim; the
            # microstructure layer will normalize the row fields.
            return {"market_depth": {"depth": levels[:5]}}
        paired = _pair_bid_ask_levels(md.get("buy") or md.get("bids") or md.get("bid"),
                                      md.get("sell") or md.get("asks") or md.get("ask"))
        if paired:
            return paired
        aggregate = md.get("aggregate")
        if isinstance(aggregate, dict):
            bid = aggregate.get("buy") or aggregate.get("bid") or aggregate.get("bids")
            ask = aggregate.get("sell") or aggregate.get("ask") or aggregate.get("asks")
            paired = _pair_bid_ask_levels(bid, ask)
            if paired:
                return paired

    paired = _pair_bid_ask_levels(value.get("buy") or value.get("bids") or value.get("bid"),
                                  value.get("sell") or value.get("asks") or value.get("ask"))
    if paired:
        return paired

    for child in value.values():
        if isinstance(child, dict):
            found = _extract_market_depth_object(child, _seen)
            if found:
                return found
        elif isinstance(child, list):
            for item in child:
                if isinstance(item, dict):
                    found = _extract_market_depth_object(item, _seen)
                    if found:
                        return found
    return {}


def extract_market_depth(data: dict, security_id: str) -> dict:
    """Normalize INDstocks depth wrappers without inventing depth."""
    if not isinstance(data, dict) or not security_id:
        return {}
    sid = str(security_id)
    keys = [f"NFO_{sid}", f"NFO:{sid}", f"NFO-{sid}", f"NSE_{sid}", f"NSE:{sid}", f"NSE-{sid}", sid]
    roots = [data]
    if isinstance(data.get("data"), (dict, list)):
        roots.append(data["data"])

    for root in roots:
        if isinstance(root, dict):
            for key in keys:
                value = root.get(key)
                if isinstance(value, dict):
                    found = _extract_market_depth_object(value)
                    if found:
                        return found

    for root in roots:
        items = root if isinstance(root, list) else None
        if isinstance(root, dict):
            for container_key in ("results", "quotes", "instruments", "items", "data"):
                candidate = root.get(container_key)
                if isinstance(candidate, list):
                    items = candidate
                    break
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                item_sid = str(item.get("security_id") or item.get("securityId") or
                               item.get("scrip_code") or item.get("scripCode") or
                               item.get("instrument_token") or item.get("instrumentToken") or
                               item.get("token") or "")
                if item_sid == sid:
                    found = _extract_market_depth_object(item)
                    if found:
                        return found

    return _extract_market_depth_object(data)


def _depth_shape(value, path="root", out=None, level=0) -> list[str]:
    """Return a bounded, value-free description of a provider payload shape."""
    if out is None:
        out = []
    if level > 4 or len(out) >= 40:
        return out
    if isinstance(value, dict):
        for key, child in list(value.items())[:20]:
            child_path = f"{path}.{key}"
            if isinstance(child, dict):
                out.append(f"{child_path}=object")
                _depth_shape(child, child_path, out, level + 1)
            elif isinstance(child, list):
                out.append(f"{child_path}=list[{len(child)}]")
                for i, item in enumerate(child[:5]):
                    if isinstance(item, dict):
                        item_path = f"{child_path}[{i}]"
                        out.append(f"{item_path}=object")
                        _depth_shape(item, item_path, out, level + 1)
            else:
                out.append(f"{child_path}={type(child).__name__}")
    elif isinstance(value, list):
        out.append(f"{path}=list[{len(value)}]")
    return out


def summarize_market_depth_payload(data: dict, security_id: str) -> str:
    sid = str(security_id)
    if not isinstance(data, dict):
        return f"response_type={type(data).__name__}"

    status = data.get("status")
    root = data.get("data") if isinstance(data.get("data"), dict) else data
    keys = list(root.keys())[:8] if isinstance(root, dict) else []
    matched = [k for k in keys if str(k) in {
        f"NFO_{sid}", f"NFO:{sid}", f"NSE_{sid}", f"NSE:{sid}", sid
    }]

    depth = extract_market_depth(data, sid)
    levels = depth.get("market_depth", {}).get("depth", []) if depth else []
    level_count = len(levels) if isinstance(levels, list) else 0
    shape = _depth_shape(root)
    # Shape logging is deliberately value-free: no prices, quantities, token,
    # or complete provider payload is written to the terminal.
    shape_text = ",".join(shape[:20])
    return (
        f"status={status!r} keys={keys!r} matched={matched!r} "
        f"depth_found={bool(depth)} depth_levels={level_count} shape=[{shape_text}]"
    )


def _num(raw: dict, *names: str) -> float:
    for name in names:
        if raw.get(name) is not None:
            try: return float(raw[name])
            except (TypeError, ValueError): pass
    return 0.0


def load_chain_into_state(state: MarketState, data: dict, timestamp: datetime | None = None):
    spot = _num(data, "underlying_ltp")
    state.expiry = data.get("expiry")
    timestamp = timestamp or datetime.now(IST)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=IST)
    state.set_spot(spot, timestamp)

    # Each option-chain response is a complete snapshot for the returned
    # strike window. Do not retain contracts omitted by the new window: doing
    # so lets an old quote survive after its strike rolls out of the response.
    state.options.clear()
    for strike_text, legs in data.get("strikes", {}).items():
        strike = float(strike_text)
        for option_type, raw in (("CE", legs.get("ce")), ("PE", legs.get("pe"))):
            if not raw: continue
            q = OptionQuote(
                strike, option_type, str(raw.get("security_id","")), str(raw.get("trading_symbol","")),
                _num(raw,"last_price"), _num(raw,"top_bid_price","bid_price"), _num(raw,"top_ask_price","ask_price"),
                _num(raw,"volume"), _num(raw,"oi"), _num(raw,"previous_oi"), _num(raw,"iv"),
                _num(raw.get("greeks", {}) if isinstance(raw.get("greeks"), dict) else raw,"delta"),
                _num(raw.get("greeks", {}) if isinstance(raw.get("greeks"), dict) else raw,"gamma"),
                _num(raw.get("greeks", {}) if isinstance(raw.get("greeks"), dict) else raw,"theta"),
                _num(raw.get("greeks", {}) if isinstance(raw.get("greeks"), dict) else raw,"vega"),
                int(_num(raw,"lot_size")) if _num(raw,"lot_size") > 0 else 1,
                timestamp)
            state.options[state.key(strike, option_type)] = q


def quote_source_consistency(q: OptionQuote, normalized_depth: dict,
                             max_diff_pct: float = 0.005) -> tuple[bool, str, dict]:
    """Require the chain top-of-book to agree with the selected contract's depth."""
    details = {
        "chain_bid": float(q.bid or 0.0),
        "chain_ask": float(q.ask or 0.0),
        "max_diff_pct": float(max_diff_pct),
    }
    if not isinstance(max_diff_pct, (int, float)) or not math.isfinite(max_diff_pct) or max_diff_pct <= 0:
        return False, "invalid quote-source consistency tolerance", details

    depth_root = normalized_depth.get("market_depth", {}) if isinstance(normalized_depth, dict) else {}
    levels = depth_root.get("depth", []) if isinstance(depth_root, dict) else []
    if not isinstance(levels, list) or len(levels) < 5:
        details["depth_levels"] = len(levels) if isinstance(levels, list) else 0
        return False, "five-level depth unavailable for quote comparison", details

    best = levels[0] if isinstance(levels[0], dict) else {}
    buy = best.get("buy", {}) if isinstance(best.get("buy"), dict) else {}
    sell = best.get("sell", {}) if isinstance(best.get("sell"), dict) else {}
    depth_bid = _num(buy, "price")
    depth_ask = _num(sell, "price")
    details.update({
        "depth_bid": depth_bid,
        "depth_ask": depth_ask,
        "depth_levels": len(levels),
    })

    chain_bid, chain_ask = details["chain_bid"], details["chain_ask"]
    if min(chain_bid, chain_ask, depth_bid, depth_ask) <= 0:
        return False, "missing positive bid/ask in chain or depth quote", details
    if chain_bid >= chain_ask or depth_bid >= depth_ask:
        return False, "crossed or locked top-of-book", details

    bid_diff_pct = abs(chain_bid - depth_bid) / max(chain_bid, depth_bid)
    ask_diff_pct = abs(chain_ask - depth_ask) / max(chain_ask, depth_ask)
    details.update({"bid_diff_pct": bid_diff_pct, "ask_diff_pct": ask_diff_pct})
    if bid_diff_pct > max_diff_pct or ask_diff_pct > max_diff_pct:
        return False, "chain/depth top-of-book mismatch", details
    return True, "chain/depth top-of-book consistent", details



def _normalized_expiry(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    # Keep the date component only when the provider returns an ISO timestamp.
    return text[:10] if len(text) >= 10 and text[4:5] == "-" else text


def _first_value(row: dict, *names: str):
    for name in names:
        if row.get(name) is not None and str(row[name]).strip() != "":
            return row[name]
    return None


def _instrument_matches(row: dict, expiry: str, strike: float, option_type: str, security_id: str | None = None) -> bool:
    """Require exact identity fields; missing identity is not a match."""
    row_expiry = _first_value(row, "expiry", "expiry_date", "expiryDate", "expiry_dt")
    row_strike = _first_value(row, "strike", "strike_price", "strikePrice", "strike_price_value")
    row_type = _first_value(row, "option_type", "optionType", "right", "instrument_option_type")
    if row_expiry is None or row_strike is None or row_type is None:
        return False
    try:
        parsed_strike = float(row_strike)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(parsed_strike) or abs(parsed_strike - float(strike)) > 1e-6:
        return False
    normalized_type = str(row_type).strip().upper()
    if normalized_type in {"CALL", "C"}:
        normalized_type = "CE"
    elif normalized_type in {"PUT", "P"}:
        normalized_type = "PE"
    if _normalized_expiry(row_expiry) != _normalized_expiry(expiry):
        return False
    if normalized_type != str(option_type).strip().upper():
        return False
    if security_id is not None:
        row_security_id = _first_value(row, "security_id", "securityId", "instrument_id")
        if row_security_id is None or str(row_security_id).strip() != str(security_id).strip():
            return False
    return True
