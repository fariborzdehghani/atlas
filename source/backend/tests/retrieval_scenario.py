"""Exercise routing and search together without requiring a chat model planner."""

from app.retrieval import first_pass_documents, route_documents, search_chunks, text_documents


async def search_scoped_passages(db, user, cfg, conversation, kb_ids=None, context_id=None):
    documents, scope, mode = await route_documents(db, user, cfg, conversation, kb_ids, context_id)
    question = conversation[-1]["content"]
    preferred = first_pass_documents(documents, scope, cfg)
    sources, mode = await search_chunks(db, cfg, question, preferred or documents, scope, mode=mode)
    if preferred and not sources and len(preferred) < len(text_documents(documents)):
        sources, mode = await search_chunks(db, cfg, question, documents, scope, mode=mode)
    return sources, scope, mode, documents
