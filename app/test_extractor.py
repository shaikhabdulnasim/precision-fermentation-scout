
# import json
# from pathlib import Path

# from extractor import extract_evidence


# path = Path("data/papers.json")

# with open(path, encoding="utf-8") as file:
#     dataset = json.load(file)

# protein = dataset["protein"]

# paper = next(
#     p for p in dataset["papers"]
#     if p.get("abstract")
# )

# print("TARGET PROTEIN:", protein)

# print("\nPAPER:")
# print(paper["title"])

# print("\nORIGINAL ABSTRACT:")
# print(paper["abstract"])

# print("\nEXTRACTED EVIDENCE:")

# result = extract_evidence(paper, protein)

# print(json.dumps(result, indent=4))


import json

try:
    from .pubmed import fetch_papers
    from .extractor import extract_evidence
except ImportError:
    from pubmed import fetch_papers
    from extractor import extract_evidence


if __name__ == "__main__":
    protein = "beta-lactoglobulin"
    papers = fetch_papers(["9514124"])

    for paper in papers:
        print("\nTITLE:")
        print(paper["title"])
        print("\nABSTRACT:")
        print(paper["abstract"])
        result = extract_evidence(paper, protein)
        print("\nEXTRACTED EVIDENCE:")
        print(json.dumps(result, indent=4))
