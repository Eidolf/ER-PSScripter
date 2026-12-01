import logging
import re

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.knowledge import KnowledgeEntity, KnowledgeFact
from app.schemas.knowledge import KnowledgeEntityResponse, KnowledgeSearchResult
from app.services.embedding_service import embedding_service
from app.services.knowledge_service import knowledge_service

logger = logging.getLogger(__name__)


class KnowledgeRetrievalService:
    @staticmethod
    def _required_fact_id(value: int | None) -> int:
        if value is None:
            raise ValueError("Retrieved knowledge fact has no persisted identifier")
        return value

    def retrieve_reviewed_facts(
        self,
        db: Session,
        prompt: str,
        owner_id: int,
        project_id: int | None = None,
        product: str | None = None,
        product_version: str | None = None,
        module_name: str | None = None,
        limit: int = 6,
    ) -> tuple[list[KnowledgeFact], int]:
        query = (
            knowledge_service.visible_facts_query(db, owner_id)
            .join(KnowledgeEntity, KnowledgeFact.entity_id == KnowledgeEntity.id)
            .filter(KnowledgeFact.review_status == "reviewed")
        )
        for column, value in (
            (KnowledgeFact.product, product),
            (KnowledgeFact.product_version, product_version),
            (KnowledgeFact.module_name, module_name),
        ):
            query = query.filter(
                or_(column.is_(None), func.lower(column) == value.lower()) if value else column.is_(None)
            )
        query = query.filter(
            or_(KnowledgeFact.project_id.is_(None), KnowledgeFact.project_id == project_id)
            if project_id is not None
            else KnowledgeFact.project_id.is_(None)
        )
        words = {word.lower() for word in re.findall(r"[A-Za-z0-9_.-]+", prompt) if len(word) >= 3}
        candidates: list[tuple[KnowledgeFact, int]] = []
        for fact, entity_name in query.with_entities(KnowledgeFact, KnowledgeEntity.canonical_name).all():
            if not fact.evidence or (fact.kind == "experience" and not fact.snippet_version_id):
                continue
            names = [str(entity_name), str(fact.parameter_name or "")]
            names += re.split(r"[-_.]", str(entity_name))
            names += re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|[0-9]+", str(fact.parameter_name or ""))
            matches = words.intersection(name.lower() for name in names if len(name) >= 3)
            if matches:
                score = 2 if str(entity_name).lower() in words or str(fact.parameter_name or "").lower() in words else 1
                candidates.append((fact, score))

        groups: dict[tuple[int, str], set[tuple[str, str]]] = {}
        for fact, _ in candidates:
            if (
                fact.kind != "experience"
                and fact.parameter_name
                and fact.value_type != "unknown"
                and fact.cardinality != "unknown"
            ):
                key = (self._required_fact_id(fact.entity_id), str(fact.parameter_name).lower())
                groups.setdefault(key, set()).add((str(fact.value_type), str(fact.cardinality)))
        conflicts = {key for key, values in groups.items() if len(values) > 1}
        candidates = [
            (fact, score)
            for fact, score in candidates
            if (self._required_fact_id(fact.entity_id), str(fact.parameter_name or "").lower()) not in conflicts
        ]
        candidates.sort(
            key=lambda item: (-item[1], -(item[0].project_id is not None), self._required_fact_id(item[0].id))
        )
        return [fact for fact, _ in candidates[:limit]], len(conflicts)

    @staticmethod
    def extract_powershell_tokens(query: str) -> list[str]:
        # Extract potential cmdlet-like words (Verb-Noun) or module names
        tokens = re.findall(r"\b[A-Za-z]+-[A-Za-z0-9]+\b|\b[A-Za-z0-9_.]+\b", query)
        return list(dict.fromkeys(tokens))

    async def retrieve_knowledge_for_prompt(
        self, db: Session, prompt: str, limit: int = 8, min_trust: float = 0.5,
        context_terms: list[str] | None = None,
    ) -> list[KnowledgeSearchResult]:
        results: dict[int, KnowledgeSearchResult] = {}

        # 1. Exact & Token/Cmdlet Matching (High confidence)
        tokens = list(dict.fromkeys(self.extract_powershell_tokens(prompt) + (context_terms or [])))
        for token in tokens:
            if "-" in token or "." in token or re.search(r"[a-z][A-Z]", token):
                matches = (
                    db.query(KnowledgeEntity)
                    .filter(
                        or_(
                            KnowledgeEntity.canonical_name.ilike(token),
                            KnowledgeEntity.canonical_name.ilike(f"{token}%"),
                        ),
                        KnowledgeEntity.trust_level >= min_trust,
                    )
                    .limit(limit)
                    .all()
                )
                for m in matches:
                    m_id = int(m.id)  # type: ignore[arg-type]
                    m_trust = float(m.trust_level)  # type: ignore[arg-type]
                    exact = str(m.canonical_name).lower() == token.lower()
                    relevance = (1.0 if exact else 0.85) * m_trust
                    if m_id in results and results[m_id].relevance_score >= relevance:
                        continue
                    results[m_id] = KnowledgeSearchResult(
                        entity=KnowledgeEntityResponse.model_validate(m),
                        relevance_score=relevance,
                        matched_by="exact" if exact else "prefix",
                    )

        # 2. Keyword Search across canonical name & description
        stopwords = {
            "the", "and", "for", "with", "script", "powershell", "this", "that", "from",
            "der", "die", "das", "und", "für", "mit", "skript", "nach", "von", "eine",
            "einer", "eines", "einem", "einen", "erweitere", "mein", "bisheriges", "bitte",
            "erstelle", "zeige", "kannst", "frage", "aktuell", "diese", "dieses",
        }
        words = list(dict.fromkeys(
            w
            for w in re.findall(r"\w{3,}", prompt)
            if w.lower() not in stopwords
        ))
        for word in words[:15]:
            matches = (
                db.query(KnowledgeEntity)
                .filter(
                    (KnowledgeEntity.canonical_name.ilike(f"%{word}%"))
                    | (KnowledgeEntity.description.ilike(f"%{word}%")),
                    KnowledgeEntity.trust_level >= min_trust,
                )
                .limit(limit)
                .all()
            )
            for m in matches:
                m_id = int(m.id)  # type: ignore[arg-type]
                if m_id not in results:
                    m_trust = float(m.trust_level)  # type: ignore[arg-type]
                    score = 0.7 * m_trust
                    results[m_id] = KnowledgeSearchResult(
                        entity=KnowledgeEntityResponse.model_validate(m),
                        relevance_score=score,
                        matched_by="keyword",
                    )

        # 3. Vector Semantic Search using embedding service if available
        try:
            emb = await embedding_service.generate_embedding(prompt, db)
            if emb:
                # pgvector cosine distance: embedding <=> emb
                vector_matches = (
                    db.query(KnowledgeEntity, KnowledgeEntity.embedding.cosine_distance(emb).label("distance"))
                    .filter(KnowledgeEntity.embedding.isnot(None), KnowledgeEntity.trust_level >= min_trust)
                    .order_by("distance")
                    .limit(limit)
                    .all()
                )

                for m, dist in vector_matches:
                    sim = max(0.0, 1.0 - (float(dist) if dist is not None else 1.0))
                    m_trust = float(m.trust_level)
                    weighted_sim = sim * m_trust
                    m_id = int(m.id)
                    if m_id in results:
                        # Blend score
                        results[m_id].relevance_score = max(results[m_id].relevance_score, weighted_sim)
                    else:
                        results[m_id] = KnowledgeSearchResult(
                            entity=KnowledgeEntityResponse.model_validate(m),
                            relevance_score=weighted_sim,
                            matched_by="vector",
                        )

        except Exception as e:
            logger.warning(f"Vector search skipped or failed during knowledge retrieval: {e}")

        sorted_results = sorted(results.values(), key=lambda r: r.relevance_score, reverse=True)
        return sorted_results[:limit]


knowledge_retrieval_service = KnowledgeRetrievalService()
