
"""Fill in citations for seed papers that Semantic Scholar returned no references for.



Looks for the titles of other corpus papers in the reference section of the PDF.

"""

import re



from pypdf import PdfReader



from . import config, graph



EDGES = """

UNWIND $targets AS target

MATCH (p:Paper {id: $id}), (q:Paper {id: target})

MERGE (p)-[r:CITES]->(q)

ON CREATE SET r.source = 'pdf title match'

"""





def squash(text):

    """Letters and digits only, so line breaks and hyphenation do not matter."""

    return re.sub(r"[^a-z0-9]", "", text.lower())





def match_titles(text, paper, papers, min_length=25):

    start = re.search(r"\bReferences\b", text)

    body = squash(text[start.end():] if start else "")

    return sorted(

        other["id"] for other in papers

        if other["id"] != paper["id"]

        and (other["year"] or 0) <= (paper["year"] or 9999)

        and len(squash(other["title"])) >= min_length   # short titles match by chance

        and squash(other["title"]) in body)





def main():

    papers = list(config.read_jsonl(config.PAPERS))

    found = {}

    for paper in papers:

        if not (paper["seed"] and paper["arxiv_id"] and not paper["cites"]):

            continue

        pdf = config.CACHE / "pdf" / (paper["arxiv_id"].replace("/", "_") + ".pdf")

        if not pdf.exists():

            print(f"{paper['title']}: no PDF at {pdf}")

            continue

        text = "\n".join(page.extract_text() or "" for page in PdfReader(pdf).pages)

        paper["cites"] = found[paper["id"]] = match_titles(text, paper, papers)

        print(f"{paper['title']} ({paper['year']}): "

              f"{len(paper['cites'])} corpus papers found in references")

    if not found:

        return print("Nothing to add.")

    with graph.connect() as driver:

        for paper_id, targets in found.items():

            graph.run(driver, EDGES, id=paper_id, targets=targets)

    config.write_jsonl(config.PAPERS, papers)





if __name__ == "__main__":

    main()

