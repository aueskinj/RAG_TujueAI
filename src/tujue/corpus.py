"""Stage 1 and 2: choose papers, gather metadata, extract text, chunk."""
import json
from collections import Counter

from pypdf import PdfReader

from . import config, sources


def select_ids(seed_records, max_papers):
    """Seeds first, then the references shared by most seeds (ties broken by ID)."""
    seeds = [r["paperId"] for r in seed_records]
    counts = Counter(ref["paperId"] for r in seed_records
                     for ref in (r.get("references") or [])
                     if ref.get("paperId") and ref["paperId"] not in seeds)
    ranked = sorted(counts, key=lambda p: (-counts[p], p))
    return seeds + ranked[:max(0, max_papers - len(seeds))]


def to_paper(record, selected, seed_ids):
    external = record.get("externalIds") or {}
    arxiv_id = external.get("ArXiv")
    return {
        "id": record["paperId"],
        "title": record.get("title") or "",
        "abstract": record.get("abstract") or "",
        "year": record.get("year"),
        "venue": record.get("venue") or None,
        "arxiv_id": arxiv_id,
        "doi": f"10.48550/arXiv.{arxiv_id}" if arxiv_id else external.get("DOI"),
        "published_doi": external.get("DOI"),
        "authors": [{"id": a.get("authorId") or "name:" + a["name"], "name": a["name"]}
                    for a in record.get("authors") or [] if a.get("name")],
        "cites": sorted({ref["paperId"] for ref in record.get("references") or []
                         if ref.get("paperId") in selected}),
        "seed": record["paperId"] in seed_ids,
        "area": None,
    }


def fetch():
    settings = config.load("corpus")
    seeds = [r for r in sources.s2_batch([f"ARXIV:{i}" for i in settings["seeds"]]) if r]
    if config.LOCK.exists():
        ids = json.loads(config.LOCK.read_text("utf-8"))["paper_ids"]
        seed_ids = {r["paperId"] for r in seeds}
        print(f"Using the {len(ids)} papers fixed in {config.LOCK.name}")
    else:
        ids = select_ids(seeds, settings["max_papers"])
        seed_ids = {r["paperId"] for r in seeds}
        config.LOCK.parent.mkdir(parents=True, exist_ok=True)
        config.LOCK.write_text(json.dumps({"paper_ids": ids}, indent=0), "utf-8")

    records = [r for r in sources.s2_batch(ids) if r]
    selected = {r["paperId"] for r in records}
    papers = [to_paper(r, selected, seed_ids) for r in records]

    arxiv = sources.arxiv_metadata([p["arxiv_id"] for p in papers if p["arxiv_id"]])
    for count, paper in enumerate(papers, 1):
        paper.update({k: v for k, v in arxiv.get(paper["arxiv_id"], {}).items() if v})
        # Try the arXiv DOI first, then the published one.
        for doi in (paper["doi"], paper.pop("published_doi")):
            work = sources.openalex_work(doi) if doi else {}
            if work:
                paper["area"] = work.get("area")
                paper["venue"] = paper["venue"] or work.get("venue")
                paper["openalex_id"] = work.get("openalex_id")
                break
        if count % 50 == 0:
            print(f"  OpenAlex {count}/{len(papers)}")
    config.write_jsonl(config.PAPERS, papers)
    print(f"{len(papers)} papers, {sum(len(p['cites']) for p in papers)} citation links, "
          f"{sum(1 for p in papers if p['area'])} with a research area")


def split_text(text, max_chars, overlap):
    """Overlapping windows that end on a space where possible."""
    text = " ".join(text.split())
    chunks, start = [], 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            space = text.rfind(" ", start + overlap + 1, end)
            end = space if space > 0 else end
        chunks.append(text[start:end].strip())
        if end == len(text):
            break
        start = end - overlap
    return chunks


def ingest():
    settings = config.load("corpus")
    size = config.load("pipeline")["chunking"]
    chunks = []
    for paper in config.read_jsonl(config.PAPERS):
        pages = []
        if paper["abstract"]:
            pages.append(("abstract", paper["abstract"]))
        if settings["full_text_for_seeds"] and paper["seed"] and paper["arxiv_id"]:
            try:
                reader = PdfReader(sources.arxiv_pdf(paper["arxiv_id"]))
                pages += [(f"page {n}", page.extract_text() or "")
                          for n, page in enumerate(reader.pages, 1)]
            except Exception as error:   # one bad PDF must not stop the run
                print(f"  full text failed for {paper['arxiv_id']}: {error}")
        for location, text in pages:
            for n, piece in enumerate(split_text(text, size["max_chars"], size["overlap_chars"])):
                chunks.append({"id": f"{paper['id']}:{location}:{n}", "paper_id": paper["id"],
                               "location": location,
                               "text": piece.encode("utf-8", "replace").decode()})
    config.write_jsonl(config.CHUNKS, chunks)
    print(f"{len(chunks)} chunks")
