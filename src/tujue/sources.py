"""Clients for Semantic Scholar, OpenAlex and arXiv, with caching and rate limits."""
import hashlib
import json
import time
import xml.etree.ElementTree as ET

import requests

from . import config

S2 = "https://api.semanticscholar.org/graph/v1/paper/batch"
S2_FIELDS = "title,abstract,year,venue,authors,externalIds,references.paperId"
ATOM = "{http://www.w3.org/2005/Atom}"
_last_call = {}


def _request(source, interval, method, url, **kwargs):
    """Space out calls per source and retry when throttled."""
    for attempt in range(6):
        wait = _last_call.get(source, 0) + interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        response = requests.request(method, url, timeout=60, **kwargs)
        _last_call[source] = time.monotonic()
        if response.status_code not in (429, 500, 502, 503, 504):
            return response
        print(f"  {source} returned {response.status_code}, retrying ...")
        time.sleep(5 * 2 ** attempt)
    response.raise_for_status()
    return response


def _cached(key, produce):
    path = config.CACHE / (hashlib.sha256(key.encode()).hexdigest() + ".json")
    if path.exists():
        return json.loads(path.read_text("utf-8"))
    value = produce()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), "utf-8")
    return value


def s2_batch(ids):
    """Return one record (or None) per ID. IDs look like ARXIV:1706.03762."""
    key = config.env("S2_API_KEY")
    results = []
    for start in range(0, len(ids), 20):   # small batches keep responses in limits
        part = ids[start:start + 20]

        def fetch(part=part):
            response = _request("s2", 1.5, "POST", S2, params={"fields": S2_FIELDS},
                                json={"ids": part},
                                headers={"x-api-key": key} if key else {})
            response.raise_for_status()
            return response.json()

        results += _cached("s2:" + S2_FIELDS + ",".join(part), fetch)
        print(f"  Semantic Scholar {min(start + 20, len(ids))}/{len(ids)}")
    return results


def openalex_work(doi):
    """Single-work lookup by DOI. Returns {} when OpenAlex has no match."""
    key = config.env("OPENALEX_API_KEY")

    def fetch():
        response = _request("openalex", 0.2, "GET",
                            f"https://api.openalex.org/works/doi:{doi}",
                            params={"api_key": key} if key else {})
        if response.status_code == 404:
            return {}
        if not response.ok:   # do not echo the URL: it contains the key
            raise SystemExit(f"OpenAlex error {response.status_code}. Check OPENALEX_API_KEY.")
        work = response.json()
        topic = work.get("primary_topic") or {}
        venue = ((work.get("primary_location") or {}).get("source") or {})
        return {"openalex_id": work.get("id"),
                "area": (topic.get("subfield") or {}).get("display_name"),
                "venue": venue.get("display_name")}

    return _cached("openalex:" + doi.lower(), fetch)


def parse_atom(text):
    found = {}
    for entry in ET.fromstring(text).findall(ATOM + "entry"):
        arxiv_id = entry.findtext(ATOM + "id", "").split("/abs/")[-1].rsplit("v", 1)[0]
        found[arxiv_id] = {
            "title": " ".join(entry.findtext(ATOM + "title", "").split()),
            "abstract": " ".join(entry.findtext(ATOM + "summary", "").split()),
        }
    return found


def arxiv_metadata(ids):
    found = {}
    for start in range(0, len(ids), 100):
        part = ids[start:start + 100]

        def fetch(part=part):
            response = _request("arxiv", 3.5, "GET", "https://export.arxiv.org/api/query",
                                params={"id_list": ",".join(part), "max_results": len(part)})
            response.raise_for_status()
            return parse_atom(response.text)

        found.update(_cached("arxiv:" + ",".join(part), fetch))
    return found


def arxiv_pdf(arxiv_id):
    path = config.CACHE / "pdf" / (arxiv_id.replace("/", "_") + ".pdf")
    if not path.exists():
        response = _request("arxiv", 3.5, "GET", f"https://export.arxiv.org/pdf/{arxiv_id}")
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
    return path
