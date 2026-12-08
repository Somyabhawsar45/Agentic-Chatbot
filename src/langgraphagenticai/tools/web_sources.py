"""
Which web results the agent gets to read.

Social and user-posted pages (Instagram, Facebook, TikTok, Quora, ...) often repeat rumours or
wrong numbers, and the agent used to cite them for facts. They are excluded at the search API
and filtered again here, results are ordered by relevance, and no single site fills the list,
so the agent can compare at least two independent sources.
"""
from urllib.parse import urlparse

# Sites that are mostly user posts: fine for opinions, poor for facts.
LOW_QUALITY_DOMAINS = (
    "instagram.com", "facebook.com", "fb.com", "tiktok.com", "pinterest.com", "x.com", "twitter.com",
    "threads.net", "quora.com", "reddit.com", "youtube.com", "snapchat.com", "tumblr.com",
    "linkedin.com", "medium.com", "scribd.com", "slideshare.net", "answers.com",
    # stock-photo sites: captions, not reporting
    "gettyimages.com", "gettyimages.in", "shutterstock.com", "alamy.com", "istockphoto.com",
    # betting sites: odds and previews, not results
    "bettingpro.com.au", "oddschecker.com", "bet365.com", "betway.com", "sportsbet.com.au",
    "draftkings.com", "fanduel.com", "1xbet.com", "dafabet.com", "dafanews.com",
    # shops: product listings (an F1 race "source" was a Walmart toy car), not facts
    "amazon.com", "amazon.in", "amazon.co.uk", "walmart.com", "ebay.com", "etsy.com", "target.com",
    "flipkart.com", "aliexpress.com", "alibaba.com", "temu.com", "bestbuy.com", "simon.com",
)

# Shop front subdomains (shop.example.com) and domain endings that are mostly spam or ad pages.
SHOP_SUBDOMAINS = ("shop.", "store.")
SPAM_ENDINGS = (".vip", ".top", ".xyz", ".click", ".buzz", ".loan", ".win")

MAX_RESULTS = 4          # enough to cross-check, small enough to keep answers fast
MAX_PER_SITE = 2         # one site can't be "both sources"
MAX_CONTENT_CHARS = 600  # each snippet; keeps the prompt (and the answer time) small


def domain_of(url: str) -> str:
    """'https://www.bbc.co.uk/sport/x' -> 'bbc.co.uk'."""
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_low_quality(url: str) -> bool:
    host = domain_of(url)
    return (any(host == d or host.endswith("." + d) for d in LOW_QUALITY_DOMAINS)
            or host.startswith(SHOP_SUBDOMAINS) or host.endswith(SPAM_ENDINGS))


def clean_results(response: dict, limit: int = MAX_RESULTS) -> dict:
    """
    Tavily's response with low-quality sites removed, the most relevant first, at most
    MAX_PER_SITE results per site, shortened snippets and a `site` field for each result.
    """
    if not isinstance(response, dict):
        return response
    results = [r for r in response.get("results") or [] if r.get("url") and not is_low_quality(r["url"])]
    results.sort(key=lambda r: r.get("score") or 0, reverse=True)
    kept: list = []
    per_site: dict[str, int] = {}
    for r in results:
        site = domain_of(r["url"])
        if per_site.get(site, 0) >= MAX_PER_SITE:
            continue
        per_site[site] = per_site.get(site, 0) + 1
        kept.append({
            "title": r.get("title", ""),
            "url": r["url"],
            "site": site,
            "content": (r.get("content") or "")[:MAX_CONTENT_CHARS],
            **({"published_date": r["published_date"]} if r.get("published_date") else {}),
        })
        if len(kept) >= limit:
            break
    cleaned = {k: v for k, v in response.items() if k not in ("results", "images", "response_time", "request_id")}
    cleaned["results"] = kept
    cleaned["independent_sites"] = len(per_site)
    return cleaned
