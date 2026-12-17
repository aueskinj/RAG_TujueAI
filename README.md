# RAG_TujueAI

Graph-enhanced retrieval-augmented generation (RAG) over AI research papers, from the Transformer to RLHF. Papers, authors, citations, methods and text chunks are stored in Neo4j. Questions are answered from retrieved passages, with numbered citations.

## Architecture

```mermaid
flowchart TD
    sources["Semantic Scholar, arXiv, OpenAlex"] --> fetch
    fetch --> papers[("papers.jsonl")]
    papers --> ingest
    pdfs["Seed PDFs (arXiv)"] --> ingest
    ingest --> chunks[("chunks.jsonl")]
    papers --> load
    chunks --> load
    load -->|"graph and embeddings"| neo4j[("Neo4j")]
    pdfs --> refs
    refs -->|"missing citations"| neo4j
    papers --> extract
    llm["LLM: Ollama or Hugging Face"] --> extract
    extract -->|"methods"| neo4j
    neo4j --> query["path, introduced, cooccur, ask"]
    llm --> query
```

Each stage reads and writes files in `data/` or Neo4j, so stages can be re-run individually.

| Component | Implementation |
|---|---|
| Metadata | Semantic Scholar (references, authors), arXiv (titles, abstracts), OpenAlex (research area, venue) |
| Chunking | 1500 characters with 200 overlap. Abstracts for all papers, full text for seed papers |
| Embeddings | `BAAI/bge-small-en-v1.5` (384 dimensions), run locally |
| Storage and search | Neo4j graph, vector index and full-text index |
| Retrieval | Vector and keyword results merged with reciprocal rank fusion, plus citation links between the retrieved papers |
| Language model | `qwen3.5:4b` through Ollama. Falls back to `Qwen/Qwen3.5-9B` on Hugging Face if the local model is unavailable |

Models and chunking are set in [`config/pipeline.yaml`](config/pipeline.yaml), and the seed papers in [`config/corpus.yaml`](config/corpus.yaml). See [`src/tujue/README.md`](src/tujue/README.md) for a walkthrough of the code.

## Graph schema

```text
(Paper)-[:CITES]->(Paper)
(Paper)-[:WRITTEN_BY]->(Author)
(Paper)-[:PUBLISHED_AT]->(Venue)
(Paper)-[:BELONGS_TO]->(ResearchArea)
(Paper)-[:PROPOSES|USES|BUILDS_ON|COMPARES_AGAINST]->(Method)
(Paper)-[:HAS_CHUNK]->(Chunk)
```

## Setup

Requirements: Python 3.12+, and either Docker or a hosted Neo4j instance such as AuraDB.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest
```

Create a `.env` file in the repository root:

```env
NEO4J_PASSWORD=                  # required
NEO4J_URI=bolt://localhost:7687  # change for a hosted instance
HF_TOKEN=                        # required if not using Ollama
OLLAMA_HOST=http://localhost:11434
S2_API_KEY=                      # optional
OPENALEX_API_KEY=                # optional
```

The Neo4j username is fixed to `neo4j`.

## Running the pipeline

Start the services:

```bash
docker compose up -d neo4j       # skip for a hosted instance

# Optional local model; skip both to use Hugging Face
docker compose up -d ollama
docker compose exec ollama ollama pull qwen3.5:4b
```

Run the stages in this order:

```bash
python -m src.tujue.cli fetch    # choose papers, collect metadata
python -m src.tujue.cli ingest   # download seed PDFs, chunk text
python -m src.tujue.cli load     # embed chunks, load the graph
python -m src.tujue.refs         # recover missing citations from seed PDFs
python -m src.tujue.cli extract --limit 20   # check output quality first
python -m src.tujue.cli extract
```

The repository includes the output of `fetch` and `ingest`, so a fresh clone can start at `load`. Running `fetch` again overwrites `papers.jsonl`; run `refs` again afterwards.

## Queries

```bash
# Citation chain between two papers (older paper first)
python -m src.tujue.cli path "1706.03762" "2303.08774"

# Papers that proposed a method
python -m src.tujue.cli introduced "retrieval augmentation"

# Methods that appear alongside another
python -m src.tujue.cli cooccur "RLHF"

# Question answering with cited sources
python -m src.tujue.cli ask "How does RLHF differ from DPO?"
```

## Reproducibility

`data/corpus.lock.json` fixes the paper list: later runs of `fetch` use the same papers. Delete it after changing the seeds or `max_papers`. Upstream metadata and model output can still change.

## Limitations

- "Introduced" means proposed by a paper in this corpus, as extracted by a small model. It is not a claim about the wider literature.
- A citation path shows who cited whom, not that one method derives from another.
- Methods are extracted from abstracts only. Entity resolution uses spelling rules and the alias list in `config/pipeline.yaml`.
- `ask` checks that citation numbers point to a source, not that the source supports the claim.
- There is no query router: `ask` does not traverse the graph based on the question.
- Tests do not cover Neo4j integration.
- arXiv papers have their own licences.
