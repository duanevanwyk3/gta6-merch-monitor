#!/usr/bin/env python3
"""
GTA VI Merch Drop Monitor — checks the official Rockstar Store (store.rockstargames.com)

One run = one full check:
  1. reads the Grand Theft Auto VI Collection page and collects every product
  2. opens every product page (a few at a time) and reads stock, overall and per size
  3. compares with the last check, writes docs/status.json (the website reads it)
  4. sends alerts for NEW products and RESTOCKS (ntfy phone push and/or Discord)

Used by .github/workflows/monitor.yml, but also works on your own PC:
    pip install playwright && python -m playwright install chromium
    python checker.py

Alert settings come from environment variables:
    NTFY_TOPIC        your ntfy.sh topic name (phone push via the free ntfy app)
    DISCORD_WEBHOOK   a Discord channel webhook URL
    SITE_URL          optional, link to your status website, added to alerts
"""

import asyncio
import json
import os
import random
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    from playwright.async_api import async_playwright
except ImportError:
    sys.exit("Playwright missing: pip install playwright && python -m playwright install chromium")

BASE = os.getenv("STORE_BASE", "https://store.rockstargames.com")
COLLECTIONS = os.getenv("COLLECTIONS", f"{BASE}/grand-theft-auto-vi-collection").split()
STATUS_FILE = Path(os.getenv("STATUS_FILE", Path(__file__).parent / "docs" / "status.json"))
PARALLEL = int(os.getenv("PARALLEL_PAGES", "4"))
MAX_EVENTS = 100
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

COLLECT_LINKS_JS = """
() => {
  const out = {};
  for (const a of document.querySelectorAll('a[href*="/merchandise/"]')) {
    const url = new URL(a.getAttribute('href'), location.origin);
    const path = url.pathname.replace(/\\/$/, '');
    if (path.split('/').filter(Boolean).length !== 2) continue;
    const name = (a.innerText || a.getAttribute('aria-label') || '').trim().split('\\n')[0];
    if (!out[path] || (name && name.length > (out[path] || '').length)) out[path] = name;
  }
  return out;
}
"""

READ_PRODUCT_JS = """
() => {
  const main = document.querySelector('main') || document.body;
  const txt = el => (el && el.innerText || '').trim();
  const OOS = /out of stock|sold out|unavailable/i;

  const title = txt(main.querySelector('h1, h3'));
  const price = txt([...main.querySelectorAll('h5, h4, [class*="price" i]')]
                    .find(e => /[$£€]\\s?\\d/.test(txt(e))));
  const img = main.querySelector('img[src*="ctfassets"], img');
  const image = img ? img.currentSrc || img.src : '';

  const badges = [...main.querySelectorAll('span, div, p')]
    .filter(e => e.children.length === 0 && !e.closest('button') && txt(e).length < 25)
    .map(txt);
  const oosBadge = badges.some(b => OOS.test(b));
  const preorder = badges.some(b => /pre-?order/i.test(b));
  const isNew = badges.some(b => /^new$/i.test(b));

  const sizes = [];
  for (const g of main.querySelectorAll('[role="group"]')) {
    const label = (g.getAttribute('aria-label') || '') + (g.getAttribute('aria-roledescription') || '');
    if (/carousel|image/i.test(label)) continue;
    for (const b of g.querySelectorAll('button')) {
      const full = txt(b);
      if (!full) continue;
      const first = [...b.children].map(txt).find(Boolean) || full.split('\\n')[0];
      const size = first.replace(/out of stock|sold out|unavailable/ig, '').trim() || first;
      const out = OOS.test(full) || b.disabled || b.getAttribute('aria-disabled') === 'true';
      sizes.push({ size, in_stock: !out });
    }
  }

  const buttons = [...main.querySelectorAll('button')];
  const cart = buttons.find(b => /add to cart|pre-?order/i.test(txt(b)));
  const cartEnabled = !!cart && !cart.disabled && cart.getAttribute('aria-disabled') !== 'true';

  let in_stock;
  if (sizes.length) in_stock = sizes.some(s => s.in_stock);
  else if (cart)    in_stock = !oosBadge && cartEnabled;
  else              in_stock = !oosBadge;

  return { title, price, image, in_stock, preorder, is_new: isNew, sizes };
}
"""


def iso_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


async def collect_products(page):
    products = {}
    for url in COLLECTIONS:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.wait_for_selector('a[href*="/merchandise/"]', timeout=30000)
        except Exception:
            log(f"WARNING: no product links on {url}")
            continue
        last, found = -1, {}
        for _ in range(30):  # scroll until no more products load
            found = await page.evaluate(COLLECT_LINKS_JS)
            if len(found) == last:
                break
            last = len(found)
            await page.mouse.wheel(0, 4000)
            await page.wait_for_timeout(700)
        for path, name in found.items():
            products.setdefault(BASE + path, name)
    return products


async def read_product(context, sem, url):
    async with sem:
        page = await context.new_page()
        try:
            for attempt in range(2):
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    await page.wait_for_selector("main h1, main h3", timeout=25000)
                    await page.wait_for_timeout(1200)
                    return url, await page.evaluate(READ_PRODUCT_JS)
                except Exception as e:
                    if attempt:
                        return url, {"error": str(e).splitlines()[0]}
                    await asyncio.sleep(3)
        finally:
            await page.close()
            await asyncio.sleep(random.uniform(0.3, 1.0))


