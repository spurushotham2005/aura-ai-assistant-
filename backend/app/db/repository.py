"""Async repository (SQLite / PostgreSQL) for user-scoped AURA AI workspace persistence."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from app.core.exceptions import ResourceNotFoundError


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


def _parse_metadata(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


class AuraRepository:
    """Data-access layer enforcing per-user isolation on all workspace queries."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------

    async def create_conversation(
        self,
        *,
        user_id: str,
        title: str = "New Conversation",
        default_agent: str = "auto",
        model: str = "openai/gpt-oss-120b",
    ) -> dict[str, Any]:
        conv_id = _new_id()
        now = _now_iso()
        await self.conn.execute(
            """
            INSERT INTO conversations (id, user_id, title, default_agent, model, is_pinned, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (conv_id, user_id, title.strip() or "New Conversation", default_agent, model, now, now),
        )
        await self.conn.commit()
        return await self.get_conversation(conv_id, user_id=user_id)

    async def list_conversations(
        self,
        *,
        user_id: str,
        search: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if search and search.strip():
            pattern = f"%{search.strip()}%"
            query = """
                SELECT c.*, COUNT(m.id) AS message_count
                FROM conversations c
                LEFT JOIN messages m ON m.conversation_id = c.id
                WHERE c.user_id = ?
                  AND (
                      c.title LIKE ?
                      OR EXISTS (
                          SELECT 1 FROM messages m2
                          WHERE m2.conversation_id = c.id AND m2.content LIKE ?
                      )
                  )
                GROUP BY c.id
                ORDER BY c.is_pinned DESC, c.updated_at DESC
                LIMIT ?
            """
            params: tuple[Any, ...] = (user_id, pattern, pattern, limit)
        else:
            query = """
                SELECT c.*, COUNT(m.id) AS message_count
                FROM conversations c
                LEFT JOIN messages m ON m.conversation_id = c.id
                WHERE c.user_id = ?
                GROUP BY c.id
                ORDER BY c.is_pinned DESC, c.updated_at DESC
                LIMIT ?
            """
            params = (user_id, limit)

        async with self.conn.execute(query, params) as cursor:
            rows = await cursor.fetchall()
        return [self._conversation_dict(r) for r in rows]

    async def get_conversation(self, conversation_id: str, *, user_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            """
            SELECT c.*, COUNT(m.id) AS message_count
            FROM conversations c
            LEFT JOIN messages m ON m.conversation_id = c.id
            WHERE c.id = ? AND c.user_id = ?
            GROUP BY c.id
            """,
            (conversation_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise ResourceNotFoundError("Conversation", conversation_id)
        return self._conversation_dict(row)

    async def update_conversation(
        self,
        conversation_id: str,
        *,
        user_id: str,
        title: str | None = None,
        default_agent: str | None = None,
        model: str | None = None,
        is_pinned: bool | None = None,
    ) -> dict[str, Any]:
        existing = await self.get_conversation(conversation_id, user_id=user_id)
        new_title = title.strip() if title is not None and title.strip() else existing["title"]
        new_agent = default_agent if default_agent is not None else existing["default_agent"]
        new_model = model if model is not None else existing["model"]
        new_pinned = int(is_pinned) if is_pinned is not None else int(existing["is_pinned"])
        now = _now_iso()
        await self.conn.execute(
            """
            UPDATE conversations
            SET title = ?, default_agent = ?, model = ?, is_pinned = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (new_title, new_agent, new_model, new_pinned, now, conversation_id, user_id),
        )
        await self.conn.commit()
        return await self.get_conversation(conversation_id, user_id=user_id)

    async def update_conversation_summary(
        self,
        conversation_id: str,
        *,
        user_id: str,
        summary: str,
        summarized_count: int,
    ) -> None:
        await self.conn.execute(
            """
            UPDATE conversations
            SET summary = ?, summarized_count = ?
            WHERE id = ? AND user_id = ?
            """,
            (summary, summarized_count, conversation_id, user_id),
        )
        await self.conn.commit()

    async def delete_conversation(self, conversation_id: str, *, user_id: str) -> None:
        await self.get_conversation(conversation_id, user_id=user_id)
        await self.conn.execute(
            "DELETE FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        )
        await self.conn.commit()

    @staticmethod
    def _conversation_dict(row: Any) -> dict[str, Any]:
        data = dict(row)
        data["is_pinned"] = bool(data.get("is_pinned", 0))
        data["message_count"] = int(data.get("message_count", 0))
        return data

    # ------------------------------------------------------------------
    # Messages & Agent Runs
    # ------------------------------------------------------------------

    async def add_message(
        self,
        *,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
        agent_id: str | None = None,
        model: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        await self.get_conversation(conversation_id, user_id=user_id)
        msg_id = _new_id()
        now = _now_iso()
        meta_str = json.dumps(metadata or {})
        await self.conn.execute(
            """
            INSERT INTO messages (id, conversation_id, role, content, agent_id, model, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (msg_id, conversation_id, role, content, agent_id, model, meta_str, now),
        )
        await self.conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ? AND user_id = ?",
            (now, conversation_id, user_id),
        )
        await self.conn.commit()
        return {
            "id": msg_id,
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "agent_id": agent_id,
            "model": model,
            "metadata": metadata or {},
            "created_at": now,
        }

    async def list_messages(
        self,
        conversation_id: str,
        *,
        user_id: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        await self.get_conversation(conversation_id, user_id=user_id)
        async with self.conn.execute(
            """
            SELECT id, conversation_id, role, content, agent_id, model, metadata_json, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (conversation_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["metadata"] = _parse_metadata(item.pop("metadata_json", "{}"))
            results.append(item)
        return results

    async def record_agent_run(
        self,
        *,
        message_id: str,
        agent_id: str,
        routing_mode: str,
        routing_reason: str = "",
        latency_ms: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> str:
        run_id = _new_id()
        now = _now_iso()
        await self.conn.execute(
            """
            INSERT INTO agent_runs (
                id, message_id, agent_id, routing_mode, routing_reason,
                latency_ms, prompt_tokens, completion_tokens, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                message_id,
                agent_id,
                routing_mode,
                routing_reason,
                latency_ms,
                prompt_tokens,
                completion_tokens,
                now,
            ),
        )
        await self.conn.commit()
        return run_id

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------

    async def create_document(
        self,
        *,
        user_id: str,
        conversation_id: str | None,
        filename: str,
        mime_type: str,
        size_bytes: int,
        storage_path: str,
        storage_provider: str = "local",
        extracted_text: str,
        chunks: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if conversation_id:
            await self.get_conversation(conversation_id, user_id=user_id)
        doc_id = _new_id()
        now = _now_iso()
        char_count = len(extracted_text)
        chunk_rows = chunks or []
        await self.conn.execute(
            """
            INSERT INTO documents (
                id, user_id, conversation_id, filename, mime_type, size_bytes,
                storage_path, storage_provider, extracted_text, char_count, chunk_count, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                user_id,
                conversation_id,
                filename,
                mime_type,
                size_bytes,
                storage_path,
                (storage_provider or "local").strip().lower(),
                extracted_text,
                char_count,
                len(chunk_rows),
                now,
            ),
        )
        for ch in chunk_rows:
            await self.conn.execute(
                """
                INSERT INTO document_chunks (
                    id, document_id, chunk_index, page_label, content, token_estimate, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _new_id(),
                    doc_id,
                    int(ch["chunk_index"]),
                    str(ch.get("page_label") or ""),
                    str(ch["content"]),
                    int(ch.get("token_estimate") or 0),
                    now,
                ),
            )
        await self.conn.commit()
        return await self.get_document(doc_id, user_id=user_id)

    async def list_documents(
        self,
        *,
        user_id: str,
        conversation_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if conversation_id:
            query = """
                SELECT id, conversation_id, filename, mime_type, size_bytes, char_count, chunk_count, created_at
                FROM documents
                WHERE user_id = ? AND (conversation_id = ? OR conversation_id IS NULL)
                ORDER BY created_at DESC
            """
            params: tuple[Any, ...] = (user_id, conversation_id)
        else:
            query = """
                SELECT id, conversation_id, filename, mime_type, size_bytes, char_count, chunk_count, created_at
                FROM documents
                WHERE user_id = ?
                ORDER BY created_at DESC
            """
            params = (user_id,)
        async with self.conn.execute(query, params) as cursor:
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_document(self, doc_id: str, *, user_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT * FROM documents WHERE id = ? AND user_id = ?",
            (doc_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise ResourceNotFoundError("Document", doc_id)
        return dict(row)

    async def get_documents_by_ids(self, doc_ids: list[str], *, user_id: str) -> list[dict[str, Any]]:
        if not doc_ids:
            return []
        placeholders = ",".join("?" for _ in doc_ids)
        async with self.conn.execute(
            f"SELECT * FROM documents WHERE user_id = ? AND id IN ({placeholders})",
            (user_id, *doc_ids),
        ) as cursor:
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_document_chunks(self, doc_id: str) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT id, document_id, chunk_index, page_label, content, token_estimate, created_at
            FROM document_chunks
            WHERE document_id = ?
            ORDER BY chunk_index ASC
            """,
            (doc_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def save_document_chunks(self, doc_id: str, chunks: list[dict[str, Any]]) -> None:
        now = _now_iso()
        await self.conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
        for ch in chunks:
            await self.conn.execute(
                """
                INSERT INTO document_chunks (
                    id, document_id, chunk_index, page_label, content, token_estimate, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _new_id(),
                    doc_id,
                    int(ch["chunk_index"]),
                    str(ch.get("page_label") or ""),
                    str(ch["content"]),
                    int(ch.get("token_estimate") or 0),
                    now,
                ),
            )
        await self.conn.execute(
            "UPDATE documents SET chunk_count = ? WHERE id = ?",
            (len(chunks), doc_id),
        )
        await self.conn.commit()

    async def update_document_summary(self, doc_id: str, summary: str) -> None:
        await self.conn.execute(
            "UPDATE documents SET summary = ? WHERE id = ?",
            (summary, doc_id),
        )
        await self.conn.commit()

    async def delete_document(self, doc_id: str, *, user_id: str) -> dict[str, Any]:
        doc = await self.get_document(doc_id, user_id=user_id)
        await self.conn.execute(
            "DELETE FROM documents WHERE id = ? AND user_id = ?",
            (doc_id, user_id),
        )
        await self.conn.commit()
        return doc

    # ------------------------------------------------------------------
    # Personal Productivity Items
    # ------------------------------------------------------------------

    async def create_productivity_item(
        self,
        *,
        user_id: str,
        title: str,
        kind: str = "task",
        details: str = "",
        status: str = "pending",
        priority: str = "medium",
        due_at: str | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        if conversation_id:
            await self.get_conversation(conversation_id, user_id=user_id)
        item_id = _new_id()
        now = _now_iso()
        await self.conn.execute(
            """
            INSERT INTO productivity_items (
                id, user_id, conversation_id, kind, title, details, status, priority, due_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (item_id, user_id, conversation_id, kind, title.strip(), details, status, priority, due_at, now, now),
        )
        await self.conn.commit()
        return await self.get_productivity_item(item_id, user_id=user_id)

    async def get_productivity_item(self, item_id: str, *, user_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT * FROM productivity_items WHERE id = ? AND user_id = ?",
            (item_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise ResourceNotFoundError("Productivity item", item_id)
        return dict(row)

    async def list_productivity_items(
        self,
        *,
        user_id: str,
        status: str | None = None,
        kind: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = ["user_id = ?"]
        params: list[Any] = [user_id]
        if status:
            clauses.append("status = ?")
            params.append(status)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        where = f"WHERE {' AND '.join(clauses)}"
        query = f"""
            SELECT * FROM productivity_items
            {where}
            ORDER BY
                CASE status WHEN 'pending' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,
                CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                created_at DESC
        """
        async with self.conn.execute(query, tuple(params)) as cursor:
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def update_productivity_item(
        self,
        item_id: str,
        *,
        user_id: str,
        title: str | None = None,
        details: str | None = None,
        status: str | None = None,
        priority: str | None = None,
        due_at: str | None = None,
    ) -> dict[str, Any]:
        existing = await self.get_productivity_item(item_id, user_id=user_id)
        now = _now_iso()
        await self.conn.execute(
            """
            UPDATE productivity_items
            SET title = ?, details = ?, status = ?, priority = ?, due_at = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                title.strip() if title is not None and title.strip() else existing["title"],
                details if details is not None else existing["details"],
                status if status is not None else existing["status"],
                priority if priority is not None else existing["priority"],
                due_at if due_at is not None else existing["due_at"],
                now,
                item_id,
                user_id,
            ),
        )
        await self.conn.commit()
        return await self.get_productivity_item(item_id, user_id=user_id)

    async def delete_productivity_item(self, item_id: str, *, user_id: str) -> None:
        await self.get_productivity_item(item_id, user_id=user_id)
        await self.conn.execute(
            "DELETE FROM productivity_items WHERE id = ? AND user_id = ?",
            (item_id, user_id),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Long-Term AI Memories
    # ------------------------------------------------------------------

    async def create_memory(
        self,
        *,
        user_id: str,
        category: str,
        content: str,
        source_conversation_id: str | None = None,
        importance: int = 1,
        is_active: bool = True,
    ) -> dict[str, Any]:
        mem_id = _new_id()
        now = _now_iso()
        await self.conn.execute(
            """
            INSERT INTO memories (
                id, user_id, category, content, source_conversation_id, importance, is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mem_id,
                user_id,
                category,
                content.strip(),
                source_conversation_id,
                max(1, min(5, int(importance))),
                1 if is_active else 0,
                now,
                now,
            ),
        )
        await self.conn.commit()
        return await self.get_memory(mem_id, user_id=user_id)

    async def get_memory(self, memory_id: str, *, user_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT * FROM memories WHERE id = ? AND user_id = ?",
            (memory_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise ResourceNotFoundError("Memory", memory_id)
        return self._memory_dict(row)

    async def list_memories(
        self,
        *,
        user_id: str,
        category: str | None = None,
        search: str | None = None,
        active_only: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = ["user_id = ?"]
        params: list[Any] = [user_id]
        if category:
            clauses.append("category = ?")
            params.append(category)
        if active_only:
            clauses.append("is_active = 1")
        if search and search.strip():
            clauses.append("content LIKE ?")
            params.append(f"%{search.strip()}%")
        where = f"WHERE {' AND '.join(clauses)}"
        query = f"""
            SELECT * FROM memories
            {where}
            ORDER BY is_active DESC, importance DESC, updated_at DESC
        """
        async with self.conn.execute(query, tuple(params)) as cursor:
            rows = await cursor.fetchall()
        return [self._memory_dict(r) for r in rows]

    async def update_memory(
        self,
        memory_id: str,
        *,
        user_id: str,
        category: str | None = None,
        content: str | None = None,
        importance: int | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any]:
        existing = await self.get_memory(memory_id, user_id=user_id)
        now = _now_iso()
        await self.conn.execute(
            """
            UPDATE memories
            SET category = ?, content = ?, importance = ?, is_active = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                category if category is not None else existing["category"],
                content.strip() if content is not None and content.strip() else existing["content"],
                max(1, min(5, int(importance))) if importance is not None else existing["importance"],
                (1 if is_active else 0) if is_active is not None else (1 if existing["is_active"] else 0),
                now,
                memory_id,
                user_id,
            ),
        )
        await self.conn.commit()
        return await self.get_memory(memory_id, user_id=user_id)

    async def delete_memory(self, memory_id: str, *, user_id: str) -> None:
        await self.get_memory(memory_id, user_id=user_id)
        await self.conn.execute(
            "DELETE FROM memories WHERE id = ? AND user_id = ?",
            (memory_id, user_id),
        )
        await self.conn.commit()

    async def clear_memories(self, *, user_id: str) -> int:
        async with self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM memories WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        count = int(row["cnt"]) if row else 0
        await self.conn.execute("DELETE FROM memories WHERE user_id = ?", (user_id,))
        await self.conn.commit()
        return count

    @staticmethod
    def _memory_dict(row: Any) -> dict[str, Any]:
        data = dict(row)
        data["is_active"] = bool(data.get("is_active", 1))
        data["importance"] = int(data.get("importance", 1))
        return data

    # ------------------------------------------------------------------
    # Per-User Personalization & Memory Settings
    # ------------------------------------------------------------------

    async def get_preferences(self, *, user_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT * FROM user_preferences WHERE user_id = ? LIMIT 1",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            now = _now_iso()
            pref_id = user_id
            await self.conn.execute(
                """
                INSERT INTO user_preferences (
                    id, user_id, memory_enabled, response_style, preferred_language,
                    programming_languages, ongoing_projects, explanation_level,
                    custom_instructions, updated_at
                )
                VALUES (?, ?, 1, 'balanced', 'English', 'Python, JavaScript, React', '', 'intermediate', '', ?)
                ON CONFLICT (id) DO NOTHING
                """,
                (pref_id, user_id, now),
            )
            await self.conn.commit()
            async with self.conn.execute(
                "SELECT * FROM user_preferences WHERE user_id = ? LIMIT 1",
                (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
        data = dict(row)
        data["memory_enabled"] = bool(data.get("memory_enabled", 1))
        return data

    async def update_preferences(
        self,
        *,
        user_id: str,
        memory_enabled: bool | None = None,
        response_style: str | None = None,
        preferred_language: str | None = None,
        programming_languages: str | None = None,
        ongoing_projects: str | None = None,
        explanation_level: str | None = None,
        custom_instructions: str | None = None,
    ) -> dict[str, Any]:
        existing = await self.get_preferences(user_id=user_id)
        now = _now_iso()
        await self.conn.execute(
            """
            UPDATE user_preferences
            SET memory_enabled = ?,
                response_style = ?,
                preferred_language = ?,
                programming_languages = ?,
                ongoing_projects = ?,
                explanation_level = ?,
                custom_instructions = ?,
                updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                (1 if memory_enabled else 0) if memory_enabled is not None else (1 if existing["memory_enabled"] else 0),
                response_style.strip() if response_style is not None else existing["response_style"],
                preferred_language.strip() if preferred_language is not None else existing["preferred_language"],
                programming_languages.strip() if programming_languages is not None else existing["programming_languages"],
                ongoing_projects.strip() if ongoing_projects is not None else existing["ongoing_projects"],
                explanation_level.strip() if explanation_level is not None else existing["explanation_level"],
                custom_instructions.strip() if custom_instructions is not None else existing["custom_instructions"],
                now,
                existing["id"],
                user_id,
            ),
        )
        await self.conn.commit()
        return await self.get_preferences(user_id=user_id)

    # ------------------------------------------------------------------
    # Web Intelligence & Saved Research Reports (User-Scoped)
    # ------------------------------------------------------------------

    async def create_research_report(
        self,
        *,
        user_id: str,
        query: str,
        mode: str,
        title: str,
        summary: str,
        report_markdown: str,
        sub_questions: list[str] | None = None,
        sources: list[dict[str, Any]] | None = None,
        conversation_id: str | None = None,
        message_id: str | None = None,
        is_saved: bool = False,
    ) -> dict[str, Any]:
        report_id = _new_id()
        now = _now_iso()
        await self.conn.execute(
            """
            INSERT INTO research_reports (
                id, user_id, conversation_id, message_id, query, mode, title, summary,
                report_markdown, sub_questions_json, sources_json, is_saved,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report_id,
                user_id,
                conversation_id,
                message_id,
                query.strip()[:600],
                mode.strip() or "web_search",
                title.strip()[:220] or "Research Report",
                summary.strip()[:800],
                report_markdown,
                json.dumps(sub_questions or [], ensure_ascii=False),
                json.dumps(sources or [], ensure_ascii=False),
                1 if is_saved else 0,
                now,
                now,
            ),
        )
        await self.conn.commit()
        return await self.get_research_report(report_id, user_id=user_id)

    async def get_research_report(self, report_id: str, *, user_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT * FROM research_reports WHERE id = ? AND user_id = ?",
            (report_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise ResourceNotFoundError("Research report", report_id)
        return self._research_report_dict(row)

    async def list_research_reports(
        self,
        *,
        user_id: str,
        search: str | None = None,
        saved_only: bool = False,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = ["user_id = ?"]
        params: list[Any] = [user_id]
        if saved_only:
            clauses.append("is_saved = 1")
        if search and search.strip():
            pat = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR query LIKE ? OR summary LIKE ?)")
            params.extend([pat, pat, pat])
        where = f"WHERE {' AND '.join(clauses)}"
        query = f"""
            SELECT * FROM research_reports
            {where}
            ORDER BY is_saved DESC, updated_at DESC
            LIMIT ?
        """
        params.append(limit)
        async with self.conn.execute(query, tuple(params)) as cursor:
            rows = await cursor.fetchall()
        return [self._research_report_dict(r) for r in rows]

    async def update_research_report(
        self,
        report_id: str,
        *,
        user_id: str,
        is_saved: bool | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        existing = await self.get_research_report(report_id, user_id=user_id)
        now = _now_iso()
        await self.conn.execute(
            """
            UPDATE research_reports
            SET is_saved = ?, title = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                (1 if is_saved else 0) if is_saved is not None else int(existing["is_saved"]),
                title.strip()[:220] if title is not None and title.strip() else existing["title"],
                now,
                report_id,
                user_id,
            ),
        )
        await self.conn.commit()
        return await self.get_research_report(report_id, user_id=user_id)

    async def delete_research_report(self, report_id: str, *, user_id: str) -> None:
        await self.get_research_report(report_id, user_id=user_id)
        await self.conn.execute(
            "DELETE FROM research_reports WHERE id = ? AND user_id = ?",
            (report_id, user_id),
        )
        await self.conn.commit()

    @staticmethod
    def _research_report_dict(row: Any) -> dict[str, Any]:
        data = dict(row)
        try:
            sub_q = json.loads(data.pop("sub_questions_json", "[]") or "[]")
        except json.JSONDecodeError:
            sub_q = []
        try:
            sources = json.loads(data.pop("sources_json", "[]") or "[]")
        except json.JSONDecodeError:
            sources = []
        data["sub_questions"] = sub_q if isinstance(sub_q, list) else []
        data["sources"] = sources if isinstance(sources, list) else []
        data["is_saved"] = bool(data.get("is_saved", 0))
        return data

    # ------------------------------------------------------------------
    # Generated Images (Pollinations AI, Strictly User-Scoped)
    # ------------------------------------------------------------------

    async def create_generated_image(
        self,
        *,
        image_id: str | None = None,
        user_id: str,
        conversation_id: str | None,
        prompt: str,
        model: str,
        mime_type: str,
        width: int,
        height: int,
        size_bytes: int,
        storage_path: str,
        storage_provider: str = "local",
    ) -> dict[str, Any]:
        if conversation_id:
            await self.get_conversation(conversation_id, user_id=user_id)
        img_id = image_id or _new_id()
        now = _now_iso()
        await self.conn.execute(
            """
            INSERT INTO generated_images (
                id, user_id, conversation_id, prompt, model, mime_type,
                width, height, size_bytes, storage_path, storage_provider, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                img_id,
                user_id,
                conversation_id,
                prompt.strip()[:1500],
                model,
                mime_type,
                int(width),
                int(height),
                int(size_bytes),
                storage_path,
                (storage_provider or "local").strip().lower(),
                now,
            ),
        )
        await self.conn.commit()
        return await self.get_generated_image(img_id, user_id=user_id)

    async def get_generated_image(self, image_id: str, *, user_id: str) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT * FROM generated_images WHERE id = ? AND user_id = ?",
            (image_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise ResourceNotFoundError("Generated image", image_id)
        return dict(row)

    async def list_generated_images(self, *, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT id, conversation_id, prompt, model, mime_type, width, height, size_bytes, created_at
            FROM generated_images
            WHERE user_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]
