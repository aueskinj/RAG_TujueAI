"""Stage 5: demo queries, hybrid retrieval and cited answers."""
import re

from . import config, graph
from .extract import resolver

HIT = """
MATCH (p:Paper)-[:HAS_CHUNK]->(c) WHERE c.id IN $ids
RETURN c.id AS id, c.text AS text, c.location AS location, p.id AS paper,
       p.title AS title, p.year AS year, p.arxiv_id AS arxiv_id
"""


def fuse(rankings, k=60):
    """Reciprocal rank fusion of several ordered ID lists."""
    scores = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0) + 1 / (k + rank)
    return sorted(scores, key=lambda i: (-scores[i], i))


def search(driver, question, top=6):
    """Vector search plus keyword search over chunks."""
    prefix = "Represent this sentence for searching relevant passages: "
    vector = graph.embedder().encode(prefix + question, normalize_embeddings=True).tolist()
    words = " ".join(re.findall(r"[A-Za-z0-9]+", question)).lower()  # no query syntax
    semantic = graph.run(driver, "CALL db.index.vector.queryNodes('chunk_vector', 20, $v) "
                                 "YIELD node RETURN node.id AS id", v=vector)
    keyword = graph.run(driver, "CALL db.index.fulltext.queryNodes('chunk_text', $q, "
                                "{limit: 20}) YIELD node RETURN node.id AS id",
                        q=words) if words else []
    ids = fuse([[r["id"] for r in semantic], [r["id"] for r in keyword]])[:top]
    found = {r["id"]: r.data() for r in graph.run(driver, HIT, ids=ids)}
    return [found[i] for i in ids if i in found]


def find_paper(driver, text):
    rows = graph.run(driver, """
        MATCH (p:Paper) WHERE p.arxiv_id = $t OR toLower(p.title) CONTAINS toLower($t)
        RETURN p.id AS id, p.title AS title ORDER BY p.seed DESC, size(p.title) LIMIT 1""",
                     t=text)
    if not rows:
        raise SystemExit(f"No paper matches: {text}")
    return rows[0]


def path(start, end):
    """Shortest citation chain from an older paper to a newer one."""
    with graph.connect() as driver:
        old, new = find_paper(driver, start), find_paper(driver, end)
        if old["id"] == new["id"]:
            raise SystemExit("Both names match the same paper.")
        rows = graph.run(driver, """
            MATCH (a:Paper {id: $old}), (b:Paper {id: $new})
            MATCH route = shortestPath((b)-[:CITES*..8]->(a))
            RETURN [n IN nodes(route) | n.title + ' (' + toString(n.year) + ')'] AS titles""",
                         old=old["id"], new=new["id"])
        if not rows:
            return print("No citation path of up to 8 steps in this corpus.")
        print("\n  is cited by\n".join(reversed(rows[0]["titles"])))


def introduced(method):
    resolve = resolver(
        config.load("pipeline")["aliases"])
    with graph.connect() as driver:
        rows = graph.run(driver, """
            MATCH (p:Paper)-[r:PROPOSES]->(m:Method) WHERE toLower(m.name) = toLower($m)
            RETURN p.title AS title, p.year AS year, r.quote AS quote ORDER BY year""",
                         m=resolve(method))
    if not rows:
        return print("No paper in this corpus was extracted as proposing it.")
    for r in rows:
        print(f"{r['year']}  {r['title']}\n      \"{r['quote']}\"")


def cooccur(method):
    resolve = resolver(
        config.load("pipeline")["aliases"])
    with graph.connect() as driver:
        rows = graph.run(driver, """
            MATCH (m:Method)<--(p:Paper)-->(other:Method)
            WHERE toLower(m.name) = toLower($m) AND other <> m
            RETURN other.name AS name, count(DISTINCT p) AS papers
            ORDER BY papers DESC, name LIMIT 15""", m=resolve(method))
    for r in rows:
        print(f"{r['papers']:4}  {r['name']}")
    if not rows:
        print("No co-occurring methods found. Has the extract stage run?")


def bad_citations(answer, count):
    """Citation numbers in the answer that point to no source."""
    used = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
    return sorted(n for n in used if not 1 <= n <= count), bool(used)


def ask(question):
    import ollama
    with graph.connect() as driver:
        hits = search(driver, question)
        if not hits:
            return print("Nothing found. Has the load stage run?")
        links = graph.run(driver, """
            MATCH (a:Paper)-[:CITES]->(b:Paper) WHERE a.id IN $ids AND b.id IN $ids
            RETURN a.title + ' cites ' + b.title AS fact""", ids=[h["paper"] for h in hits])
    context = "\n\n".join(f"[{i}] {h['title']} ({h['year']}), {h['location']}\n{h['text']}"
                          for i, h in enumerate(hits, 1))
    facts = "\n".join(r["fact"] for r in links) or "none"
    prompt = ("Answer using only the sources. Cite each claim as [number]. "
              "If the sources do not answer, say so.\n\n"
              f"{context}\n\nCitation links:\n{facts}\n\nQuestion: {question}")
    client = ollama.Client(host=config.env("OLLAMA_HOST", "http://localhost:11434"))
    answer = client.chat(model=config.load("pipeline")["models"]["llm"], think=False,
                         messages=[{"role": "user", "content": prompt}],
                         options={"temperature": 0, "num_ctx": 8192}).message.content
    print(answer + "\n\nSources:")
    for i, h in enumerate(hits, 1):
        link = f"https://arxiv.org/abs/{h['arxiv_id']}" if h["arxiv_id"] else ""
        print(f"[{i}] {h['title']} ({h['year']}), {h['location']} {link}")
    invalid, any_cited = bad_citations(answer, len(hits))
    if invalid or not any_cited:
        print("\nWARNING: citations are missing or invalid. Check the answer by hand.")
