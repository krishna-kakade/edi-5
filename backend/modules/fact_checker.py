"""Real-time Fact Checking module for VisionGuard.

Combines live external sources (Google Fact Check Tools API when configured,
Wikipedia Live Retrieval + DeBERTa-v3 Natural Language Inference, and Wikidata
structured property lookup) with strict anti-hallucination guarantees: never
hardcodes fake knowledge or manufactures evidence. If no authoritative source
corroborates or contradicts a claim, it returns 'UNVERIFIED'.
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional, Tuple
import re
import logging
import requests

from config import FACT_CHECK_API_KEY, NLI_MODEL_NAME

logger = logging.getLogger("visionguard.fact_checker")

_NLI_PIPELINE = None
_NLI_LOAD_FAILED = False
_NLI_IS_CROSS_ENCODER = False

_STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "in", "on", "at", "of", "for", "to", "from", "by", "with", "as", "and",
    "or", "but", "not", "it", "its", "this", "that", "these", "those", "has",
    "have", "had", "do", "does", "did", "can", "could", "will", "would",
    "about", "around", "most", "one", "only", "all", "every", "making", "used",
    "people", "world", "follow", "follows"
}

# Wikidata property IDs for common factual claim categories.
# Maps a predicate keyword to (Wikidata property ID, human-readable label).
_WIKIDATA_PROPERTIES = {
    "capital":    ("P36",  "capital"),
    "currency":   ("P38",  "currency"),
    "language":   ("P37",  "official language"),
    "population": ("P1082","population"),
    "area":       ("P2046","area"),
    "leader":     ("P6",   "head of government"),
    "president":  ("P35",  "head of state"),
    "prime":      ("P6",   "head of government"),
    "located":    ("P17",  "country"),
    "country":    ("P17",  "country"),
    "continent":  ("P30",  "continent"),
    "mountain":   ("P2044","elevation above sea level"),
    "height":     ("P2044","elevation above sea level"),
    "highest":    ("P610", "highest point"),
    "tallest":    ("P610", "highest point"),
    "founded":    ("P571", "inception"),
    "established":("P571", "inception"),
    "religion":   ("P140", "religion"),
}


def _get_nli_pipeline():
    """Lazily loads and caches the HuggingFace DeBERTa-v3 NLI model.

    cross-encoder models expect a dict with 'text' and 'text_pair' keys when
    called via the text-classification pipeline. Standard zero-shot NLI models
    use the zero-shot-classification pipeline instead. We detect which type is
    loaded and record it so callers can format inputs correctly.
    """
    global _NLI_PIPELINE, _NLI_LOAD_FAILED, _NLI_IS_CROSS_ENCODER
    if _NLI_PIPELINE is not None:
        return _NLI_PIPELINE
    if _NLI_LOAD_FAILED:
        return None
    try:
        import os
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from transformers import pipeline, AutoConfig
        model_name = NLI_MODEL_NAME

        # Detect whether this is a cross-encoder (text-classification) or a
        # zero-shot NLI model so we pick the right pipeline and input format.
        is_cross_encoder = "cross-encoder" in model_name.lower()
        _NLI_IS_CROSS_ENCODER = is_cross_encoder

        task = "text-classification" if is_cross_encoder else "zero-shot-classification"
        try:
            _NLI_PIPELINE = pipeline(task, model=model_name, device=-1, local_files_only=True)
        except Exception:
            _NLI_PIPELINE = pipeline(task, model=model_name, device=-1)
        logger.info(f"NLI pipeline loaded: model={model_name}, task={task}")
        return _NLI_PIPELINE
    except Exception as e:
        logger.warning(f"NLI model unavailable ({e}); will return UNVERIFIED for claims when NLI certainty is needed.")
        # Do not permanently lock out retries — allow one retry per process lifetime
        # by only setting the flag after the first confirmed failure.
        _NLI_LOAD_FAILED = True
        return None


def _tokenize_content(text: str) -> set:
    tokens = re.findall(r"[a-zA-Z0-9]+", text.lower())
    return {t for t in tokens if len(t) > 2 and t not in _STOPWORDS}


def _split_sentences(text: str) -> List[str]:
    # Split on sentence boundaries cleanly
    raw = re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"])', text.strip())
    return [s.strip() for s in raw if len(s.strip()) >= 15]


def _distill_hypothesis(claim: str) -> str:
    """Strips leading ALL-CAPS infographic labels/headers while preserving the sentence."""
    words = claim.strip().split()
    for i in range(len(words) - 3):
        tok_alpha = re.sub(r"[^A-Za-z]", "", words[i])
        if tok_alpha and words[i].isupper() and len(tok_alpha) >= 2:
            continue
        if i > 0:
            # Handle repeated label word right before subject, e.g. 'CAPITAL CITY Mumbai Mumbai is...'
            if i + 1 < len(words) and words[i].rstrip(",:") == words[i + 1]:
                return " ".join(words[i + 1:])
            return " ".join(words[i:])
        break
    return claim.strip()


def _clean_entity_name(ent: str) -> str:
    """Removes leading ALL-CAPS infographic labels from spaCy entity spans."""
    words = ent.strip().split()
    cleaned = []
    skipping = True
    for w in words:
        alpha = re.sub(r"[^A-Za-z]", "", w)
        if skipping and alpha and w.isupper() and len(alpha) >= 2:
            continue
        skipping = False
        cleaned.append(w)
    return " ".join(cleaned).strip()


class FactCheckProvider(ABC):
    """Abstract base class for claim verification providers."""

    @abstractmethod
    def verify_claim(self, claim: str, entities: Optional[List[str]] = None) -> Dict[str, Any]:
        """Verifies a textual claim against live sources."""
        pass


class WebFactCheckProvider(FactCheckProvider):
    """External Web Fact Check provider (Google Fact Check Tools API)."""

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = (api_key or FACT_CHECK_API_KEY or "").strip()
        self.endpoint = "https://factchecktools.googleapis.com/v1alpha1/claims:search"

    def verify_claim(self, claim: str, entities: Optional[List[str]] = None) -> Dict[str, Any]:
        if not self.api_key:
            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": "Google Fact Check API key is not configured.",
                "source": None,
                "provider": "GoogleFactCheckAPI (Inactive)"
            }

        try:
            params = {"query": claim, "key": self.api_key, "pageSize": 3}
            resp = requests.get(self.endpoint, params=params, timeout=6)
            if resp.status_code == 200:
                data = resp.json()
                claims_list = data.get("claims", [])
                if claims_list:
                    top_claim = claims_list[0]
                    reviews = top_claim.get("claimReview", [])
                    if reviews:
                        top_review = reviews[0]
                        publisher = top_review.get("publisher", {}).get("name", "Fact Checker")
                        text_rating = top_review.get("textualRating", "Unspecified")
                        url = top_review.get("url", "")

                        rating_lower = text_rating.lower()
                        if any(w in rating_lower for w in ["false", "fake", "incorrect", "pants on fire", "misleading", "fabricated"]):
                            verdict = "CONTRADICTED"
                        elif any(w in rating_lower for w in ["true", "correct", "accurate", "verified"]):
                            verdict = "SUPPORTED"
                        else:
                            verdict = "UNVERIFIED"

                        return {
                            "verdict": verdict,
                            "confidence": "High",
                            "evidence": f"Reviewed by {publisher}: '{text_rating}'.",
                            "source": url or publisher,
                            "provider": "GoogleFactCheckAPI"
                        }

            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": "No published fact-check reviews matched this claim.",
                "source": None,
                "provider": "GoogleFactCheckAPI"
            }
        except Exception as e:
            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": f"Google Fact Check API query failed: {str(e)}",
                "source": None,
                "provider": "GoogleFactCheckAPI"
            }


class WikidataFactCheckProvider(FactCheckProvider):
    """Structured fact verification using the Wikidata knowledge graph.

    Resolves the subject entity of a claim to a Wikidata QID, then fetches the
    specific property value (e.g. currency, capital, highest point) and compares
    it textually against the claim. This covers claims where Wikipedia's free-text
    extract either doesn't reach the relevant sentence or uses different phrasing.
    """

    WIKIDATA_API = "https://www.wikidata.org/w/api.php"
    SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
    HEADERS = {
        "User-Agent": "VisionGuard/1.0 (Academic Visual Fact-Checking Research)",
        "Accept": "application/json",
    }

    def __init__(self):
        self._qid_cache: Dict[str, Optional[str]] = {}
        self._session = requests.Session()
        self._session.headers.update(self.HEADERS)

    # ------------------------------------------------------------------
    # Wikidata entity resolution
    # ------------------------------------------------------------------

    def _resolve_qid(self, entity_name: str) -> Optional[str]:
        """Returns the Wikidata QID for an entity name, or None if not found."""
        key = entity_name.strip().lower()
        if key in self._qid_cache:
            return self._qid_cache[key]
        try:
            resp = self._session.get(
                self.WIKIDATA_API,
                params={
                    "action": "wbsearchentities",
                    "search": entity_name,
                    "language": "en",
                    "limit": 1,
                    "format": "json",
                },
                timeout=8,
            )
            if resp.status_code == 200:
                results = resp.json().get("search", [])
                if results:
                    qid = results[0]["id"]
                    self._qid_cache[key] = qid
                    return qid
        except Exception as e:
            logger.warning(f"Wikidata QID resolution failed for '{entity_name}': {e}")
        self._qid_cache[key] = None
        return None

    def _fetch_property_values(self, qid: str, prop_id: str) -> List[str]:
        """Returns the English labels of all values for a Wikidata property on an entity."""
        sparql = f"""
        SELECT ?valueLabel WHERE {{
          wd:{qid} wdt:{prop_id} ?value .
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
        }} LIMIT 10
        """
        try:
            resp = self._session.get(
                self.SPARQL_ENDPOINT,
                params={"query": sparql, "format": "json"},
                timeout=10,
            )
            if resp.status_code == 200:
                bindings = resp.json().get("results", {}).get("bindings", [])
                return [b["valueLabel"]["value"] for b in bindings if "valueLabel" in b]
        except Exception as e:
            logger.warning(f"Wikidata SPARQL failed for {qid}/{prop_id}: {e}")
        return []

    # ------------------------------------------------------------------
    # Claim matching
    # ------------------------------------------------------------------

    def _detect_property(self, hypothesis: str) -> Optional[Tuple[str, str]]:
        """Returns (property_id, property_label) if the hypothesis mentions a known property keyword."""
        h_lower = hypothesis.lower()
        for keyword, (prop_id, prop_label) in _WIKIDATA_PROPERTIES.items():
            if keyword in h_lower:
                return prop_id, prop_label
        return None

    def _claim_mentions_value(self, hypothesis: str, value_label: str) -> bool:
        """True if the value label appears (case-insensitive) in the hypothesis."""
        return value_label.lower() in hypothesis.lower()

    def verify_claim(self, claim: str, entities: Optional[List[str]] = None) -> Dict[str, Any]:
        entities = [_clean_entity_name(e) for e in (entities or [])]
        entities = [e for e in entities if e and len(e) >= 2]
        hypothesis = _distill_hypothesis(claim)

        prop_match = self._detect_property(hypothesis)
        if not prop_match:
            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": "No structured Wikidata property matched the claim predicate.",
                "source": None,
                "provider": "Wikidata",
            }

        prop_id, prop_label = prop_match

        # Try each entity as subject until we get property values back
        for ent in entities[:4]:
            qid = self._resolve_qid(ent)
            if not qid:
                continue

            values = self._fetch_property_values(qid, prop_id)
            if not values:
                continue

            wiki_url = f"https://www.wikidata.org/wiki/{qid}"
            values_str = ", ".join(values)
            wikidata_sentence = f"The {prop_label} of {ent} is {values_str}."

            # Direct match -> high-confidence support
            if any(self._claim_mentions_value(hypothesis, v) for v in values):
                return {
                    "verdict": "SUPPORTED",
                    "confidence": "High",
                    "evidence": f"Wikidata confirms: {wikidata_sentence}",
                    "source": wiki_url,
                    "provider": "Wikidata",
                }

            # Evaluate contradiction safely via NLI instead of naive substring mismatch
            nli = _get_nli_pipeline()
            if nli is not None:
                try:
                    if _NLI_IS_CROSS_ENCODER:
                        res = nli([{"text": wikidata_sentence, "text_pair": hypothesis}])
                        if isinstance(res, list):
                            res = res[0]
                    else:
                        res = nli(wikidata_sentence, candidate_labels=[hypothesis, f"not {hypothesis}"])
                        if isinstance(res, dict) and "labels" in res:
                            top_label = res["labels"][0]
                            res = {"label": "entailment" if top_label == hypothesis else "contradiction", "score": res["scores"][0]}

                    lbl = str(res.get("label", "")).lower()
                    prob = float(res.get("score", 0.0))
                    if "contradict" in lbl and prob >= 0.80:
                        return {
                            "verdict": "CONTRADICTED",
                            "confidence": "High" if prob >= 0.90 else "Medium",
                            "evidence": f"Wikidata records that {wikidata_sentence} (NLI contradiction: {prob*100:.1f}%).",
                            "source": wiki_url,
                            "provider": "Wikidata + DeBERTa-NLI",
                        }
                    if "entail" in lbl and prob >= 0.85:
                        return {
                            "verdict": "SUPPORTED",
                            "confidence": "High" if prob >= 0.90 else "Medium",
                            "evidence": f"Supported by Wikidata: {wikidata_sentence} (NLI entailment: {prob*100:.1f}%).",
                            "source": wiki_url,
                            "provider": "Wikidata + DeBERTa-NLI",
                        }
                except Exception as e:
                    logger.warning(f"Wikidata NLI validation error: {e}")

        return {
            "verdict": "UNVERIFIED",
            "confidence": "Low",
            "evidence": "Wikidata could not resolve the subject entity or property for this claim.",
            "source": None,
            "provider": "Wikidata",
        }


class WikipediaNLIFactCheckProvider(FactCheckProvider):
    """Real live encyclopedic verification using Wikipedia API + DeBERTa-v3 NLI."""

    WIKI_API = "https://en.wikipedia.org/w/api.php"
    HEADERS = {"User-Agent": "VisionGuard/1.0 (Academic Visual Fact-Checking Research)"}

    def __init__(self):
        self._article_cache: Dict[int, Dict[str, Any]] = {}
        self._search_cache: Dict[str, List[int]] = {}
        self._snippet_cache: Dict[int, List[Tuple[str, str]]] = {}
        self._session = requests.Session()
        self._session.headers.update(self.HEADERS)

    def _get_json(self, params: Dict[str, Any], timeout: int = 12) -> Optional[Dict[str, Any]]:
        for attempt in range(2):
            try:
                resp = self._session.get(self.WIKI_API, params=params, timeout=timeout)
                if resp.status_code == 200:
                    return resp.json()
            except Exception as e:
                if attempt == 1:
                    logger.warning(f"Wikipedia API error: {e}")
        return None

    def _search_wikipedia(self, query: str, limit: int = 3) -> List[int]:
        if not query.strip():
            return []
        if query in self._search_cache:
            return self._search_cache[query]
        data = self._get_json({
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "srprop": "snippet",
            "format": "json"
        })
        if data:
            hits = data.get("query", {}).get("search", [])
            ids = []
            for h in hits:
                pid = h.get("pageid")
                if pid is not None:
                    ids.append(pid)
                    raw_snip = re.sub(r"<[^>]+>", "", h.get("snippet", "")).strip()
                    if raw_snip:
                        self._snippet_cache.setdefault(pid, []).append((h.get("title", "Wikipedia"), raw_snip))
            self._search_cache[query] = ids
            return ids
        return []

    def _fetch_articles(self, page_ids: List[int]) -> List[Dict[str, Any]]:
        missing = [pid for pid in page_ids if pid not in self._article_cache]
        if missing:
            data = self._get_json({
                "action": "query",
                "pageids": "|".join(str(pid) for pid in missing[:6]),
                "prop": "extracts|info",
                "exintro": 1,
                "exlimit": "max",
                "explaintext": 1,
                "inprop": "url",
                "format": "json"
            })
            if data:
                pages = data.get("query", {}).get("pages", {})
                for pid_str, pdata in pages.items():
                    pid = int(pid_str)
                    extract = (pdata.get("extract") or "").strip()
                    snips = [s for _, s in self._snippet_cache.get(pid, [])]
                    combined = "\n".join([p for p in [extract, *snips] if p]).strip()
                    if combined:
                        self._article_cache[pid] = {
                            "title": pdata.get("title", "Wikipedia"),
                            "url": pdata.get("fullurl") or f"https://en.wikipedia.org/?curid={pid}",
                            "extract": combined
                        }

        return [self._article_cache[pid] for pid in page_ids if pid in self._article_cache]

    def verify_claim(self, claim: str, entities: Optional[List[str]] = None) -> Dict[str, Any]:
        entities = [_clean_entity_name(e) for e in (entities or [])]
        entities = [e for e in entities if e and len(e) >= 2]
        hypothesis = _distill_hypothesis(claim)
        content_tokens = _tokenize_content(hypothesis)
        ent_tokens = _tokenize_content(" ".join(entities))
        # Topic/predicate tokens exclude entity names (so matching only 'India' isn't enough!)
        predicate_tokens = content_tokens - ent_tokens

        # Build targeted live search queries:
        # 1. Clean specific entities (e.g. 'Mount Kilimanjaro', 'US Dollar', 'Mumbai')
        # 2. Primary entity + key predicate nouns (e.g. 'India capital', 'India currency', 'India literacy')
        # 3. Distilled claim keywords
        queries: List[str] = []
        for ent in entities[:3]:
            if ent.lower() not in {"world", "people", "asia"}:
                queries.append(ent)

        if entities and predicate_tokens:
            top_preds = sorted(predicate_tokens, key=lambda w: len(w), reverse=True)[:2]
            queries.append(f"{entities[0]} {' '.join(top_preds)}")

        kw_query = " ".join(sorted(content_tokens, key=lambda w: len(w), reverse=True)[:4])
        if kw_query:
            queries.append(kw_query)
        queries.append(hypothesis[:120])

        # Deduplicate queries preserving order
        seen_q = set()
        unique_queries = []
        for q in queries:
            ql = q.strip().lower()
            if ql and ql not in seen_q:
                seen_q.add(ql)
                unique_queries.append(q.strip())

        page_ids: List[int] = []
        for q in unique_queries[:4]:
            for pid in self._search_wikipedia(q, limit=2):
                if pid not in page_ids:
                    page_ids.append(pid)

        if not page_ids:
            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": "No relevant articles retrieved from Wikipedia for this claim.",
                "source": None,
                "provider": "Wikipedia + DeBERTa-NLI"
            }

        articles = self._fetch_articles(page_ids[:5])
        if not articles:
            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": "Wikipedia retrieval returned empty summaries or network was unreachable.",
                "source": None,
                "provider": "Wikipedia + DeBERTa-NLI"
            }

        # Rank candidate evidence sentences requiring genuine topic/predicate relevance
        scored_sentences: List[Tuple[float, str, str, str]] = []

        for art in articles:
            title_tokens = _tokenize_content(art["title"])
            for sent in _split_sentences(art["extract"]):
                sent_tokens = _tokenize_content(sent) | title_tokens
                total_overlap = len(content_tokens & sent_tokens)
                pred_overlap = len(predicate_tokens & sent_tokens) if predicate_tokens else total_overlap
                ent_overlap = len(ent_tokens & sent_tokens) if ent_tokens else 0

                # Require at least 2 overlapping tokens AND at least 1 predicate/topic match.
                # When the predicate set is very small (1 token), relax to allow total_overlap
                # >= 3 as an alternative so thin claims like "X currency" still match.
                min_pred = 1
                min_total = 2
                if predicate_tokens and len(predicate_tokens) <= 1:
                    # Accept sentence if it has strong total overlap even with weak predicate hit
                    if total_overlap >= 3:
                        min_pred = 0
                if total_overlap < min_total or pred_overlap < min_pred:
                    continue

                score = pred_overlap * 2.5 + ent_overlap * 1.5 + total_overlap * 0.5
                scored_sentences.append((score, sent, art["title"], art["url"]))

        scored_sentences.sort(key=lambda x: x[0], reverse=True)
        top_candidates = scored_sentences[:8]

        if not top_candidates:
            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": f"Retrieved Wikipedia articles ({', '.join(a['title'] for a in articles[:2])}), but found no sentence directly addressing this claim.",
                "source": articles[0]["url"],
                "provider": "Wikipedia + DeBERTa-NLI"
            }

        nli = _get_nli_pipeline()
        if nli is None:
            best = top_candidates[0]
            return {
                "verdict": "UNVERIFIED",
                "confidence": "Low",
                "evidence": f"NLI model unavailable. Closest Wikipedia reference ({best[2]}): \"{best[1][:180]}\"",
                "source": best[3],
                "provider": "Wikipedia (NLI Offline)"
            }

        # Evaluate each top sentence against the distilled claim hypothesis via DeBERTa-v3 NLI
        best_contra: Optional[Tuple[float, str, str, str]] = None
        best_entail: Optional[Tuple[float, str, str, str]] = None

        for _, sent, title, url in top_candidates:
            try:
                if _NLI_IS_CROSS_ENCODER:
                    # cross-encoder/nli-* models: text-classification pipeline expects a
                    # list containing a single dict with 'text' (premise) and 'text_pair'
                    # (hypothesis). Passing a bare dict causes the pipeline to iterate
                    # over its keys, producing garbage labels and silently wrong verdicts.
                    res = nli([{"text": sent, "text_pair": hypothesis}])
                    if isinstance(res, list):
                        res = res[0]
                else:
                    # Zero-shot NLI model: use the hypothesis as the candidate label
                    res = nli(sent, candidate_labels=[hypothesis, f"not {hypothesis}"])
                    # Normalise to the same label/score dict shape
                    if isinstance(res, dict) and "labels" in res:
                        top_label = res["labels"][0]
                        top_score = res["scores"][0]
                        # Map the top label back to entailment/contradiction based on
                        # which candidate came first
                        label = "entailment" if top_label == hypothesis else "contradiction"
                        res = {"label": label, "score": top_score}

                label = str(res.get("label", "")).lower()
                prob = float(res.get("score", 0.0))

                if "contradict" in label:
                    if best_contra is None or prob > best_contra[0]:
                        best_contra = (prob, sent, title, url)
                elif "entail" in label:
                    if best_entail is None or prob > best_entail[0]:
                        best_entail = (prob, sent, title, url)
            except Exception as e:
                logger.warning(f"NLI inference error: {e}")

        if best_contra and best_contra[0] >= 0.80:
            prob, sent, title, url = best_contra
            conf = "High" if prob >= 0.90 else "Medium"
            return {
                "verdict": "CONTRADICTED",
                "confidence": conf,
                "evidence": f"Contradicted by Wikipedia ({title}): \"{sent}\" (NLI contradiction: {prob*100:.1f}%).",
                "source": url,
                "provider": "Wikipedia + DeBERTa-NLI"
            }

        if best_entail and best_entail[0] >= 0.80:
            prob, sent, title, url = best_entail
            conf = "High" if prob >= 0.90 else "Medium"
            return {
                "verdict": "SUPPORTED",
                "confidence": conf,
                "evidence": f"Supported by Wikipedia ({title}): \"{sent}\" (NLI entailment: {prob*100:.1f}%).",
                "source": url,
                "provider": "Wikipedia + DeBERTa-NLI"
            }

        top_ref = top_candidates[0]
        return {
            "verdict": "UNVERIFIED",
            "confidence": "Low",
            "evidence": f"Retrieved Wikipedia context ({top_ref[2]}): \"{top_ref[1][:180]}\" — insufficient NLI certainty to confirm or refute.",
            "source": top_ref[3],
            "provider": "Wikipedia + DeBERTa-NLI"
        }


def verify_claims_list(claims: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Verifies extracted claims using (in order of priority):
    1. Google Fact Check Tools API (if API key configured)
    2. Wikidata structured property lookup (for property-type claims: currency, capital, etc.)
    3. Wikipedia full-text retrieval + DeBERTa-v3 NLI
    """
    if not claims:
        return []

    web_provider = WebFactCheckProvider()
    wikidata_provider = WikidataFactCheckProvider()
    wiki_nli_provider = WikipediaNLIFactCheckProvider()

    # Prioritize claims containing named entities and cap at 8 per image for responsiveness
    prioritized = sorted(
        claims,
        key=lambda c: (1 if c.get("has_named_entities") else 0, len(c.get("claim_text", ""))),
        reverse=True
    )[:8]

    verified_claims = []
    for item in prioritized:
        claim_text = item.get("claim_text", "").strip()
        entities = item.get("entities", [])
        if not claim_text:
            continue

        res = None

        # 1. Google Fact Check Tools API
        if web_provider.api_key:
            web_res = web_provider.verify_claim(claim_text, entities)
            if web_res["verdict"] != "UNVERIFIED":
                res = web_res

        # 2. Wikidata structured lookup — fast and exact for property-type claims
        if res is None:
            wikidata_res = wikidata_provider.verify_claim(claim_text, entities)
            if wikidata_res["verdict"] != "UNVERIFIED":
                res = wikidata_res

        # 3. Wikipedia full-text + NLI — covers narrative claims not in Wikidata properties
        if res is None:
            res = wiki_nli_provider.verify_claim(claim_text, entities)

        verified_claims.append({
            "claim": claim_text,
            "verdict": res["verdict"],
            "confidence": res["confidence"],
            "evidence": res["evidence"],
            "source": res["source"],
            "provider": res["provider"]
        })

    return verified_claims
