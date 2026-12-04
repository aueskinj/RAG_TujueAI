import json

from src.tujue import config, corpus, extract, query, sources


def record(pid, refs=(), arxiv=None):
    return {"paperId": pid, "title": pid.upper(), "abstract": "An abstract.", "year": 2020,
            "externalIds": {"ArXiv": arxiv} if arxiv else {}, "authors": [{"name": "A"}],
            "references": [{"paperId": r} for r in refs]}


def test_selection_prefers_shared_references():
    seeds = [record("s1", ["x", "y", None]), record("s2", ["y", "s1"])]
    assert corpus.select_ids(seeds, 3) == ["s1", "s2", "y"]


def test_fetch_builds_papers_and_lock(tmp_path, monkeypatch):
    data = {"ARXIV:1": record("s1", ["x"], "1"), "s1": record("s1", ["x", "gone"], "1"),
            "x": record("x")}
    monkeypatch.setattr(config, "LOCK", tmp_path / "lock.json")
    monkeypatch.setattr(config, "PAPERS", tmp_path / "papers.jsonl")
    monkeypatch.setattr(config, "load", lambda n: {"seeds": ["1"], "max_papers": 5})
    monkeypatch.setattr(sources, "s2_batch", lambda ids: [data.get(i) for i in ids])
    monkeypatch.setattr(sources, "arxiv_metadata", lambda ids: {"1": {"title": "From arXiv"}})
    monkeypatch.setattr(sources, "openalex_work", lambda doi: {"area": "AI"})

    corpus.fetch()

    papers = config.read_jsonl(tmp_path / "papers.jsonl")
    assert papers[0]["title"] == "From arXiv" and papers[0]["cites"] == ["x"]
    assert papers[0]["seed"] and papers[0]["area"] == "AI"
    assert json.loads((tmp_path / "lock.json").read_text())["paper_ids"] == ["s1", "x"]


def test_atom_parsing():
    xml = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
           '<id>http://arxiv.org/abs/1706.03762v7</id><title>Attention\n Is All</title>'
           '<summary> text </summary></entry></feed>')
    assert sources.parse_atom(xml) == {"1706.03762": {"title": "Attention Is All",
                                                      "abstract": "text"}}


def test_chunks_overlap_and_cover_text():
    text = " ".join(f"w{i}" for i in range(500))
    chunks = corpus.split_text(text, 200, 40)
    assert all(len(c) <= 200 for c in chunks)
    assert {w for c in chunks for w in c.split()} >= set(text.split())
    assert corpus.split_text("x" * 450, 200, 40)[-1]


def test_extraction_rejects_invented_quotes():
    good = {"name": "BERT", "relation": "USES", "quote": "we  use BERT", "confidence": 0.9}
    items = [good, {**good, "quote": "not there"}, {**good, "relation": "LIKES"},
             {**good, "confidence": 7}, {"name": "x"}]
    assert len(extract.validate(items, "Here we use\nBERT.", ["USES"], 0.5)) == 1


def test_aliases_collapse():
    resolve = extract.resolver(config.load("pipeline")["aliases"])
    names = ["RLHF", "reinforcement learning from human feedback (RLHF)",
             "Reinforcement-Learning from Human Feedback"]
    assert {resolve(n) for n in names} == {"Reinforcement Learning from Human Feedback"}
    assert resolve("RoBERTa") != resolve("BERT")


def test_fusion_and_citation_check():
    assert query.fuse([["a", "b"], ["b", "c"]])[0] == "b"
    assert query.bad_citations("x [1] y [9]", 3) == ([9], True)
    assert query.bad_citations("no cites", 3) == ([], False)
