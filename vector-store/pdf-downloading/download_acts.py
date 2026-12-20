import argparse
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

API_BASE = "https://indiacode.gov.in/server/api"
MAX_RETRIES = 3
RETRY_DELAY = 2

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "_", name).strip()


def fetch_item_pdfs(item: dict, out_folder: str) -> list[dict]:
    session = requests.Session()
    session.headers.update(HEADERS)
    results = []
    item_name = item.get("name", "act")
    bundles_url = item.get("_links", {}).get("bundles", {}).get("href")
    if not bundles_url:
        return [{"status": "no_pdf_found", "name": item_name}]

    try:
        b_resp = session.get(bundles_url, timeout=30)
        b_resp.raise_for_status()
        bundles = b_resp.json().get("_embedded", {}).get("bundles", [])
        orig_bundles = [b for b in bundles if b.get("name") == "ORIGINAL"]
        if not orig_bundles:
            return [{"status": "no_pdf_found", "name": item_name}]

        bs_url = orig_bundles[0]["_links"]["bitstreams"]["href"]
        bs_resp = session.get(bs_url, timeout=30)
        bs_resp.raise_for_status()
        bitstreams = bs_resp.json().get("_embedded", {}).get("bitstreams", [])
        pdf_streams = [
            bs
            for bs in bitstreams
            if bs.get("name", "").lower().endswith(".pdf")
            and "userguide" not in bs.get("name", "").lower()
        ]
        if not pdf_streams:
            return [{"status": "no_pdf_found", "name": item_name}]

        for bs in pdf_streams:
            content_url = bs["_links"]["content"]["href"]
            filename = sanitize_filename(bs["name"])
            filepath = os.path.join(out_folder, filename)
            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                results.append({"status": "skipped", "filename": filename})
                continue

            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    pdf_resp = session.get(content_url, timeout=60)
                    pdf_resp.raise_for_status()
                    with open(filepath, "wb") as f:
                        f.write(pdf_resp.content)
                    print(f"Downloaded: {filename} ({item_name[:60]})")
                    results.append({"status": "success", "filename": filename})
                    break
                except requests.exceptions.RequestException as e:
                    if attempt < MAX_RETRIES:
                        time.sleep(RETRY_DELAY)
                    else:
                        results.append({"status": "error", "filename": filename, "error": str(e)})
        return results
    except Exception as e:
        return [{"status": "error", "name": item_name, "error": str(e)}]


def collect_items(limit: int, query: str, scope: str = "", page_size: int = 50) -> list[dict]:
    session = requests.Session()
    session.headers.update(HEADERS)
    items = []
    page = 0

    while True:
        params = {
            "dsoType": "item",
            "size": page_size if limit <= 0 else min(page_size, limit - len(items)),
            "page": page,
        }
        if query:
            params["query"] = query
        if scope:
            params["scope"] = scope

        resp = session.get(f"{API_BASE}/discover/search/objects", params=params, timeout=30)
        resp.raise_for_status()
        sr = resp.json().get("_embedded", {}).get("searchResult", {})
        objs = sr.get("_embedded", {}).get("objects", [])
        if not objs:
            break

        for obj in objs:
            idx_obj = obj.get("_embedded", {}).get("indexableObject")
            if idx_obj:
                items.append(idx_obj)
                if 0 < limit <= len(items):
                    return items

        total_pages = sr.get("page", {}).get("totalPages", 1)
        page += 1
        if page >= total_pages:
            break

    return items


def main():
    parser = argparse.ArgumentParser(description="Download Indian Law Acts PDFs via India Code DSpace API")
    parser.add_argument("--out-dir", default="acts_pdf")
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--limit", type=int, default=0, help="0 = download all")
    parser.add_argument("--query", default="Act", help="Search query filter (e.g. 'Act' or '')")
    parser.add_argument("--scope", default="", help="DSpace collection/community UUID to scope search")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    items = collect_items(limit=args.limit, query=args.query, scope=args.scope)
    print(f"Collected {len(items)} items. Downloading PDFs with {args.workers} workers...")

    start = time.time()
    counts = {"success": 0, "skipped": 0, "no_pdf_found": 0, "error": 0}
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(fetch_item_pdfs, item, args.out_dir) for item in items]
        for future in as_completed(futures):
            for r in future.result():
                status = r["status"]
                counts[status] = counts.get(status, 0) + 1

    print(f"Finished in {time.time() - start:.2f}s | Summary: {counts}")


if __name__ == "__main__":
    main()
