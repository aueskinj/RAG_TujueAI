# `src/tujue`: code flow

Graph-enhanced RAG (retrieval-augmented generation) over AI research papers. The package collects paper metadata, chunks text, loads a Neo4j graph with embeddings, extracts method names with a local model, and answers questions with numbered citations.

Describes branch `RAG-iter1` at commit `1952eca`. Line links will drift as the code changes. Project setup is also covered in the [root README](../../README.md).

## Contents

- [The big picture](#the-big-picture)
- [Modules](#modules)
- [Running it](#running-it)
- [Entry point](#entry-point)
- [Stage 1: fetch](#stage-1-fetch)
- [Stage 2: ingest](#stage-2-ingest)
- [Stage 3: load](#stage-3-load)
- [Citation backfill: refs](#citation-backfill-refs)
- [Stage 4: extract](#stage-4-extract)
- [Stage 5: queries](#stage-5-queries)
- [Graph model](#graph-model)
- [Files and caches](#files-and-caches)
- [Configuration](#configuration)
- [Tests](#tests)
- [Known gaps](#known-gaps)

## The big picture

```mermaid
flowchart TD
    YC[config/corpus.yaml] --> F
    API[Semantic Scholar, arXiv, OpenAlex] --> F[fetch]
    F --> LOCK[(corpus.lock.json)]
    F --> P[(papers.jsonl)]
    P --> I[ingest]
    PDF[seed PDFs from arXiv] --> I
    I --> C[(chunks.jsonl)]
    P --> L[load]
    C --> L
    L --> N[(Neo4j)]
    P --> R[refs]
    PDF --> R
    R --> P
    R --> N
    P --> E[extract]
    OL[Ollama] --> E
    E --> N
    N --> Q[path, introduced, cooccur, ask]
    OL --> Q
```

Stages do not call each other. They hand over through files in `data/` and through Neo4j, so each one can be re-run on its own.

## Modules

| Module | Role | Imports from the package |
|---|---|---|
| [`cli.py`](cli.py) | Parses the command and dispatches it | `corpus`, `graph`, `extract`, `query` (lazily) |
| [`config.py`](config.py) | Paths, `.env`, YAML and JSONL helpers | none |
| [`sources.py`](sources.py) | HTTP clients with caching and rate limits | `config` |
| [`corpus.py`](corpus.py) | Paper selection and chunking | `config`, `sources` |
| [`graph.py`](graph.py) | Neo4j connection, schema, embedding, loading | `config` |
| [`refs.py`](refs.py) | Adds missing seed citations from PDFs (run separately) | `config`, `graph` |
| [`extract.py`](extract.py) | Method extraction and name resolution | `config`, `graph` |
| [`query.py`](query.py) | Demo queries and cited answers | `config`, `graph`, `extract` |

[`__init__.py`](__init__.py) is empty.

## Running it

Run from the repository root. Python 3.12+ is expected, plus Neo4j and Ollama.

```bash
pip install -r requirements.txt

python -m src.tujue.cli fetch
python -m src.tujue.cli ingest

docker compose up -d neo4j          # skip if NEO4J_URI points at a hosted instance
python -m src.tujue.cli load
python -m src.tujue.refs            # note: not a cli subcommand

docker compose up -d ollama
docker compose exec ollama ollama pull qwen3.5:4b
python -m src.tujue.cli extract --limit 20
python -m src.tujue.cli extract

python -m src.tujue.cli path "1706.03762" "2303.08774"
python -m src.tujue.cli introduced "retrieval augmentation"
python -m src.tujue.cli cooccur "RLHF"
python -m src.tujue.cli ask "How does RLHF differ from DPO?"
```

Create a `.env` file in the repository root first:

| Variable | Needed for | Default |
|---|---|---|
| `NEO4J_PASSWORD` | everything that touches Neo4j, and `docker compose` | none (required) |
| `NEO4J_URI` | a non-local Neo4j | `bolt://localhost:7687` |
| `OLLAMA_HOST` | a non-local Ollama | `http://localhost:11434` |
| `S2_API_KEY` | Semantic Scholar requests | empty (no key sent) |
| `OPENALEX_API_KEY` | OpenAlex requests | empty (no key sent) |

## Entry point

[`cli.main()`](cli.py#L5-L33) builds the argument parser and imports a module only when its command runs, so `fetch` does not need Neo4j.

| Command | Calls |
|---|---|
| `fetch` | [`corpus.fetch()`](corpus.py#L41-L73) |
| `ingest` | [`corpus.ingest()`](corpus.py#L92-L113) |
| `load` | [`graph.load()`](graph.py#L67-L88) |
| `extract [--limit N]` | [`extract.extract(limit)`](extract.py#L96-L120) |
| `path START END` | [`query.path()`](query.py#L48-L61) |
| `introduced TEXT` | [`query.introduced()`](query.py#L64-L75) |
| `cooccur TEXT` | [`query.cooccur()`](query.py#L78-L90) |
| `ask TEXT` | [`query.ask()`](query.py#L99-L124) |

Every stage relies on [`config.py`](config.py):

- [Path constants](config.py#L6-L10) are resolved from the repository root.
- [`env()`](config.py#L13-L22) reads the process environment first, then `.env`.
- [`load()`](config.py#L25-L26) reads `config/<name>.yaml`.
- [`read_jsonl()`](config.py#L29-L33) exits with "run the earlier stage first" if the file is missing. [`write_jsonl()`](config.py#L36-L39) overwrites the whole file.

## Stage 1: fetch

[`corpus.fetch()`](corpus.py#L41-L73) decides which papers are in the corpus and writes their metadata.

1. [Looks up the seed arXiv IDs](corpus.py#L42-L43) from `corpus.yaml` in Semantic Scholar.
2. [Fixes the paper list](corpus.py#L44-L52). If `corpus.lock.json` exists, its IDs are used. Otherwise [`select_ids()`](corpus.py#L10-L17) takes the seeds, then the references shared by the most seeds (ties broken by ID) up to `max_papers`, and writes the lock.
3. [Fetches full records](corpus.py#L54-L56) and converts each with [`to_paper()`](corpus.py#L20-L38). `cites` keeps only references that are also in the corpus.
4. [Overlays arXiv title and abstract](corpus.py#L58-L60).
5. [Adds research area and venue from OpenAlex](corpus.py#L61-L68), trying the arXiv DOI and then the published DOI.
6. [Writes `papers.jsonl`](corpus.py#L71-L73).

The network layer is in [`sources.py`](sources.py):

| Function | What it does |
|---|---|
| [`_request()`](sources.py#L17-L30) | Spaces calls per source; up to 6 attempts with doubling back-off on 429 and 500/502/503/504 |
| [`_cached()`](sources.py#L33-L40) | Stores JSON in `data/cache/` under a SHA-256 of the key |
| [`s2_batch()`](sources.py#L43-L59) | Semantic Scholar, 20 IDs per request, at least 1.5 s apart |
| [`openalex_work()`](sources.py#L62-L81) | One work by DOI, 0.2 s apart; `{}` on 404 |
| [`arxiv_metadata()`](sources.py#L95-L107) | 100 IDs per request, 3.5 s apart; parsed by [`parse_atom()`](sources.py#L84-L92) |
| [`arxiv_pdf()`](sources.py#L110-L117) | Downloads a PDF once into `data/cache/pdf/` |

A paper record in `papers.jsonl` has `id` (Semantic Scholar ID), `title`, `abstract`, `year`, `venue`, `arxiv_id`, `doi`, `authors`, `cites`, `seed`, `area`, and `openalex_id` when OpenAlex matched.

## Stage 2: ingest

[`corpus.ingest()`](corpus.py#L92-L113) turns papers into chunks.

1. [Every paper contributes its abstract](corpus.py#L97-L99), if it has one.
2. [Seed papers also contribute full text](corpus.py#L100-L106), page by page, when `full_text_for_seeds` is true. A PDF that fails is reported and skipped.
3. [`split_text()`](corpus.py#L76-L89) normalises whitespace and cuts overlapping windows (1500 characters, 200 overlap by default), ending on a space where possible.
4. [Chunks are written](corpus.py#L107-L113) as `{id, paper_id, location, text}`. The ID is `<paper id>:<location>:<n>`, where location is `abstract` or `page N`.

Chunks never cross a page boundary.

## Stage 3: load

[`graph.load()`](graph.py#L67-L88) writes everything to Neo4j.

1. Reads both JSONL files and [loads the embedding model](graph.py#L62-L64) (`BAAI/bge-small-en-v1.5`).
2. [Connects](graph.py#L48-L55). The user name is fixed to `neo4j`.
3. Creates [uniqueness constraints and a full-text index](graph.py#L6-L14), then the [vector index](graph.py#L75-L78) (cosine, 384 dimensions).
4. In batches of 100, writes [papers with authors, venue and area](graph.py#L16-L27), then [citation edges](graph.py#L29-L35). All papers go in first so that both ends of a citation exist.
5. In batches of 64, [embeds chunks](graph.py#L82-L87) and [stores them](graph.py#L37-L45) linked to their paper.

All writes use `MERGE`, so a re-run does not duplicate data. [`run()`](graph.py#L58-L59) is the single query helper used across the package.

## Citation backfill: refs

[`refs.py`](refs.py) is for seed papers with an empty `cites` list.

1. [`main()`](refs.py#L70-L108) picks seeds with an arXiv ID and no citations, and reads the PDF cached by `ingest`.
2. [`match_titles()`](refs.py#L48-L64) takes the text after the first occurrence of the word "References" and looks for titles of other corpus papers. [`squash()`](refs.py#L38-L42) removes everything but letters and digits. Titles under 25 characters and papers newer than the citing one are skipped.
3. [Writes `CITES` edges](refs.py#L102-L106) marked `source = 'pdf title match'`, then [updates `papers.jsonl`](refs.py#L108).

Order matters:

- It [needs a reachable Neo4j](refs.py#L102). If the connection fails, `papers.jsonl` is not updated either.
- Edges are created only between papers already loaded, so run it after `load`.
- If it runs against an empty database, a later `load` creates the edges from `papers.jsonl`, but without the `source` label.
- Running `fetch` again overwrites `papers.jsonl`, so run `refs` again afterwards.

## Stage 4: extract

[`extract.extract()`](extract.py#L96-L120) finds methods in abstracts.

1. [Sorts papers](extract.py#L101-L102) with seeds first, so `--limit` samples the seeds first.
2. [`ask_model()`](extract.py#L72-L93) sends the [prompt](extract.py#L8-L19) to Ollama with a [JSON schema](extract.py#L22-L30), temperature 0 and seed 7. It tries up to 3 times on bad JSON and caches the raw answer in `data/cache/extract/`.
3. [`validate()`](extract.py#L37-L50) keeps an item only if the name is 2 to 80 characters, the relation is allowed, the quote really appears in the abstract, and confidence is between `min_confidence` and 1.
4. [`resolver()`](extract.py#L59-L69) maps spellings to one canonical name, using [`key()`](extract.py#L53-L56) and the aliases in `pipeline.yaml`.
5. [Merges the `Method` node and relationship](extract.py#L107-L119), storing `quote`, `confidence` and the abstract's `chunk_id`.

Because the cache holds answers before validation, you can change `min_confidence` without calling the model again. Edges already written are not removed.

## Stage 5: queries

### `path`

[`find_paper()`](query.py#L38-L45) matches an arXiv ID or part of a title, preferring seeds and then shorter titles. [`path()`](query.py#L48-L61) finds the shortest `CITES` chain of up to 8 steps from the newer paper to the older one and prints it oldest first. Give the **older paper first**.

### `introduced`

[`introduced()`](query.py#L64-L75) resolves aliases, then lists papers with a `PROPOSES` edge to that method, by year, with the supporting quote.

### `cooccur`

[`cooccur()`](query.py#L78-L90) lists up to 15 methods that share papers with the given one.

### `ask`

```mermaid
sequenceDiagram
    participant U as User
    participant Q as query.ask
    participant N as Neo4j
    participant L as Ollama
    U->>Q: question
    Q->>N: vector search, top 20
    Q->>N: full-text search, top 20
    Q->>Q: reciprocal rank fusion, keep 6
    Q->>N: chunk details and citation links among them
    Q->>L: numbered sources, links, question
    L-->>Q: answer with [n] citations
    Q-->>U: answer, source list, warning if citations are bad
```

1. [`search()`](query.py#L23-L35) embeds the question with a retrieval prefix, runs vector and keyword search, and merges them with [`fuse()`](query.py#L14-L20) (k = 60). [`HIT`](query.py#L7-L11) fetches chunk and paper details.
2. [Citation links among the retrieved papers](query.py#L105-L107) are added as facts. This and `HIT` are where the graph feeds the answer.
3. [The prompt](query.py#L108-L113) tells the model to use only the sources and cite them as `[number]`.
4. [The model is called](query.py#L114-L117) with an 8192-token context.
5. [Sources are printed](query.py#L118-L124), and [`bad_citations()`](query.py#L93-L96) triggers a warning if there are no citations or a number is out of range.

The check covers citation numbers only, not whether a source supports the claim. A grouped form such as `[1, 2]` is not recognised.

## Graph model

```mermaid
flowchart LR
    P[Paper] -->|CITES| P2[Paper]
    P -->|WRITTEN_BY| A[Author]
    P -->|PUBLISHED_AT| V[Venue]
    P -->|BELONGS_TO| R[ResearchArea]
    P -->|HAS_CHUNK| C[Chunk]
    P -->|PROPOSES / USES / BUILDS_ON / COMPARES_AGAINST| M[Method]
```

| Node | Properties | Written by |
|---|---|---|
| `Paper` | `id`, `title`, `year`, `arxiv_id`, `doi`, `seed` | `load` |
| `Author` | `id`, `name` | `load` |
| `Venue`, `ResearchArea` | `name` | `load` |
| `Chunk` | `id`, `text`, `location`, `embedding` | `load` |
| `Method` | `name`, `aliases` | `extract` |

Abstracts are not stored on `Paper`; they are in the abstract chunks.

## Files and caches

| Path | Produced by | Used by |
|---|---|---|
| `data/corpus.lock.json` | `fetch` (first run) | `fetch` |
| `data/papers.jsonl` | `fetch`, `refs` | `ingest`, `load`, `refs`, `extract` |
| `data/chunks.jsonl` | `ingest` | `load` |
| `data/cache/*.json` | `fetch` | `fetch` |
| `data/cache/pdf/` | `ingest` | `ingest`, `refs` |
| `data/cache/extract/` | `extract` | `extract` |

API responses and PDFs never expire. Delete the cached file to fetch it again.

## Configuration

| File | Key | Effect |
|---|---|---|
| [`corpus.yaml`](../../config/corpus.yaml) | `seeds` | Starting arXiv IDs |
| | `max_papers` | Corpus size cap (used when the lock is created) |
| | `full_text_for_seeds` | Chunk seed PDFs as well as abstracts |
| [`pipeline.yaml`](../../config/pipeline.yaml) | `chunking` | `max_chars`, `overlap_chars` |
| | `models` | `embedding`, `dimensions`, `llm` |
| | `extraction` | `relations`, `min_confidence` |
| | `aliases` | Spellings merged into one `Method` |

Things to reset after a change:

- **Seeds or `max_papers`:** delete `corpus.lock.json`, or the old paper list is reused.
- **Embedding model or dimensions:** drop the `chunk_vector` index, then re-run `load`.
- **Chunking, aliases or relations:** `MERGE` does not delete old nodes or edges, so clear the affected data before reloading.

Services are defined in [`docker-compose.yml`](../../docker-compose.yml).

## Tests

```bash
python -m pytest
```

[`tests/test_pipeline.py`](../../tests/test_pipeline.py) covers:

| Test | Checks |
|---|---|
| [selection](../../tests/test_pipeline.py#L12-L14) | `select_ids()` ranking |
| [fetch](../../tests/test_pipeline.py#L17-L32) | `fetch()` with stubbed APIs |
| [Atom parsing](../../tests/test_pipeline.py#L35-L40) | `parse_atom()` |
| [chunking](../../tests/test_pipeline.py#L43-L48) | `split_text()` |
| [quote validation](../../tests/test_pipeline.py#L51-L55) | `validate()` |
| [aliases](../../tests/test_pipeline.py#L58-L63) | `resolver()` |
| [fusion and citations](../../tests/test_pipeline.py#L66-L69) | `fuse()`, `bad_citations()` |

There are no tests for `graph.py`, `refs.py`, the CLI, or the Neo4j and Ollama calls.

## Known gaps

Found while tracing this commit:

1. The root README lists `python -m src.tujue.cli refs`, but [`cli.py`](cli.py#L9-L16) has no `refs` command. Use `python -m src.tujue.refs`.
2. The root README runs `refs` before starting Neo4j, which fails when it has citations to write to a local database that is not up.
3. The root README says to copy `.env.example`, but that file is not committed.
4. The root README mentions trying a Hugging Face token first. `src/tujue` has no hosted-inference path: embeddings use `sentence-transformers` and generation uses Ollama.
5. [`.gitignore`](../../.gitignore) excludes `data/cache/` and `data/*.jsonl`, yet both are tracked. This includes 20 seed PDFs, although the root README says not to commit them.
