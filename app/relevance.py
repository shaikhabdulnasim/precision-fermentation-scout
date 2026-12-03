"""Deterministic first-pass screening for target-protein production evidence."""

import re

try:
    from .pubmed import PROTEIN_SYNONYMS
except ImportError:  # Streamlit's ``streamlit run app/main.py`` execution path.
    from pubmed import PROTEIN_SYNONYMS

MICROBIAL_HOSTS = (
    "pichia pastoris", "komagataella phaffii", "komagataella pastoris",
    "saccharomyces cerevisiae", "escherichia coli", "e. coli",
    "bacillus subtilis", "bacillus", "aspergillus", "trichoderma",
    "yarrowia lipolytica", "kluyveromyces", "lactococcus lactis",
    "yeast", "bacteria", "fungus", "fungi", "microbial",
)
PRODUCTION_WORDS = re.compile(
    r"\b(express(?:ed|ing|ion)?|produc(?:ed|ing|tion)?|secret(?:ed|ion)?|"
    r"ferment(?:ed|ation|ing)?|heterologous|recombinant|cultivated)\b",
    re.IGNORECASE,
)
EXCLUSION_WORDS = re.compile(
    r"\b(allerg(?:y|ic|enicity|en)?|antigenicity|hypoallergenic|digestion|gastrointestinal|"
    r"sensitization|ige binding|transgenic cow|genetically modified cow)\b",
    re.IGNORECASE,
)
PURIFICATION_WORDS = re.compile(r"\b(purif(?:y|ied|ication)|chromatography|isolation)\b", re.I)
REVIEW_CONTEXT = re.compile(r"\b(review|general overview|physiological function|functional significance)\b", re.I)
NON_PRODUCTION_STUDY = re.compile(
    r"\b(aptamer|biosensor|aptasensor|sensor|antigenicity|allergenic|allergen|"
    r"epitope|hydrolysis|hydrolysate|digest|digestion|immune tolerance|elisa)\b", re.I
)
ANIMAL_EDITING = re.compile(
    r"\b(knockout cow|knockout cattle|gene.?edited cow|transgenic cow|"
    r"zinc.?finger nuclease|animal genome editing|genome.?edited animal)\b", re.I
)


def aliases_for(protein):
    normalized = " ".join(protein.casefold().split()).replace("β", "beta")
    compact = normalized.replace(" ", "-")
    for canonical, aliases in PROTEIN_SYNONYMS.items():
        canonical_norm = canonical.casefold().replace("β", "beta")
        choices = {" ".join(alias.casefold().split()).replace("β", "beta") for alias in aliases}
        if compact == canonical_norm or normalized in choices:
            return aliases
    return [protein]


def classify_relevance(paper, target_protein):
    title = paper.get("title") or ""
    abstract = paper.get("abstract") or ""
    text = f"{title}\n{abstract}"
    folded = text.casefold()
    aliases = aliases_for(target_protein)
    target_found = any(alias.casefold() in folded for alias in aliases)
    base = {"classification": "uncertain", "reason": "Evidence could not be classified confidently."}

    if not target_found:
        return {"classification": "irrelevant", "reason": "The title and abstract do not identify the target protein or a configured synonym."}

    microbial_hosts = [host for host in MICROBIAL_HOSTS if host in folded]
    production_evidence = bool(PRODUCTION_WORDS.search(text))
    linked_hosts = []
    for host in microbial_hosts:
        for match in re.finditer(re.escape(host), folded):
            context = folded[max(0, match.start() - 180): match.end() + 180]
            if PRODUCTION_WORDS.search(context):
                linked_hosts.append(host)
                break
    if linked_hosts and production_evidence:
        return {
            "classification": "relevant",
            "reason": "The paper names a microbial expression host and reports production, expression, secretion, or fermentation of the target protein.",
            "host_candidates": linked_hosts,
        }

    if not linked_hosts and ANIMAL_EDITING.search(text):
        return {"classification": "irrelevant", "reason": "The study concerns animal genome editing or animal-derived production, with no microbial expression host for the target."}

    # Generic references to a gene being expressed or a product being made are
    # not production evidence unless that language is close to the target.
    target_production = False
    for alias in aliases:
        for match in re.finditer(re.escape(alias.casefold()), folded):
            context = folded[max(0, match.start() - 100): match.end() + 100]
            if PRODUCTION_WORDS.search(context):
                target_production = True
                break
        if target_production:
            break

    if not linked_hosts and REVIEW_CONTEXT.search(text):
        return {"classification": "irrelevant", "reason": "The abstract describes a review or physiological discussion and does not provide microbial production evidence for the target."}

    if EXCLUSION_WORDS.search(text) and not linked_hosts:
        return {"classification": "irrelevant", "reason": "The target is discussed in an allergy, digestion, animal, or immune-study context without production evidence."}

    if NON_PRODUCTION_STUDY.search(text) and not linked_hosts:
        return {"classification": "irrelevant", "reason": "The study focuses on sensing, antigenicity, digestion, or immune function rather than microbial production of the target."}

    if target_production:
        return {"classification": "partial", "reason": "The paper reports target-protein production or expression, but the microbial production host is not established in the title or abstract."}

    if production_evidence and not microbial_hosts:
        return {"classification": "irrelevant", "reason": "Production-related wording is not linked to the target protein, and no microbial production host is established."}

    if PURIFICATION_WORDS.search(text):
        return {"classification": "partial", "reason": "The paper discusses purification of the target, but the abstract does not establish a microbial production host."}

    return base
