# RAG_TujueAI

Graph-enhanced RAG over AI research papers, from Transformer to RLHF.

Sources: Semantic Scholar (references, authors), OpenAlex (research area, venue),
arXiv (abstracts, full text of seed papers). The language model runs locally through
Ollama, or on Hugging Face when no local model is available.

## Graph

    (Paper)-[:CITES]->(Paper)            (Paper)-[:WRITTEN_BY]->(Author)
    (Paper)-[:PUBLISHED_AT]->(Venue)     (Paper)-[:BELONGS_TO]->(ResearchArea)
    (Paper)-[:PROPOSES|USES|BUILDS_ON|COMPARES_AGAINST]->(Method)
    (Paper)-[:HAS_CHUNK]->(Chunk)

## Run

Needs Python 3.12+ and Docker. Copy `.env.example` to `.env` and fill it in.

    python -m venv .venv
    .venv\Scripts\activate           # Linux or macOS: source .venv/bin/activate
    pip install -r requirements.txt
    python -m pytest

    python -m src.tujue.cli fetch    # choose papers, gather metadata
    python -m src.tujue.cli ingest   # download seed PDFs, chunk
    python -m src.tujue.cli refs
    docker compose up -d neo4j       # Not needed if pushing to managed auraDB instance on neo4j
    python -m src.tujue.cli load     # embed and load the graph, try HF spaces token first/API
    # Ollama is optional: without it, set HF_TOKEN and skip the next two lines
    docker compose up -d ollama
    docker compose exec ollama ollama pull qwen3.5:4b #again, this might still be a bit slow, thus HF first, then local AI!!
    python -m src.tujue.cli extract --limit 20   # check quality first
    python -m src.tujue.cli extract

## Demo

    python -m src.tujue.cli path "1706.03762" "2303.08774"
    python -m src.tujue.cli introduced "retrieval augmentation"
    python -m src.tujue.cli cooccur "RLHF"
    python -m src.tujue.cli ask "How does RLHF differ from DPO?"

## Reproducibility

`data/corpus.lock.json` is created on the first fetch. Commit it: later runs use
the same papers. Upstream metadata and model output can still change slightly.

## Limits

- "Introduced" means: proposed by a paper **in this corpus**, as read by a small
  model. It is not a claim about the whole literature.
- A citation path shows who cited whom, not that one method derives from another.
- Methods come from abstracts only. Entity resolution uses spelling rules and the
  alias list in `config/pipeline.yaml`.
- Do not commit downloaded PDFs; arXiv papers have their own licences.
