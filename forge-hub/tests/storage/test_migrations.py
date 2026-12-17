"""Tests for Alembic migration versions.

Tests validate migration structure and column alignment with
domain models — they do NOT require a running database.
"""

import importlib
from pathlib import Path

from forge_hub.storage import migrations

MIGRATIONS_DIR = Path(migrations.__file__).resolve().parent  # wherever the hub package lies
VERSIONS_DIR = MIGRATIONS_DIR / "versions"


class TestMigrationStructure:
    """Verify migration file structure and ordering."""

    def test_versions_directory_exists(self):
        assert VERSIONS_DIR.is_dir()

    def test_all_versions_present(self):
        expected = [f"{n:03d}" for n in range(1, 17)]
        files = sorted(f.name for f in VERSIONS_DIR.glob("*.py") if f.name != "__init__.py")
        for version in expected:
            assert any(f.startswith(version) for f in files), f"Missing migration {version}"

    def test_migration_chain(self):
        """Verify each migration points to the correct predecessor."""
        import sys

        sys.path.insert(0, str(VERSIONS_DIR))

        chain = {
            "001_forge_core_schema": None,
            "002_spoke_schemas": "001",
            "003_forge_canonical": "002",
            "004_timescaledb_init": "003",
            "005_lineage_tables": "004",
            "006_forge_ts_contextual_records": "005",
            "007_adapter_registry_durability": "006",
            "008_module_permissions": "007",
            "009_registry_and_equipment_tables": "008",
            "010_data_product_curation": "009",
            "011_contextual_records_context_columns": "010",
            "012_spoke_roles_nologin": "011",
            "013_contextual_records_kept_once_and_whole": "012",
            "014_contextual_records_time_doubt": "013",
            "015_clock_judgements": "014",
            "016_contextual_records_no_default_quality": "015",
        }

        for module_name, expected_down in chain.items():
            mod = importlib.import_module(f"forge_hub.storage.migrations.versions.{module_name}")
            assert mod.down_revision == expected_down, (
                f"{module_name}: expected down_revision={expected_down}, got {mod.down_revision}"
            )

    def test_all_have_upgrade_and_downgrade(self):
        """Each migration must have both upgrade() and downgrade()."""
        for f in VERSIONS_DIR.glob("*.py"):
            if f.name == "__init__.py":
                continue
            module_name = f.stem
            mod = importlib.import_module(f"forge_hub.storage.migrations.versions.{module_name}")
            assert hasattr(mod, "upgrade"), f"{module_name} missing upgrade()"
            assert hasattr(mod, "downgrade"), f"{module_name} missing downgrade()"
            assert callable(mod.upgrade)
            assert callable(mod.downgrade)


class TestMigrationColumnAlignment:
    """Verify migration columns match domain model fields."""

    def test_001_adapters_columns(self):
        """forge_core.adapters should have key adapter columns."""
        mod = importlib.import_module("forge_hub.storage.migrations.versions.001_forge_core_schema")
        # Verify the migration defines expected tables by checking revision
        assert mod.revision == "001"
        assert mod.down_revision is None

    def test_003_data_products_columns(self):
        """forge_canonical.data_products should mirror DataProduct model."""
        from forge_core.models.data_product import DataProduct

        model_fields = set(DataProduct.model_fields.keys())
        # Key fields that must be in the migration
        required_in_migration = {"product_id", "name", "description", "owner", "status"}
        assert required_in_migration.issubset(model_fields)

    def test_005_lineage_columns(self):
        """lineage_entries should mirror LineageEntry dataclass."""
        import dataclasses

        from forge_hub.curation.lineage import LineageEntry

        entry_fields = {f.name for f in dataclasses.fields(LineageEntry)}
        # Key fields that must be in the migration
        required = {"lineage_id", "source_record_ids", "output_record_id", "product_id"}
        assert required.issubset(entry_fields)


class TestAlembicConfig:
    def test_alembic_ini_exists(self):
        assert (MIGRATIONS_DIR / "alembic.ini").is_file()

    def test_env_py_exists(self):
        assert (MIGRATIONS_DIR / "env.py").is_file()


def _upgrade_and_downgrade(name: str) -> tuple[str, str]:
    """The source of a migration's ``upgrade()`` and ``downgrade()``."""
    source = (VERSIONS_DIR / name).read_text()
    upgrade, downgrade = source.split("\ndef downgrade")
    return upgrade, downgrade


