"""Database and stored-data changes that need a migration, so users keep their data."""

from __future__ import annotations

import re

from .base import DiffContext, FileChange, Finding, Severity

NAME = "data-migration"

FIELD = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:val|var|let)\s+\w+|@ColumnInfo|@PrimaryKey")
DB_VERSION = re.compile(r"version\s*=\s*\d+")
PREF_KEY = re.compile(
    r"(?:string|int|long|boolean|float|double|stringSet)PreferencesKey\(\s*\"([^\"]+)\""
)
SERIAL_NAME = re.compile(
    r"@SerialName\(\s*\"([^\"]+)\"|@Json\(name\s*=\s*\"([^\"]+)\"|@SerializedName\(\s*\"([^\"]+)\""
)


def _schema_lines_changed(change: FileChange) -> bool:
    lines = [t for _, t in change.added] + [t for _, t in change.removed]
    return any(FIELD.search(text) for text in lines)


def _has_migration(ctx: DiffContext) -> bool:
    for change in ctx.changes:
        added = change.added_text()
        if "Migration(" in added or "AutoMigration" in added or "MIGRATION_" in added:
            return True
        if any(DB_VERSION.search(t) for _, t in change.added) and "@Database" in (
            change.new_text or ""
        ):
            return True
        if change.status == "A" and re.search(r"/schemas/.+\.json$", change.path):
            return True
    return False


def detect(ctx: DiffContext) -> list[Finding]:
    findings: list[Finding] = []
    room_changed = [
        c
        for c in ctx.by_suffix(".kt", ".java")
        if c.status == "M" and "@Entity" in (c.old_text or "") and _schema_lines_changed(c)
    ]
    if room_changed and not _has_migration(ctx):
        for change in room_changed:
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    change.path,
                    "A Room entity changed, but the database version and migration did not.",
                    line=(change.added or change.removed)[0][0],
                    hint="Bump the @Database version and add a Migration or AutoMigration, "
                    "with a migration test.",
                    escalate=True,
                )
            )
    sq_changed = [c for c in ctx.by_suffix(".sq") if c.status == "M"]
    if sq_changed and not ctx.by_suffix(".sqm"):
        for change in sq_changed:
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    change.path,
                    "A SQLDelight table changed without a new .sqm migration.",
                    escalate=True,
                )
            )
    for change in ctx.changes:
        if re.search(r"\.xcdatamodel/contents$", change.path) and change.status == "M":
            findings.append(
                Finding(
                    NAME,
                    Severity.CRITICAL,
                    change.path,
                    "A Core Data model was edited in place.",
                    hint="Add a new model version and keep lightweight migration working.",
                    escalate=True,
                )
            )
        if (
            change.suffix == ".swift"
            and change.status == "M"
            and "@Model" in (change.old_text or "")
            and _schema_lines_changed(change)
            and "SchemaMigrationPlan" not in (change.new_text or "")
        ):
            findings.append(
                Finding(
                    NAME,
                    Severity.WARNING,
                    change.path,
                    "A SwiftData model changed. Check that a VersionedSchema and "
                    "migration plan cover it.",
                    escalate=True,
                )
            )
        if (
            change.suffix == ".dart"
            and change.status == "M"
            and re.search(r"extends\s+Table\b|RealmObject|@HiveType", change.old_text or "")
            and _schema_lines_changed(change)
        ):
            findings.append(
                Finding(
                    NAME,
                    Severity.WARNING,
                    change.path,
                    "A stored data model changed. Check the schema version and migration.",
                    escalate=True,
                )
            )
        removed_keys = {m.group(1) for _, t in change.removed if (m := PREF_KEY.search(t))}
        added_keys = {m.group(1) for _, t in change.added if (m := PREF_KEY.search(t))}
        for key in sorted(removed_keys - added_keys):
            findings.append(
                Finding(
                    NAME,
                    Severity.WARNING,
                    change.path,
                    f'Saved setting key "{key}" was renamed or removed: existing users '
                    "lose that value.",
                    escalate=True,
                )
            )
        removed_names = {
            next(g for g in m.groups() if g)
            for _, t in change.removed
            if (m := SERIAL_NAME.search(t))
        }
        added_names = {
            next(g for g in m.groups() if g)
            for _, t in change.added
            if (m := SERIAL_NAME.search(t))
        }
        for name in sorted(removed_names - added_names):
            findings.append(
                Finding(
                    NAME,
                    Severity.WARNING,
                    change.path,
                    f'Serialized name "{name}" changed: stored data or the API contract may break.',
                    escalate=True,
                )
            )
    return findings
