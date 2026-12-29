from app.services import catalog_extract


def test_pdf_text_pages_are_sent_in_small_batches(monkeypatch):
    calls = []

    class FakeLLM:
        def complete_json(self, system, prompt):
            calls.append(prompt)
            return {"products": [{"name": f"Product {len(calls)}"}]}

    pages = [(index, f"Page {index + 1} content") for index in range(7)]
    result = catalog_extract._extract_pdf_text_pages(FakeLLM(), pages)

    assert len(calls) == 4
    assert all(prompt.count("--- PDF page ") <= 2 for prompt in calls)
    assert len(result) == 4


def test_pdf_text_pages_split_oversized_single_page():
    calls = []

    class FakeLLM:
        def complete_json(self, system, prompt):
            calls.append(prompt)
            return {"products": [{"name": f"Part {len(calls)}"}]}

    pages = [(0, "x" * 35_000)]
    result = catalog_extract._extract_pdf_text_pages(FakeLLM(), pages)

    assert len(calls) == 3
    assert len(result) == 3
