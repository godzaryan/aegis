"""Local retrieval package (SQLite FTS5 + broker-scoped repo context)."""

from aegis.ai.retrieval.fts_store import KnowledgeCard, KnowledgeIndex
from aegis.ai.retrieval.repo_context import RepoContextRetriever

__all__ = ["KnowledgeCard", "KnowledgeIndex", "RepoContextRetriever"]
