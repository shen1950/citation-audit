# -*- coding: utf-8 -*-
"""Synthetic Crossref / OpenAlex payloads for offline unit tests.

Every DOI here uses the 10.5555 test prefix and is invented for this test
suite; none of these records exist in the real Crossref or OpenAlex databases.
The payload shapes mirror real API responses closely enough to exercise the
normalisation, field comparison and retraction logic without any network I/O.
"""

import urllib.parse

CROSSREF_DOI_URL = "https://api.crossref.org/works/"
CROSSREF_SEARCH_URL = "https://api.crossref.org/works"
OPENALEX_DOI_URL = "https://api.openalex.org/works/doi:"

DOI_ALPHA = "10.5555/ca.2015.alpha"
DOI_BETA = "10.5555/ca.2019.beta"
DOI_GAMMA = "10.5555/ca.2020.gamma"
DOI_RETRACTED = "10.5555/ca.2018.retracted"
DOI_OPENALEX = "10.5555/ca.2021.openalex"
DOI_UNRELATED_1 = "10.5555/ca.unrelated.1"
DOI_UNRELATED_2 = "10.5555/ca.unrelated.2"
DOI_UNRELATED_3 = "10.5555/ca.unrelated.3"


def cr_message(doi, title, authors, year, container, volume="", issue="", pages="",
               work_type="journal-article", **extra):
    msg = {
        "DOI": doi,
        "title": [title] if isinstance(title, str) else list(title),
        "author": [
            {"given": given, "family": family,
             "sequence": "first" if idx == 0 else "additional"}
            for idx, (given, family) in enumerate(authors)
        ],
        "issued": {"date-parts": [[year, 1, 1]]},
        "container-title": [container],
        "type": work_type,
    }
    if volume:
        msg["volume"] = volume
    if issue:
        msg["issue"] = issue
    if pages:
        msg["page"] = pages
    msg.update(extra)
    return msg


MESSAGES = {
    DOI_ALPHA: cr_message(
        DOI_ALPHA, "Deep learning for citation auditing",
        [("Yann", "LeCun"), ("Yoshua", "Bengio")],
        2015, "Nature", "521", "7553", "436-444",
    ),
    DOI_BETA: cr_message(
        DOI_BETA, "Retrieval augmented generation for knowledge intensive tasks",
        [("Patrick", "Lewis")],
        2019, "NeurIPS", "32", "", "1-12",
    ),
    DOI_GAMMA: cr_message(
        DOI_GAMMA, "Graph neural networks for molecular property prediction",
        [("John", "Smyth"), ("Ada", "Doe")],
        2020, "Journal of Chemical Information and Modeling", "60", "4", "1200-1210",
    ),
    DOI_RETRACTED: cr_message(
        DOI_RETRACTED, "RETRACTED: Clinical efficacy of an unverified therapy",
        [("Andrew", "Wakefield")],
        2018, "The Lancet", "392", "10151", "100-110",
        **{"updated-by": [{
            "DOI": "10.5555/ca.2019.retraction-notice",
            "type": "retraction",
            "label": "Retraction",
            "source": "retraction-watch",
        }]},
    ),
    DOI_OPENALEX: cr_message(
        DOI_OPENALEX, "OpenAlex flagged study of interest",
        [("Bob", "Smith")],
        2021, "Science", "372", "6540", "1-9",
    ),
    DOI_UNRELATED_1: cr_message(
        DOI_UNRELATED_1, "Classical error correction in digital systems",
        [("Carl", "Clarke")],
        2012, "IEEE Transactions on Information Theory", "58", "3", "1-10",
    ),
    DOI_UNRELATED_2: cr_message(
        DOI_UNRELATED_2, "Topological phases of matter in optical lattices",
        [("Dana", "Diaz")],
        2016, "Physical Review Letters", "116", "5", "050401",
    ),
    DOI_UNRELATED_3: cr_message(
        DOI_UNRELATED_3, "Surface chemistry of metal oxides",
        [("Evan", "Evans")],
        2018, "Langmuir", "34", "2", "300-310",
    ),
}

# keyword -> candidate work DOIs returned by fake Crossref bibliographic search
SEARCH_INDEX = {
    "deep learning for citation auditing": [DOI_ALPHA, DOI_UNRELATED_1],
    "quantum error correction with surface codes": [
        DOI_UNRELATED_1, DOI_UNRELATED_2, DOI_UNRELATED_3,
    ],
    "retrieval augmented generation for knowledge intensive tasks": [DOI_BETA],
}

OPENALEX_FLAGS = {
    DOI_ALPHA: False,
    DOI_BETA: False,
    DOI_GAMMA: False,
    DOI_RETRACTED: False,  # Crossref already flags it; OpenAlex is not queried
    DOI_OPENALEX: True,
    DOI_UNRELATED_1: False,
    DOI_UNRELATED_2: False,
    DOI_UNRELATED_3: False,
}


def _norm_doi(value):
    return (value or "").strip().lower()


class FakeClient:
    """Drop-in replacement for NetworkClient backed by the dictionaries above."""

    def __init__(self, doi_status_override=None):
        self.calls = []
        self.doi_status_override = doi_status_override or {}

    def get_json(self, url, params=None):
        self.calls.append((url, dict(params or {})))
        if url.startswith(CROSSREF_DOI_URL):
            raw = urllib.parse.unquote(url[len(CROSSREF_DOI_URL):])
            doi = _norm_doi(raw)
            if doi in self.doi_status_override:
                return self.doi_status_override[doi], None
            if doi not in MESSAGES:
                return 404, None
            return 200, {"status": "ok", "message-type": "work", "message": MESSAGES[doi]}
        if url == CROSSREF_SEARCH_URL:
            query = ((params or {}).get("query.bibliographic") or "").lower()
            for keyword, dois in SEARCH_INDEX.items():
                if keyword in query:
                    items = [MESSAGES[d] for d in dois if d in MESSAGES]
                    return 200, {
                        "status": "ok",
                        "message-type": "work-list",
                        "message": {"items": items, "total-results": len(items)},
                    }
            return 200, {"status": "ok", "message-type": "work-list",
                         "message": {"items": [], "total-results": 0}}
        if url.startswith(OPENALEX_DOI_URL):
            raw = urllib.parse.unquote(url[len(OPENALEX_DOI_URL):])
            doi = _norm_doi(raw)
            if doi not in OPENALEX_FLAGS:
                return 404, None
            return 200, {"id": "https://openalex.org/W0000000000", "doi": "https://doi.org/" + doi,
                         "is_retracted": OPENALEX_FLAGS[doi]}
        raise AssertionError("unexpected URL in FakeClient: " + url)
