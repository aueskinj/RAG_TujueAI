"""Stage 3: load Neo4j. Every write uses MERGE, so re-running is safe."""
from neo4j import GraphDatabase

from . import config

SCHEMA = [
    "CREATE CONSTRAINT paper IF NOT EXISTS FOR (n:Paper) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT author IF NOT EXISTS FOR (n:Author) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT venue IF NOT EXISTS FOR (n:Venue) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT area IF NOT EXISTS FOR (n:ResearchArea) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT method IF NOT EXISTS FOR (n:Method) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT chunk IF NOT EXISTS FOR (n:Chunk) REQUIRE n.id IS UNIQUE",
    "CREATE FULLTEXT INDEX chunk_text IF NOT EXISTS FOR (n:Chunk) ON EACH [n.text]",
]

PAPERS = """
UNWIND $rows AS row
MERGE (p:Paper {id: row.id})
SET p.title = row.title, p.year = row.year, p.arxiv_id = row.arxiv_id,
    p.doi = row.doi, p.seed = row.seed
FOREACH (a IN row.authors |
  MERGE (x:Author {id: a.id}) SET x.name = a.name MERGE (p)-[:WRITTEN_BY]->(x))
FOREACH (v IN CASE WHEN row.venue IS NULL THEN [] ELSE [row.venue] END |
  MERGE (x:Venue {name: v}) MERGE (p)-[:PUBLISHED_AT]->(x))
FOREACH (v IN CASE WHEN row.area IS NULL THEN [] ELSE [row.area] END |
  MERGE (x:ResearchArea {name: v}) MERGE (p)-[:BELONGS_TO]->(x))
"""

CITES = """
UNWIND $rows AS row
MATCH (p:Paper {id: row.id})
UNWIND row.cites AS target
MATCH (q:Paper {id: target})
MERGE (p)-[:CITES]->(q)
"""

CHUNKS = """
UNWIND $rows AS row
MATCH (p:Paper {id: row.paper_id})
MERGE (c:Chunk {id: row.id})
SET c.text = row.text, c.location = row.location
MERGE (p)-[:HAS_CHUNK]->(c)
WITH c, row
CALL db.create.setNodeVectorProperty(c, 'embedding', row.embedding)
"""



def connect():
        uri = config.env("NEO4J_URI", "bolt://localhost:7687")
        username = config.env("NEO4J_USERNAME", "neo4j")
        password = config.env("NEO4J_PASSWORD")

        if not password:
            raise SystemExit("Set NEO4J_PASSWORD in .env")
        driver = GraphDatabase.driver(uri, auth=(username, password))
        driver.verify_connectivity()
        return driver


def run(driver, query, **params):
    return driver.execute_query(query, parameters_=params).records


def embedder():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(config.load("pipeline")["models"]["embedding"])


def load():
    papers = config.read_jsonl(config.PAPERS)
    chunks = config.read_jsonl(config.CHUNKS)
    dimensions = int(config.load("pipeline")["models"]["dimensions"])
    model = embedder()
    with connect() as driver:
        for statement in SCHEMA:
            run(driver, statement)
        run(driver, "CREATE VECTOR INDEX chunk_vector IF NOT EXISTS FOR (c:Chunk) "
                    "ON (c.embedding) OPTIONS {indexConfig: {"
                    f"`vector.dimensions`: {dimensions}, "
                    "`vector.similarity_function`: 'cosine'}}")
        for query in (PAPERS, CITES):
            for start in range(0, len(papers), 100):
                run(driver, query, rows=papers[start:start + 100])
        for start in range(0, len(chunks), 64):
            batch = chunks[start:start + 64]
            vectors = model.encode([c["text"] for c in batch], normalize_embeddings=True)
            run(driver, CHUNKS,
                rows=[{**c, "embedding": v.tolist()} for c, v in zip(batch, vectors)])
            print(f"  embedded {start + len(batch)}/{len(chunks)}", end="\r")
    print(f"\nLoaded {len(papers)} papers and {len(chunks)} chunks")
