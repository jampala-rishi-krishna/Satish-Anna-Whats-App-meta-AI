"""multilingual embeddings: vector(384) -> vector(1024), document language, model index

Switches knowledge_chunks.embedding to 1024 dimensions for multilingual NVIDIA embeddings
(nvidia/nemotron-3.5-embed-1b, Matryoshka-truncated to 1024). Existing vectors were produced
by a different model/dimension and are incompatible, so they are cleared; re-embed with
`python scripts/seed_knowledge.py --reembed` after upgrading.

Revision ID: 0002_embeddings
Revises: 0001_initial
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_embeddings"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_DIM = 1024
OLD_DIM = 384
HNSW = "ix_knowledge_chunks_embedding_hnsw"


def _resize(dim: int) -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(f"DROP INDEX IF EXISTS {HNSW}")
        op.execute("UPDATE knowledge_chunks SET embedding = NULL, embedding_model = NULL")
        op.execute(f"ALTER TABLE knowledge_chunks ALTER COLUMN embedding TYPE vector({dim})")
        op.execute(f"CREATE INDEX IF NOT EXISTS {HNSW} ON knowledge_chunks USING hnsw (embedding vector_cosine_ops)")
    else:
        # SQLite stores vectors as JSON; only the stale values need clearing.
        op.execute("UPDATE knowledge_chunks SET embedding = NULL, embedding_model = NULL")


def upgrade() -> None:
    with op.batch_alter_table("knowledge_documents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("language", sa.String(length=10), server_default="en", nullable=False))
        batch_op.create_index(batch_op.f("ix_knowledge_documents_language"), ["language"], unique=False)
    with op.batch_alter_table("knowledge_chunks", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_knowledge_chunks_embedding_model"), ["embedding_model"], unique=False)
    _resize(NEW_DIM)


def downgrade() -> None:
    _resize(OLD_DIM)
    with op.batch_alter_table("knowledge_chunks", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_knowledge_chunks_embedding_model"))
    with op.batch_alter_table("knowledge_documents", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_knowledge_documents_language"))
        batch_op.drop_column("language")
