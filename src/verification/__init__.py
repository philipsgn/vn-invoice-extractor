# -*- coding: utf-8 -*-
"""
VNExtract SP27AI28 Workslop Guard (MVP 2 — ADR-031).
Reference-grounded numeric, table, and textual claim verification on CPU.
"""
from src.verification.evidence_store import EvidenceStore
from src.verification.claim_extractor import AtomicClaimExtractor
from src.verification.numeric_table_checker import NumericTableChecker
from src.verification.workslop_service import WorkslopVerificationService

__all__ = [
    "EvidenceStore",
    "AtomicClaimExtractor",
    "NumericTableChecker",
    "WorkslopVerificationService",
]
