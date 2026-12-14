"""Memmy-inspired layered long-term memory engine (de-clawed) for Local Daily Report Assistant."""

from backend.memory.agent_bridge import (
    connect_agent_bridge,
    disconnect_agent_bridge,
    list_agent_bridges,
)
from backend.memory.agent_scanners import (
    SOURCE_CATALOG,
    detect_local_sources,
    scan_enabled_sources,
)
from backend.memory.code_graph import (
    CodeGraphEngine,
    build_adr_sections_from_context,
    parse_adr_sections,
    resolve_cbm_binary,
)
from backend.memory.pipelines import (
    MemorySyncService,
    classify_user_memory,
    distill_observations_from_segments,
    evolve_l2_policies,
    evolve_l3_world_models,
    evolve_skills,
    extract_work_memories,
    import_legacy_memmy_db,
    ingest_external_turn,
    run_full_evolution_cycle,
    sync_l3_and_adr,
)
from backend.memory.redactor import redact_secrets
from backend.memory.store import MemoryStore

__all__ = [
    "CodeGraphEngine",
    "MemoryStore",
    "MemorySyncService",
    "SOURCE_CATALOG",
    "build_adr_sections_from_context",
    "classify_user_memory",
    "connect_agent_bridge",
    "detect_local_sources",
    "disconnect_agent_bridge",
    "distill_observations_from_segments",
    "evolve_l2_policies",
    "evolve_l3_world_models",
    "evolve_skills",
    "extract_work_memories",
    "import_legacy_memmy_db",
    "ingest_external_turn",
    "list_agent_bridges",
    "parse_adr_sections",
    "redact_secrets",
    "resolve_cbm_binary",
    "run_full_evolution_cycle",
    "scan_enabled_sources",
    "sync_l3_and_adr",
]