def notify(title, body):
    site = os.getenv("SITE_URL")
    if site:
        body += f"\n\nStatus page: {site}"
    hook, topic = os.getenv("DISCORD_WEBHOOK"), os.getenv("NTFY_TOPIC")
    if hook:
        try:
            req = urllib.request.Request(hook, data=json.dumps({"content": f"**{title}**\n{body}"[:1990]}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "gta6-merch-monitor"})
            urllib.request.urlopen(req, timeout=15)
        except Exception as e:
            log(f"Discord alert failed: {e}")
    if topic:
        try:
            req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode(),
                                         headers={"Title": title.encode("ascii", "ignore").decode(),
                                                  "Priority": "high", "Tags": "shopping_cart"})
            urllib.request.urlopen(req, timeout=15)
        except Exception as e:
            log(f"ntfy alert failed: {e}")


async def main():
    status = {}
    if STATUS_FILE.exists():
        try:
            status = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            status = {}
    old = {p["url"]: p for p in status.get("products", [])}
    events = status.get("events", [])
    first_run = not old
    checked_at = iso_now()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        context = await browser.new_context(user_agent=USER_AGENT, locale="en-US")
        links = await collect_products(await context.new_page())
        if not links:
            status.update(last_checked=checked_at, last_error="No products found — the store may be blocking, down, or changed its layout.")
            STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATUS_FILE.write_text(json.dumps(status, indent=1, ensure_ascii=False), encoding="utf-8")
            log(status["last_error"])
            await browser.close()
            return 1
        log(f"Found {len(links)} products, checking stock ({PARALLEL} at a time)...")
        sem = asyncio.Semaphore(PARALLEL)
        results = await asyncio.gather(*(read_product(context, sem, u) for u in links))
        await browser.close()

    products, errors, alerts = [], 0, []
    for url, info in results:
        prev = old.get(url)
        if "error" in info:
            errors += 1
            log(f"  could not read {url}: {info['error']}")
            if prev:
                products.append(prev)  # keep last known state, no false alerts
            continue
        p = {
            "url": url,
            "title": info["title"] or links[url] or url.rsplit("/", 1)[-1],
            "price": info["price"], "image": info["image"],
            "in_stock": info["in_stock"], "preorder": info["preorder"], "is_new": info["is_new"],
            "sizes": info["sizes"],
            "first_seen": prev["first_seen"] if prev else checked_at,
            "last_change": prev["last_change"] if prev else checked_at,
        }
        label = f"{p['title']} ({p['price']})" if p["price"] else p["title"]
        ev = None
        if not prev:
            if not first_run:
                ev = ("new", f"🆕 NEW: {label} — {'IN STOCK' if p['in_stock'] else 'sold out'}")
        elif p["in_stock"] and not prev["in_stock"]:
            avail = ", ".join(s["size"] for s in p["sizes"] if s["in_stock"])
            ev = ("restock", f"✅ RESTOCK: {label}" + (f" — sizes: {avail}" if avail else ""))
        elif p["in_stock"]:
            had = {s["size"] for s in prev.get("sizes", []) if s["in_stock"]}
            newly = [s["size"] for s in p["sizes"] if s["in_stock"] and s["size"] not in had]
            if newly:
                ev = ("restock", f"📏 SIZE RESTOCK: {label} — now: {', '.join(newly)}")
        if prev and prev["in_stock"] and not p["in_stock"]:
            ev = ("soldout", f"❌ Sold out: {label}")
        elif prev and prev.get("price") and p["price"] and prev["price"] != p["price"]:
            ev = ev or ("price", f"💲 Price change: {p['title']} {prev['price']} → {p['price']}")
        if ev:
            p["last_change"] = checked_at
            events.insert(0, {"time": checked_at, "type": ev[0], "text": ev[1], "url": url})
            if ev[0] in ("new", "restock"):
                alerts.append(f"{ev[1]}\n{url}")
        products.append(p)

    if not errors:
        for url, prev in old.items():
            if url not in links:
                events.insert(0, {"time": checked_at, "type": "removed", "text": f"Removed: {prev['title']}", "url": url})

    products.sort(key=lambda p: (not p["in_stock"], p["title"].lower()))
    status = {
        "store": COLLECTIONS[0],
        "last_checked": checked_at,
        "last_error": f"{errors} product page(s) could not be read this check." if errors else None,
        "interval_min": float(os.getenv("CHECK_INTERVAL_MIN", "10")),
        "products": products,
        "events": events[:MAX_EVENTS],
    }
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps(status, indent=1, ensure_ascii=False), encoding="utf-8")

    n_in = sum(p["in_stock"] for p in products)
    log(f"Done: {len(products)} products, {n_in} in stock, {errors} errors.")
    if first_run:
        log("First run: baseline saved. Alerts start from the next check.")
    if alerts:
        log("ALERT:\n" + "\n".join(alerts))
        notify(f"GTA VI merch: {len(alerts)} drop(s) on the Rockstar Store", "\n\n".join(alerts))
    return 0


if __name__ == "__main__":
    if "--test-alert" in sys.argv:
        notify("GTA VI merch monitor", "Test alert: notifications are working!")
        log("Test alert sent.")
        sys.exit(0)
    sys.exit(asyncio.run(main()))
