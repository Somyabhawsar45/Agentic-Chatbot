"""Web Search reads good sources: no social sites, most relevant first, no single site twice over."""
from src.langgraphagenticai.tools import search_tool, web_sources
from src.langgraphagenticai.tools.web_sources import clean_results, domain_of, is_low_quality


def result(url, score=0.5, content="text"):
    return {"title": url, "url": url, "content": content, "score": score}


def test_domain_of_strips_www_and_paths():
    assert domain_of("https://www.bbc.co.uk/sport/cricket/123") == "bbc.co.uk"
    assert domain_of("https://en.wikipedia.org/wiki/X") == "en.wikipedia.org"
    assert domain_of("") == ""


def test_social_sites_are_low_quality_including_subdomains():
    assert is_low_quality("https://www.instagram.com/p/abc")
    assert is_low_quality("https://m.facebook.com/story")
    assert is_low_quality("https://old.reddit.com/r/x")
    assert not is_low_quality("https://www.espncricinfo.com/series/x")
    assert not is_low_quality("https://notfacebook.com.example.org/")   # only the real site and its subdomains


def test_shops_and_spam_sites_are_low_quality():
    assert is_low_quality("https://www.walmart.com/ip/hot-wheels-f1")
    assert is_low_quality("https://shop.simon.com/products/x")
    assert is_low_quality("https://nhatrangtour.vip/cricket")
    assert not is_low_quality("https://www.formula1.com/en/results")
    assert not is_low_quality("https://shopify.engineering/post")   # "shop" alone is not a shop front


def test_clean_results_drops_social_sorts_and_limits_each_site():
    response = {"query": "q", "response_time": 1.2, "results": [
        result("https://www.instagram.com/p/1", 0.99),
        result("https://www.icc-cricket.com/a", 0.70),
        result("https://www.icc-cricket.com/b", 0.80),
        result("https://www.icc-cricket.com/c", 0.90),
        result("https://www.espncricinfo.com/x", 0.60),
    ]}
    out = clean_results(response)
    urls = [r["url"] for r in out["results"]]
    assert "https://www.instagram.com/p/1" not in urls
    assert urls == ["https://www.icc-cricket.com/c", "https://www.icc-cricket.com/b", "https://www.espncricinfo.com/x"]
    assert out["independent_sites"] == 2
    assert out["query"] == "q" and "response_time" not in out
    assert out["results"][0]["site"] == "icc-cricket.com"


def test_clean_results_shortens_snippets_and_caps_the_count():
    response = {"results": [result(f"https://site{i}.org/a", content="x" * 5000) for i in range(12)]}
    out = clean_results(response)
    assert len(out["results"]) == web_sources.MAX_RESULTS
    assert all(len(r["content"]) == web_sources.MAX_CONTENT_CHARS for r in out["results"])


def test_search_tool_excludes_social_sites_at_the_api_and_cleans_results(monkeypatch):
    calls = []

    class Client:
        def __init__(self, *a, **k):
            pass

        def search(self, **kwargs):
            calls.append(kwargs)
            return {"results": [result("https://www.facebook.com/x", 0.9), result("https://www.reuters.com/y", 0.5)]}

    monkeypatch.setattr(search_tool, "RotatingTavilyClient", Client)
    [tavily_search] = search_tool.get_tools("t")
    out = tavily_search.invoke({"query": "who won"})
    assert "instagram.com" in calls[0]["exclude_domains"]
    assert [r["site"] for r in out["results"]] == ["reuters.com"]
