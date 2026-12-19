"""Read a product page's price from the shop's own analytics event.

Many shops publish no product markup at all, yet tell Google Analytics what the page
shows: ``gtag('event', 'view_item', {currency: "HUF", value: 5593, items: [...]})`` or
``dataLayer.push({event: "view_item", ecommerce: {...}})`` (older pages:
``ecommerce: {detail: {products: [...]}}``). These are JavaScript object literals, not
JSON, so they are converted before parsing; an object that holds code, not data, is
skipped.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

_GTAG_VIEW_ITEM = re.compile(r"""gtag\(\s*['"]event['"]\s*,\s*['"]view_item['"]\s*,\s*\{""")
_ECOMMERCE = re.compile(r"""['"]?ecommerce['"]?\s*:\s*\{""")
_VIEW_ITEM_EVENT = re.compile(r"""view_item['"]""")  # not view_item_list
_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
_MAX_OBJECT = 20_000  # characters; an analytics call is a few hundred


def js_object(text: str, start: int) -> Any | None:
    """Parse the JavaScript object literal that opens at ``text[start]`` ("{")."""
    out: list[str] = []
    depth = 0
    index = start
    end = min(len(text), start + _MAX_OBJECT)
    while index < end:
        char = text[index]
        if char in "\"'":
            close = index + 1
            chars: list[str] = []
            while close < end and text[close] != char:
                if text[close] == "\\" and close + 1 < end:
                    escaped = text[close + 1]
                    chars.append("'" if escaped == "'" else "\\" + escaped)
                    close += 2
                    continue
                chars.append('\\"' if text[close] == '"' else text[close])
                close += 1
            out.append('"' + "".join(chars) + '"')
            index = close + 1
            continue
        if char in "{[":
            depth += 1
            out.append(char)
        elif char in "}]":
            while out and not out[-1].strip():
                out.pop()
            if out and out[-1] == ",":
                out.pop()  # JavaScript allows a trailing comma, JSON does not
            out.append(char)
            depth -= 1
            if depth == 0:
                break
        elif char.isalpha() or char in "_$":
            word = _IDENTIFIER.match(text, index)
            assert word is not None
            index = word.end()
            after = index
            while after < end and text[after] in " \t\r\n":
                after += 1
            if after < end and text[after] == ":":
                out.append(json.dumps(word.group(0)))  # an unquoted key
            elif word.group(0) in {"true", "false", "null"}:
                out.append(word.group(0))
            else:
                return None  # a variable or a call: code, not data
            continue
        elif text.startswith("//", index):
            newline = text.find("\n", index)
            index = end if newline < 0 else newline
            continue
        else:
            out.append(char)
        index += 1
    try:
        return json.loads("".join(out))
    except ValueError:
        return None


def _amount(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        amount = Decimal(str(value).replace(" ", "").replace(" ", "").replace(",", "."))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount > 0 else None


def _ga4(params: dict[str, Any]) -> dict[str, Any] | None:
    items = params.get("items")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        return None  # several items: a list or a basket, not one product page
    item = items[0]
    listed = _amount(item.get("price"))
    value = _amount(params.get("value"))
    # Google asks for the discounted unit price in "price"; Budmil sends the old price
    # there and the paid price in "value". "value" is the paid price either way.
    price = value or listed
    if price is None:
        return None
    discount = _amount(item.get("discount"))
    original = price + discount if discount else (listed if listed and listed > price else None)
    return {
        "name": item.get("item_name"),
        "sku": item.get("item_id"),
        "brand": item.get("item_brand"),
        "category": item.get("item_category"),
        "price": price,
        "original_price": original,
        "currency": params.get("currency") or item.get("currency"),
    }


def _universal(ecommerce: dict[str, Any]) -> dict[str, Any] | None:
    detail = ecommerce.get("detail")
    products = detail.get("products") if isinstance(detail, dict) else None
    if not isinstance(products, list) or len(products) != 1 or not isinstance(products[0], dict):
        return None
    product = products[0]
    price = _amount(product.get("price"))
    if price is None:
        return None
    return {
        "name": product.get("name"),
        "sku": product.get("id"),
        "brand": product.get("brand"),
        "category": product.get("category"),
        "price": price,
        "original_price": None,
        "currency": ecommerce.get("currencyCode"),
    }


def view_item(text: str) -> dict[str, Any] | None:
    """The one product a page's analytics event describes, or None.

    Keys: name, sku, brand, category, price and original_price (Decimal or None)
    and currency.
    """
    for match in _GTAG_VIEW_ITEM.finditer(text):
        params = js_object(text, match.end() - 1)
        found = _ga4(params) if isinstance(params, dict) else None
        if found:
            return found
    for match in _ECOMMERCE.finditer(text):
        ecommerce = js_object(text, match.end() - 1)
        if not isinstance(ecommerce, dict):
            continue
        before = text[max(0, match.start() - 300) : match.start()]
        if "items" in ecommerce and _VIEW_ITEM_EVENT.search(before):
            found = _ga4(ecommerce)
        else:
            found = _universal(ecommerce)
        if found:
            return found
    return None
