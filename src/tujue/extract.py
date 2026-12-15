"""Stage 4: extract methods from abstracts with a language model, resolve, and store."""
import hashlib
import json
import re

from . import config, graph, llm

PROMPT = """You read one research paper abstract and list the methods it mentions.
A method is a named model, architecture, algorithm or training technique.
Do not list datasets, tasks, metrics or generic words such as "neural network".
For each method give:
- name: as written in the text
- relation: PROPOSES (this paper introduces it), USES, BUILDS_ON (it is the
  foundation of this paper's work) or COMPARES_AGAINST (it is a baseline)
- quote: an exact substring of the abstract that supports the relation
- confidence: 0 to 1

Title: {title}
Abstract: {abstract}"""


def schema(relations):
    item = {"type": "object",
            "properties": {"name": {"type": "string"},
                           "relation": {"type": "string", "enum": relations},
                           "quote": {"type": "string"},
                           "confidence": {"type": "number"}},
            "required": ["name", "relation", "quote", "confidence"]}
    return {"type": "object", "properties": {"methods": {"type": "array", "items": item}},
            "required": ["methods"]}


def squash(text):
    return " ".join(text.split()).lower()


def validate(items, abstract, relations, min_confidence):
    """Keep only well-formed items whose quote really is in the abstract."""
    kept = []
    for item in items:
        try:
            name, relation = item["name"].strip(), item["relation"]
            quote, confidence = item["quote"].strip(), float(item["confidence"])
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if (2 <= len(name) <= 80 and relation in relations and quote
                and squash(quote) in squash(abstract) and min_confidence <= confidence <= 1):
            kept.append({"name": name, "relation": relation, "quote": quote,
                         "confidence": confidence})
    return kept


def key(name):
    """Normal form used to match spellings: case, hyphens and spacing ignored."""
    name = re.sub(r"\s*\([^)]*\)\s*$", "", name)      # drop a trailing "(ABC)"
    return re.sub(r"[^a-z0-9+]", "", name.lower())


def resolver(aliases):
    """Return a function that maps any spelling to one canonical name."""
    known = {}
    for canonical, others in aliases.items():
        for name in [canonical, *others]:
            known[key(name)] = canonical

    def resolve(name):
        return known.setdefault(key(name), re.sub(r"\s*\([^)]*\)\s*$", "", name))

    return resolve


def cache_path(model, relations, prompt):
    digest = hashlib.sha256(f"{model}\n{relations}\n{prompt}".encode()).hexdigest()
    return config.CACHE / "extract" / f"{digest}.json"


def ask_model(model, paper, relations):
    """Ask the model, retrying bad JSON. Results are cached by model and input.

    model is the local model name: its cached answers are reused even when
    Ollama is not running.
    """
    prompt = PROMPT.format(title=paper["title"], abstract=paper["abstract"])
    path = cache_path(model, relations, prompt)
    if not path.exists():
        path = cache_path(llm.backend()[1], relations, prompt)
    if path.exists():
        return json.loads(path.read_text("utf-8"))
    for _ in range(3):
        reply = llm.chat(prompt, schema=schema(relations), seed=7)
        try:
            items = json.loads(reply)["methods"]
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items), "utf-8")
        return items
    print(f"  no valid answer for: {paper['title']}")
    return []


def dry_run(papers, pipeline):
    """Print how many papers still need a model call and a rough token count."""
    relations = pipeline["extraction"]["relations"]
    models = pipeline["models"]
    names = [n for n in (models["llm"], models["hf_llm"], config.env("AZURE_DEPLOYMENT")) if n]
    todo, tokens_in = 0, 0
    for paper in papers:
        prompt = PROMPT.format(title=paper["title"], abstract=paper["abstract"])
        if any(cache_path(n, relations, prompt).exists() for n in names):
            continue
        todo += 1
        tokens_in += (len(prompt) + len(json.dumps(schema(relations)))) // 4
    cached = [len(f.read_text("utf-8")) // 4 for f in (config.CACHE / "extract").glob("*.json")]
    per_answer = sum(cached) // len(cached) if cached else 300
    print(f"{len(papers)} papers selected, {len(papers) - todo} already cached, {todo} to extract")
    print(f"About {tokens_in:,} input and {todo * per_answer:,} output tokens "
          f"(~{per_answer} per answer, from {'cached answers' if cached else 'a default'}).")
    print("Multiply by your provider's price per token. Retries can add up to 3x.")


def extract(limit=None, dry=False):
    pipeline = config.load("pipeline")
    rules = pipeline["extraction"]
    relations = rules["relations"]
    resolve = resolver(pipeline["aliases"])
    papers = [p for p in config.read_jsonl(config.PAPERS) if p["abstract"]]
    papers.sort(key=lambda p: (not p["seed"], p["id"]))
    if dry:
        return dry_run(papers[:limit], pipeline)
    with graph.connect() as driver:
        for count, paper in enumerate(papers[:limit], 1):
            items = validate(ask_model(pipeline["models"]["llm"], paper, relations),
                             paper["abstract"], relations, rules["min_confidence"])
            for item in items:
                # item["relation"] is limited to the configured list by validate().
                graph.run(driver, f"""
                    MATCH (p:Paper {{id: $paper}})
                    MERGE (m:Method {{name: $canonical}})
                    SET m.aliases = CASE WHEN $name IN coalesce(m.aliases, [])
                        THEN m.aliases ELSE coalesce(m.aliases, []) + $name END
                    MERGE (p)-[r:{item["relation"]}]->(m)
                    SET r.quote = $quote, r.confidence = $confidence,
                        r.chunk_id = $chunk""",
                          paper=paper["id"], canonical=resolve(item["name"]),
                          name=item["name"], quote=item["quote"],
                          confidence=item["confidence"], chunk=f"{paper['id']}:abstract:0")
            print(f"  {count}/{len(papers[:limit])} {len(items)} methods: {paper['title'][:60]}")
