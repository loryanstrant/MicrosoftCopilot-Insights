"""The page wait follows real batches, with legacy sums still reported."""
import asyncio
from types import SimpleNamespace
from tests.scale.pages import PageTiming, measure_requests, request_batches
from tests.page_list import PAGES, page_request_url


async def test_requests_overlap_within_a_batch_and_wait_before_the_next():
    started = set()
    together = asyncio.Event()
    finished = set()

    class Client:
        async def get(self, url):
            if url == "later":
                assert finished == {"one", "two"}
            else:
                started.add(url)
                if started == {"one", "two"}:
                    together.set()
                await asyncio.wait_for(together.wait(), 1)
                finished.add(url)
            return SimpleNamespace(status_code=200, content=b"{}")

    seconds, results = await measure_requests(Client(), [["one", "two"], ["later"]])
    assert seconds >= 0
    assert [url for url, _, _ in results] == ["one", "two", "later"]


def test_the_shipped_personal_page_keeps_its_serial_extra_reads():
    paths = dict(PAGES)["Your coaching"]
    batches = request_batches("Your coaching", paths)
    assert batches[0] == paths[:6]
    assert batches[1:] == [[path] for path in paths[6:]]


def test_known_parallel_pages_and_about_order():
    for name in ("Overview", "Overview (executive view)", "Adoption",
                 "Coaching pairs", "Wastage", "Backfill", "Usage"):
        paths = dict(PAGES)[name]
        assert request_batches(name, paths) == [paths]
    paths = dict(PAGES)["About"]
    assert request_batches("About", paths) == [[path] for path in paths]


def test_adoption_screens_use_the_current_report_requests():
    pages = dict(PAGES)
    assert "By app" not in pages  # redirects to Usage
    assert "Laggards & pairs" not in pages
    assert pages["Laggards"] == ["/metrics/laggards{filters}"]
    assert pages["Where it's used"] == ["/metrics/where-used/locations{filters}"]
    assert page_request_url(pages["Leaderboards"][0], filters="?department=Test", persona="u-1") == (
        "/metrics/leaderboards?limit=20&chart_rankings=true&department=Test"
    )


def test_coaching_pairs_requests_prompts_and_preserves_page_filters():
    paths = dict(PAGES)["Coaching pairs"]
    assert [page_request_url(path, filters="", persona="u-1") for path in paths] == [
        "/metrics/usage/app-trends/options",
        "/metrics/coaching-pairs?group_by=department&metric=prompts",
    ]
    assert [page_request_url(path, filters="?department=Test&app=Cowork", persona="u-1")
            for path in paths] == [
        "/metrics/usage/app-trends/options",
        "/metrics/coaching-pairs?group_by=department&metric=prompts&department=Test&app=Cowork",
    ]


def test_legacy_and_real_wait_are_separate_samples():
    timing = PageTiming("Usage", False, seconds=[4, 5], wall_seconds=[2, 3])
    assert timing.p50 == 4.5 and timing.p95 == 5
    assert timing.wall_p50 == 2.5 and timing.wall_p95 == 3
