from datetime import datetime

from search.query_parser import parse

NOW = datetime(2026, 12, 19, 10, 0)  # a Saturday


def test_source_and_time_words_become_filters():
    q = parse("the AI internship screenshot I saw last week mentioning Python and LangGraph", NOW)
    assert q.source_types == ["screenshot"]
    assert q.since == datetime(2026, 12, 7)  # Monday of last week
    assert q.until > NOW                      # fuzzy: also covers this week so far
    assert q.time_label == "last week"
    assert "screenshot" not in q.text and "last week" not in q.text
    assert q.terms == ["ai", "internship", "python", "langgraph"]


def test_yesterday_today_and_days_ago():
    assert parse("react tutorial yesterday", NOW).since == datetime(2026, 12, 18)
    assert parse("react tutorial yesterday", NOW).until == datetime(2026, 12, 19)
    today = parse("notes from today", NOW)
    assert (today.since, today.until) == (datetime(2026, 12, 19), datetime(2026, 12, 20))
    before = parse("the pdf from the day before yesterday", NOW)
    assert (before.since, before.until) == (datetime(2026, 12, 17), datetime(2026, 12, 18))
    three = parse("screenshots from 3 days ago", NOW)
    assert three.since == datetime(2026, 12, 16) and three.until == datetime(2026, 12, 17)


def test_weekday_and_month():
    tue = parse("purple project site on tuesday", NOW)
    assert tue.since == datetime(2026, 12, 15)
    assert tue.source_types == ["history", "bookmark"]
    march = parse("pdf about regression in march", NOW)
    assert (march.since, march.until) == (datetime(2026, 3, 1), datetime(2026, 4, 1))
    assert march.source_types == ["file"]


def test_a_month_later_in_the_year_means_last_year():
    q = parse("budget sheet from december", datetime(2026, 6, 1))
    assert q.since == datetime(2025, 12, 1)


def test_may_the_verb_is_not_a_month():
    q = parse("what may help with docker", NOW)
    assert q.since is None and "docker" in q.terms


def test_a_query_of_only_filters_has_no_terms():
    q = parse("screenshots from yesterday", NOW)
    assert q.terms == [] and q.text == "" and q.has_filters


def test_plain_query_has_no_filters():
    q = parse("LangGraph agent orchestration", NOW)
    assert not q.has_filters
    assert q.terms == ["langgraph", "agent", "orchestration"]