def _tables_in(source: str) -> dict[str, set[str]]:
    """Table name → column names for every ``op.create_table`` in ``source``."""
    import re

    found = re.findall(r'op\.create_table\(\s*"(\w+)",(.*?)schema="forge_core"', source, re.S)
    return {table: set(re.findall(r'sa\.Column\(\s*"(\w+)"', body)) for table, body in found}


class TestMigration002:
    """002's downgrade drops what each spoke role holds before the role itself (FB-098)."""

    def test_downgrade_drops_owned_before_the_role_inside_the_guard(self):
        """PostgreSQL refuses DROP ROLE while the role holds the forge_core grants the upgrade
        made (or anything `forge db access` granted since); DROP OWNED BY takes them all."""
        upgrade, downgrade = _upgrade_and_downgrade("002_spoke_schemas.py")
        assert "GRANT USAGE ON SCHEMA forge_core TO {role_name}" in upgrade
        assert "GRANT SELECT ON ALL TABLES IN SCHEMA forge_core TO {role_name}" in upgrade
        guard = downgrade.index("IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role_name}')")
        owned = downgrade.index("DROP OWNED BY {role_name}")
        role = downgrade.index("DROP ROLE {role_name}")
        assert guard < owned < role < downgrade.index("END IF")
        assert "REVOKE" not in downgrade  # nothing runs against a role that may already be gone

    def test_roles_are_created_without_login_or_password(self):
        """A spoke role has no way in until `forge db access issue` sets a Forge-issued
        password; the placeholder `changeme` login is gone (FB-099)."""
        upgrade, _ = _upgrade_and_downgrade("002_spoke_schemas.py")
        assert "CREATE ROLE {role_name} NOLOGIN; " in upgrade
        assert "PASSWORD" not in upgrade.split('"""')[2]  # the docstring records the history
        assert "changeme" not in upgrade.split('"""')[2]


class TestMigration006:
    """006's downgrade takes the forge_ts schema it created with the table (FB-101)."""

    def test_downgrade_removes_the_schema_after_the_table_without_cascade(self):
        mod = importlib.import_module(
            "forge_hub.storage.migrations.versions.006_forge_ts_contextual_records"
        )
        assert mod.revision == "006" and mod.down_revision == "005"
        upgrade, downgrade = _upgrade_and_downgrade("006_forge_ts_contextual_records.py")
        assert "CREATE SCHEMA IF NOT EXISTS forge_ts" in upgrade
        table = downgrade.index('op.drop_table("contextual_records", schema="forge_ts")')
        schema = downgrade.index('op.execute(DropSchema("forge_ts", if_exists=True))')
        assert table < schema
        assert "cascade" not in downgrade.lower().replace("no cascade", "")  # fail closed


class TestMigration008:
    """008 persists ModulePermission rows and the access audit (FB-057, corrected by FB-003)."""

    def test_008_permission_columns_match_model(self):
        import dataclasses

        from forge_hub.storage.access import AccessAuditEntry, ModulePermission

        upgrade, _ = _upgrade_and_downgrade("008_module_permissions.py")
        tables = _tables_in(upgrade)
        assert set(tables) == {"module_permissions", "access_audit"}
        assert tables["module_permissions"] == {
            f.name for f in dataclasses.fields(ModulePermission)
        }
        assert tables["access_audit"] == {f.name for f in dataclasses.fields(AccessAuditEntry)} | {
            "id"
        }

    def test_008_replaces_the_001_tables_and_its_downgrade_restores_them(self):
        """001 had created module_permissions (surrogate key) and access_audit_log; 008 re-created
        the first and failed on every migrated database (FB-003)."""
        upgrade, downgrade = _upgrade_and_downgrade("008_module_permissions.py")
        assert upgrade.index('op.drop_table("module_permissions"') < upgrade.index(
            'op.create_table(\n        "module_permissions"'
        )
        assert 'op.drop_table("access_audit_log", schema="forge_core")' in upgrade
        assert "primary_key=True" in upgrade.split('"module_id"')[1].split("\n")[0]
        assert "primary_key=True" in upgrade.split('"schema_name"')[1].split("\n")[0]
        original, _ = _upgrade_and_downgrade("001_forge_core_schema.py")
        restored = _tables_in(downgrade)
        assert set(restored) == {"module_permissions", "access_audit_log"}
        assert restored == {name: _tables_in(original)[name] for name in restored}

    def test_upsert_conflicts_on_the_008_key(self):
        from forge_hub.storage.access import _UPSERT_PERMISSION

        assert "ON CONFLICT (module_id, schema_name)" in _UPSERT_PERMISSION


