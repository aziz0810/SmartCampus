from alembic import command
from alembic.runtime.migration import MigrationContext
from alembic.autogenerate import compare_metadata
from sqlalchemy import inspect

from app.models import Base


def test_upgrade_downgrade_base_upgrade_cycle(migrated_schema):
    connection, config = migrated_schema
    expected_tables = set(Base.metadata.tables)

    assert expected_tables.issubset(set(inspect(connection).get_table_names()))
    command.downgrade(config, "base")
    remaining_tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
    assert remaining_tables == set()

    command.upgrade(config, "head")
    assert expected_tables.issubset(set(inspect(connection).get_table_names()))


def test_document_passage_migration_can_be_downgraded_and_upgraded(migrated_schema):
    connection, config = migrated_schema

    assert "document_passage" in inspect(connection).get_table_names()
    command.downgrade(config, "c9e1a3b5d7f2")
    assert "document_passage" not in inspect(connection).get_table_names()
    assert "document_section" in inspect(connection).get_table_names()

    command.upgrade(config, "head")
    assert "document_passage" in inspect(connection).get_table_names()


def test_passage_hnsw_index_migration_can_be_downgraded_and_upgraded(migrated_schema):
    connection, config = migrated_schema
    expected_index = "ix_document_passage_embedding_hnsw"

    assert expected_index in {item["name"] for item in inspect(connection).get_indexes("document_passage")}
    command.downgrade(config, "69d9d8a8ff18")
    assert expected_index not in {
        item["name"] for item in inspect(connection).get_indexes("document_passage")
    }

    command.upgrade(config, "head")
    assert expected_index in {item["name"] for item in inspect(connection).get_indexes("document_passage")}


def test_alembic_metadata_drift_is_empty(migrated_schema):
    connection, _ = migrated_schema
    context = MigrationContext.configure(connection, opts={"compare_type": True})
    differences = compare_metadata(context, Base.metadata)
    assert differences == []
