import pytest


@pytest.fixture(autouse=True)
def no_llm_requirements(monkeypatch):
    """
    Patch out LLM requirements extraction for all tests.
    Tests only assert on role family classification, which is deterministic.
    Returning None triggers the deterministic fallback in parse_jd.
    """
    import pipeline.jd_parser as jd_parser
    monkeypatch.setattr(jd_parser, "_extract_requirements_with_llm", lambda *a, **kw: None)