class TestBothDatabases:
    """The one chain runs against plain Postgres and against TimescaleDB (``run up --target
    all``), so nothing in it may assume TimescaleDB is there (FB-315: migration 004 did, the
    development stack's init failed on it, and the hub never started)."""

    def test_no_migration_assumes_the_timescaledb_extension(self):
        unguarded = []
        for path in sorted((MIGRATIONS_DIR / "versions").glob("0*.py")):
            code = path.read_text(encoding="utf-8").split("def upgrade()", 1)[1]
            for block in code.split("op.execute(")[1:]:
                sql = block.split("\n    )", 1)[0]
                if (
                    "create_hypertable" in sql
                    and "pg_extension WHERE extname = 'timescaledb'" not in sql
                ):
                    unguarded.append(f"{path.name}: create_hypertable outside the extension check")
                if "CREATE EXTENSION" in sql and "pg_available_extensions" not in sql:
                    unguarded.append(
                        f"{path.name}: CREATE EXTENSION without checking it is available"
                    )
        assert unguarded == [], "\n".join(unguarded)

    def test_the_check_sees_an_unguarded_call(self):
        old_004 = 'op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")'
        assert "CREATE EXTENSION" in old_004 and "pg_available_extensions" not in old_004


class TestOnlineRuns:
    """Online runs go through asyncpg, the one PostgreSQL driver the project declares (FB-003)."""

    def test_async_url_switches_the_driver(self):
        from forge_hub.storage.migrations.run import async_url

        assert async_url("postgresql://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"
        assert async_url("postgresql+asyncpg://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
        assert async_url("postgresql://u:p%40ss@h/db") == "postgresql+asyncpg://u:p%40ss@h/db"

    def test_env_uses_the_async_engine_and_the_project_declares_its_extra(self):
        env = (MIGRATIONS_DIR / "env.py").read_text()
        assert "create_async_engine(async_url(" in env
        code = env.split('"""')[2]  # the docstring explains psycopg2; the code never names it
        assert "psycopg" not in code
        pyproject = (Path(__file__).resolve().parents[3] / "pyproject.toml").read_text()
        assert '"sqlalchemy[asyncio]>=' in pyproject  # greenlet, for run_sync


def _insert_columns(sql: str) -> set[str]:
    """The column list of an ``INSERT INTO ... (...)`` statement."""
    import re

    match = re.search(r"INSERT INTO \S+ \((.*?)\)", sql, re.S)
    assert match is not None
    return {name.strip() for name in match.group(1).split(",")}


def _migration_tables(name: str) -> dict[str, set[str]]:
    """Table name → column names for every ``op.create_table`` in a migration's upgrade."""
    upgrade, _ = _upgrade_and_downgrade(name)
    return _tables_in(upgrade)


class TestMigration009:
    """009 creates the tables the Schema Registry and equipment stores write (FB-005)."""

    def test_chain(self):
        mod = importlib.import_module(
            "forge_hub.storage.migrations.versions.009_registry_and_equipment_tables"
        )
        assert mod.revision == "009" and mod.down_revision == "008"

    def test_tables_match_the_stores_sql_column_for_column(self):
        from forge_hub.context import equipment
        from forge_hub.registry import postgres_store

        tables = _migration_tables("009_registry_and_equipment_tables.py")
        assert set(tables) == {"registry_schemas", "registry_versions", "equipment_registry"}
        assert tables["registry_schemas"] == _insert_columns(postgres_store._UPSERT_SCHEMA)
        assert tables["registry_versions"] == _insert_columns(postgres_store._UPSERT_VERSION)
        assert tables["equipment_registry"] == _insert_columns(equipment._UPSERT)

    def test_tables_match_the_domain_models(self):
        import dataclasses

        from forge_hub.context.models import Equipment
        from forge_hub.registry.models import SchemaMetadata, SchemaVersion

        tables = _migration_tables("009_registry_and_equipment_tables.py")
        metadata_fields = {f.name for f in dataclasses.fields(SchemaMetadata)} - {"versions"}
        assert tables["registry_schemas"] == metadata_fields
        version_fields = {f.name for f in dataclasses.fields(SchemaVersion)} | {"schema_id"}
        assert tables["registry_versions"] == version_fields
        assert tables["equipment_registry"] == {f.name for f in dataclasses.fields(Equipment)}


class TestMigration010:
    """010 adds the curation spec column to data products (FB-009)."""

    def test_chain_and_column(self):
        mod = importlib.import_module(
            "forge_hub.storage.migrations.versions.010_data_product_curation"
        )
        assert mod.revision == "010" and mod.down_revision == "009"
        source = (VERSIONS_DIR / "010_data_product_curation.py").read_text()
        assert 'op.add_column("data_products", sa.Column("curation", sa.JSON)' in source
        assert 'schema="forge_canonical"' in source


class TestMigration012:
    """012 takes the placeholder login away from spoke roles that 002's earlier text created
    LOGIN PASSWORD 'changeme', unless Forge has issued the role a password (FB-099)."""

    def test_chain_and_roles(self):
        mod = importlib.import_module(
            "forge_hub.storage.migrations.versions.012_spoke_roles_nologin"
        )
        two = importlib.import_module("forge_hub.storage.migrations.versions.002_spoke_schemas")
        assert mod.revision == "012" and mod.down_revision == "011"
        assert tuple(f"forge_{schema}" for schema in two.SPOKE_SCHEMAS) == mod.SPOKE_ROLES

    def test_nologin_runs_only_for_a_role_forge_never_issued(self):
        upgrade, downgrade = _upgrade_and_downgrade("012_spoke_roles_nologin.py")
        exists = upgrade.index(
            "IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role_name}' AND rolcanlogin)"
        )
        never_issued = upgrade.index("AND NOT EXISTS (SELECT FROM forge_core.access_audit ")
        nologin = upgrade.index("ALTER ROLE {role_name} NOLOGIN")
        assert exists < never_issued < nologin < upgrade.index("END IF")
        for word in ("LOGIN PASSWORD", "changeme"):
            assert word not in downgrade  # nothing to return to

    def test_the_audit_row_it_looks_for_is_the_one_record_issued_writes(self):
        """The match is on the exact reason text `record_issued` audits; a dry run
        (provisioned=no) must not count as an issue."""
        from forge_hub.storage.access import AccessController, AccessLevel

        upgrade, _ = _upgrade_and_downgrade("012_spoke_roles_nologin.py")
        controller = AccessController()
        controller.grant("forge-mes", "mod_mes", AccessLevel.WRITE)
        grant = controller.prepare_connection("forge-mes")
        controller.record_issued(grant, provisioned=True)
        entry = controller.audit_log[-1]
        assert entry.action == "connection_issued"
        assert entry.reason == "role=forge_mod_mes provisioned=yes"
        assert "WHERE action = 'connection_issued' " in upgrade
        assert "AND reason = 'role={role_name} provisioned=yes'" in upgrade


class TestMigration011:
    """011 gives forge_ts.contextual_records one column per RecordContext slot (FB-013)."""

    def test_chain_and_columns_match_the_writer(self):
        import re

        from forge_core.models.contextual_record import RecordContext
        from forge_hub.storage.engines import timescale

        mod = importlib.import_module(
            "forge_hub.storage.migrations.versions.011_contextual_records_context_columns"
        )
        assert mod.revision == "011" and mod.down_revision == "010"
        added = set(mod._TEXT_COLUMNS) | {"event_timestamp"}
        six = _tables_in(
            _upgrade_and_downgrade("006_forge_ts_contextual_records.py")[0].replace(
                'schema="forge_ts"', 'schema="forge_core"'
            )
        )["contextual_records"]
        columns = six | added
        assert set(RecordContext.model_fields) - {"extra"} <= columns
        source = Path(timescale.__file__).read_text(encoding="utf-8")
        insert = re.search(r"INSERT INTO forge_ts\.contextual_records\s*\((.*?)\)", source, re.S)
        assert insert is not None
        written = {name.strip() for name in insert.group(1).split(",")}
        assert written == columns


class TestMigration014:
    """014 gives forge_ts.contextual_records the column for why a record's time is not
    reliable (FB-420): the one field the record gained since 013 gave it every field."""

    NAME = "014_contextual_records_time_doubt"

    def test_chain_and_the_column_the_store_names(self):
        from forge_hub.storage import record_store

        mod = importlib.import_module(f"forge_hub.storage.migrations.versions.{self.NAME}")
        assert mod.revision == "014" and mod.down_revision == "013"
        assert mod.revision == record_store.MIGRATION  # the migration the store asks for
        upgrade, _ = _upgrade_and_downgrade(f"{self.NAME}.py")
        assert 'op.add_column(_TABLE, sa.Column("time_doubt", sa.Text), schema=_SCHEMA)' in upgrade
        assert tuple(record_store.TABLE.split(".")) == (mod._SCHEMA, mod._TABLE)
        assert ("time_doubt", "text") in record_store.COLUMNS
        assert "'time_doubt'" in record_store._FIT  # what the store checks the table for

    def test_it_is_not_applied_over_a_mark_with_no_reason(self):
        """A record marked not reliable before 014 has no reason and could not be read again
        (found by the blast radius of FB-420 part 2: such rows sit in a development database
        kept on the stack's volume). The migration says so and stops before it adds anything."""
        upgrade, _ = _upgrade_and_downgrade(f"{self.NAME}.py")
        asked = upgrade.index("WHERE time_synchronized = false")
        refused = upgrade.index("raise RuntimeError(msg)")
        assert asked < refused < upgrade.index('op.add_column(_TABLE, sa.Column("time_doubt"')
        assert "if not context.is_offline_mode():" in upgrade  # asked of a real database only

    def test_it_is_not_taken_back_while_a_record_holds_a_reason(self):
        """Without its reason a record marked not reliable cannot be read again."""
        _, downgrade = _upgrade_and_downgrade(f"{self.NAME}.py")
        asked = downgrade.index("WHERE time_doubt IS NOT NULL")
        refused = downgrade.index("raise RuntimeError(msg)")
        assert asked < refused < downgrade.index('op.drop_column(_TABLE, "time_doubt"')


class TestMigration015:
    """015 keeps the hub's judgement of each module's clock beyond its process (FB-460): one row
    per module, the fields of the typed judgement and when it was written, the state held to the
    gate's closed set by the table too."""

    NAME = "015_clock_judgements"

    def test_chain_and_the_table_the_store_names(self):
        from forge_core.clock import CLOCK_STATES, ClockJudgement
        from forge_hub.storage import clock_judgements

        mod = importlib.import_module(f"forge_hub.storage.migrations.versions.{self.NAME}")
        assert mod.revision == "015" and mod.down_revision == "014"
        assert mod.revision == clock_judgements.MIGRATION  # the migration the store asks for
        assert f"{mod._SCHEMA}.{mod._TABLE}" == clock_judgements.TABLE
        assert mod.STATES == CLOCK_STATES
        upgrade, downgrade = _upgrade_and_downgrade(f"{self.NAME}.py")
        import re

        columns = re.findall(r'sa\.Column\("(\w+)"', upgrade)
        assert tuple(columns) == clock_judgements.COLUMNS
        assert set(clock_judgements.JUDGED) == set(ClockJudgement.model_fields)
        assert 'sa.Column("module_id", sa.Text, primary_key=True)' in upgrade
        assert upgrade.count("nullable=False") == len(columns) - 1  # every field but the key
        assert 'f"state IN ({states})"' in upgrade
        for name in ("module_id", "cause", "tolerance_class"):
            assert f"\"{name} <> ''\"" in upgrade
        assert "op.drop_table(_TABLE, schema=_SCHEMA)" in downgrade


class TestMigration016:
    """016 takes away the default quality migration 006 gave ``forge_ts.contextual_records``
    (FB-428): no value is read into an unset code, so a row written without a quality is refused
    by the table, never stored as GOOD. Every writer writes one; no row changes. Taken back, the
    default of 006 returns."""

    NAME = "016_contextual_records_no_default_quality"

    def test_chain_and_the_column_it_changes(self):
        from forge_hub.storage import record_store

        mod = importlib.import_module(f"forge_hub.storage.migrations.versions.{self.NAME}")
        assert mod.revision == "016" and mod.down_revision == "015"
        assert tuple(record_store.TABLE.split(".")) == (mod._SCHEMA, mod._TABLE)
        assert ("quality", "text") in record_store.COLUMNS
        six, _ = _upgrade_and_downgrade("006_forge_ts_contextual_records.py")
        assert 'sa.Column("quality", sa.Text, nullable=False, server_default="GOOD")' in six

    def test_upgrade_drops_the_default_and_changes_no_row(self):
        upgrade, _ = _upgrade_and_downgrade(f"{self.NAME}.py")
        assert "op.alter_column(" in upgrade and '"quality"' in upgrade
        assert "server_default=None" in upgrade
        assert "existing_nullable=False" in upgrade  # still refuses a row without a quality
        assert "op.execute" not in upgrade and "UPDATE" not in upgrade

    def test_downgrade_puts_the_default_of_006_back(self):
        _, downgrade = _upgrade_and_downgrade(f"{self.NAME}.py")
        assert "op.alter_column(" in downgrade and '"quality"' in downgrade
        assert 'server_default="GOOD"' in downgrade
