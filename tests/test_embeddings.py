from opsbrain.ingest.embeddings import embed_query, embed_texts

try:
    from tests.fakes import FakeEmbedder
except ImportError:
    from fakes import FakeEmbedder


def test_batching_keeps_order():
    fake = FakeEmbedder()
    texts = [f"doc {i}" for i in range(5)]
    result = embed_texts(texts, embedder=fake, batch_size=2)
    assert result.ok
    assert [len(c) for c in fake.calls] == [2, 2, 1]
    assert result.value == list(FakeEmbedder().embed(texts))


def test_failure_is_all_or_nothing():
    result = embed_texts(["a", "b", "c"], embedder=FakeEmbedder(fail_on_call=2), batch_size=1)
    assert not result.ok
    assert result.value is None
    assert result.error.code == "embedding_failed"


def test_wrong_dimension_fails():
    assert not embed_texts(["a"], embedder=FakeEmbedder(dim=8)).ok


def test_empty_input_makes_no_call():
    fake = FakeEmbedder()
    assert embed_texts([], embedder=fake).value == []
    assert fake.calls == []


def test_embed_query():
    assert len(embed_query("hello", embedder=FakeEmbedder()).value) == 384
    assert not embed_query("hello", embedder=FakeEmbedder(fail_on_call=1)).ok
