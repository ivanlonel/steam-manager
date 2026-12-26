"""Write a load's rows, each table by its rule, inside the load's one transaction."""

import itertools
from collections import Counter
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import Table, case, delete, or_, select, tuple_
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.sql.functions import coalesce

from steam_manager.db.schema import SteamBase
from steam_manager.db.schema.creators import AppCredit, Credit
from steam_manager.loader.offers import COUNTRY_DEPENDENT
from steam_manager.loader.rows import Findings, Rows
from steam_manager.loader.store_item import STORE_ITEM_TABLES

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, MutableMapping, Sequence

    from sqlalchemy import ColumnElement, Connection
    from sqlalchemy.sql.base import ReadOnlyColumnCollection
    from sqlalchemy.sql.elements import KeyedColumnElement

    from steam_manager.loader.store_item import CreditRef, Described

__all__ = ["FILLED_PARENTS", "ForeignKeyViolationError", "Writer", "check_foreign_keys"]

FILLED_PARENTS: Final = frozenset(
    {"app", "creator", "offer", "app_package_group", "store_category", "tag", "genre"}
    | {"language", "review_score", "rating_agency", "age_rating", "anticheat", "package"}
)
"""The tables a reference to a missing row gives a blank row, as the notebook's did."""

CHUNK: Final = 500
"""Keys per ``IN`` list, well under SQLite's limit on bound parameters."""

_SHARED: Final = frozenset({"offer", "offer_price", "creator", "trailer"})
_WHOLE: Final = frozenset({"offer_price"})  # an answer sends all of it: a blank is a value
_TIMES: Final = frozenset({"fetched_at", "home_fetched_at"})
_REPLACED: Final = frozenset({"store_category", "tag", "genre", "language", "package"})
_KNOWN: Final = frozenset({"review_score", "rating_agency", "age_rating", "anticheat"})
# Each group's key columns, and the shared row whose time guards it. An offer's apps are
# guarded by the offer, which every answer naming them writes, unlike a price in their country;
# answers that only name the offer as a way to buy write it too, so an older answer still gives
# it the groups nothing stored.
_GROUPED: Final[Mapping[str, tuple[tuple[str, ...], str]]] = {
    "offer_discount": (("kind", "id", "country"), "offer_price"),
    "offer_app": (("kind", "id", "country"), "offer"),
    "offer_category": (("kind", "id"), "offer"),
    "offer_content_descriptor": (("kind", "id"), "offer"),
}
_TABLES: Final = cast("Mapping[str, Table]", SteamBase.metadata.tables)


class ForeignKeyViolationError(RuntimeError):
    """A load would leave references to rows that don't exist; nothing of it was written."""

    def __init__(self, violations: Mapping[str, int]) -> None:
        """
        Name the tables holding the broken references.

        :param violations: How many broken references each table holds.
        """
        named = ", ".join(f"{table} ({count})" for table, count in sorted(violations.items()))
        super().__init__(f"the load would break foreign keys in {named}; nothing was written")
        self.violations: dict[str, int] = dict(violations)
        """How many broken references each table holds."""


def check_foreign_keys(connection: Connection, tables: Iterable[str] | None = None) -> None:
    """
    Check the references in the database, as the spec asks before a load commits.

    :param connection: The connection.
    :param tables: The tables whose references to check, as a load checks only those it writes;
        every table when ``None``.
    :raise ForeignKeyViolationError: When a reference points at a row that doesn't exist.
    """
    if tables is None:
        rows = connection.exec_driver_sql("PRAGMA foreign_key_check").all()
    else:
        check = 'SELECT "table" FROM pragma_foreign_key_check(?)'
        rows = [row for table in tables for row in connection.exec_driver_sql(check, (table,))]
    violations = Counter(row[0] for row in rows)
    if violations:
        raise ForeignKeyViolationError(violations)


def _complete(table: Table, rows: Iterable[Mapping[str, object]]) -> list[dict[str, object]]:
    """
    Give every row a value for every column it may hold, blank where it has none.

    :param table: The table.
    :param rows: Its rows, which may each leave out different columns.
    :return: The rows, all with the same columns, as one ``executemany`` needs.
    """
    columns = [column.name for column in table.columns if column.computed is None]
    return [{column: row.get(column) for column in columns} for row in rows]


def _stamp(rows: Rows, fetched_at: str, *, home: bool) -> None:
    """
    Give an answer's shared rows its time, and its offers the home country's too when it's home.

    :param rows: The answer's rows.
    :param fetched_at: When it was fetched.
    :param home: Whether it came from the home country.
    """
    for name in _SHARED:
        for row in rows.tables.get(name, ()):
            row["fetched_at"] = fetched_at
    if home:
        for row in rows.tables.get("offer", ()):
            row["home_fetched_at"] = fetched_at


def _newer(stored: ColumnElement[Any], sent: ColumnElement[Any]) -> ColumnElement[bool]:
    """
    Tell whether a sent time is at least as new as a stored one; no stored time is the oldest.

    :param stored: The stored row's time.
    :param sent: The answer's.
    :return: The condition.
    """
    return or_(stored.is_(None), sent >= stored)


def _merged(
    table: Table,
    new: ReadOnlyColumnCollection[str, KeyedColumnElement[Any]],
    *,
    home: bool | None,
) -> dict[str, ColumnElement[Any]]:
    """
    Say what each column of a shared row becomes when an answer sends it again.

    An answer at least as new as the stored row's replaces it; an older one only fills its
    blanks, except in a price, which an answer sends whole and an older one leaves as it is. An
    offer, which answers describe in parts, keeps what the newer answer leaves blank; its
    columns that depend on the country follow the newest answer from the home country, and an
    answer from abroad only fills their blanks. A row with no time is older than any with one.

    :param table: The shared table.
    :param new: The columns the answer sends, as the upsert's ``excluded`` names them.
    :param home: For an offer, whether the answer came from the home country; else ``None``.
    :return: Each column's new value, times included.
    """
    old = table.c
    newer = _newer(old.fetched_at, new.fetched_at)
    merged: dict[str, ColumnElement[Any]] = {
        "fetched_at": case((newer, new.fetched_at), else_=old.fetched_at)
    }
    home_newer = _newer(old.home_fetched_at, new.home_fetched_at) if home else newer
    if home:
        merged["home_fetched_at"] = case(
            (home_newer, new.home_fetched_at), else_=old.home_fetched_at
        )
    for column in table.columns:
        name = column.name
        if column.primary_key or column.computed is not None or name in _TIMES:
            continue
        filled = coalesce(old[name], new[name])
        if home is None:
            older = old[name] if table.name in _WHOLE else filled
            merged[name] = case((newer, new[name]), else_=older)
        elif name not in COUNTRY_DEPENDENT:
            merged[name] = case((newer, coalesce(new[name], old[name])), else_=filled)
        elif home:
            merged[name] = case((home_newer, coalesce(new[name], old[name])), else_=filled)
        else:
            merged[name] = filled
    return merged


def _gather(
    groups: MutableMapping[str, dict[tuple[object, ...], tuple[str, list[dict[str, object]]]]],
    rows: Rows,
    fetched_at: str,
) -> None:
    """
    Add an answer's groups of offer rows to a batch's, where no newer answer gave them.

    A group the answer empties counts: it empties the stored one.

    :param groups: The batch's groups, by table, then by key, with when their answer was
        fetched.
    :param rows: The answer's rows.
    :param fetched_at: When the answer was fetched.
    """
    for name, (columns, _) in _GROUPED.items():
        found = groups.setdefault(name, {})
        by_group: dict[tuple[object, ...], list[dict[str, object]]]
        by_group = {key: [] for key in rows.replaced.get(name, ())}
        for row in rows.tables.get(name, ()):
            by_group.setdefault(tuple(row[column] for column in columns), []).append(row)
        for key, group in by_group.items():
            if key not in found or fetched_at >= found[key][0]:
                found[key] = (fetched_at, group)


class Writer:
    """Write a load's rows, keeping what it finds and what it writes."""

    def __init__(self, connection: Connection, *, home: str) -> None:
        """
        Prepare to write on *connection*, reading the lookups already stored.

        :param connection: The load's connection, inside its transaction, foreign keys off.
        :param home: The profile's home country, whose word on an offer stands.
        """
        self._connection = connection
        self._home = home
        self._known: dict[str, dict[tuple[object, ...], dict[str, object]]] = {}
        for name in _KNOWN:
            table = _TABLES[name]
            keys = [column.name for column in table.primary_key.columns]
            self._known[name] = {
                tuple(row[key] for key in keys): dict(row)
                for row in connection.execute(select(table)).mappings()
            }
        self._credits: dict[tuple[str, int | None], int] = {}
        self.findings: Findings = Findings()
        """Lookup values that differ from the ones already known."""
        self.loaded: Counter[str] = Counter()
        """Rows written, by table."""
        self.blank_parents: Counter[str] = Counter()
        """Blank rows added for references to missing rows, by table."""

    def clear(
        self,
        tables: Iterable[type[SteamBase]],
        keys: Collection[int] | None,
        *,
        by: str = "appid",
    ) -> None:
        """
        Delete the rows of some apps or packages, or every row, of some tables.

        :param tables: The tables.
        :param keys: The apps or packages whose rows go, or ``None`` for every row.
        :param by: The column that names them.
        """
        for model in tables:
            table = cast("Table", model.__table__)
            if keys is None:
                self._connection.execute(delete(table))
                continue
            for chunk in itertools.batched(keys, CHUNK, strict=False):
                self._connection.execute(delete(table).where(table.c[by].in_(chunk)))

    def apps(self, batch: Sequence[tuple[Described, str, str]]) -> None:
        """
        Replace apps in place: their own rows go, and what their store items say is written.

        A row apps share keeps the newest answer's values, whatever order the answers load in.

        :param batch: Each app's store item turned into rows, with the country that sent it and
            when it was fetched, as the load's stamps give it.
        """
        self.clear(STORE_ITEM_TABLES, [described.item.id for described, _, _ in batch])
        combined = {True: Rows(), False: Rows()}
        groups: dict[str, dict[tuple[object, ...], tuple[str, list[dict[str, object]]]]] = {}
        for described, country, fetched_at in batch:
            rows = described.rows
            _stamp(rows, fetched_at, home=country == self._home)
            for ref in described.credits:
                rows.add(
                    AppCredit,
                    appid=described.item.id,
                    role=ref.role,
                    position=ref.position,
                    credit_id=self._credit_id(ref),
                )
            _gather(groups, rows, fetched_at)
            for name, table_rows in rows.tables.items():
                if name not in _GROUPED:
                    combined[country == self._home].tables[name].extend(table_rows)
        # Blank parents only once every app's own row is in: one added between the two writes
        # would take the place of an app the second one writes, whose row then loses.
        self.write(combined[False], home=False, parents=False)
        self.write(combined[True], home=True, parents=False)
        grouped = self._groups(groups)
        for rows in (combined[False], combined[True], grouped):
            self._blank_parents(rows)

    def _groups(
        self,
        groups: Mapping[str, Mapping[tuple[object, ...], tuple[str, Sequence[dict[str, object]]]]],
    ) -> Rows:
        """
        Replace groups of an offer's rows: those of its discounts, apps, categories, descriptors.

        Only an answer at least as new as the one that last wrote the group's guard replaces
        it; the guards are written first.

        :param groups: Each table's groups, by key, with when their answer was fetched and their
            new rows, possibly none.
        :return: The rows written.
        """
        written = Rows()
        for name, by_group in groups.items():
            table = _TABLES[name]
            columns, _ = _GROUPED[name]
            newest = self._newest(name, by_group)
            grouping = tuple_(*(table.c[column] for column in columns))
            for chunk in itertools.batched(newest, CHUNK, strict=False):
                self._connection.execute(delete(table).where(grouping.in_(chunk)))
            values = _complete(table, itertools.chain.from_iterable(newest.values()))
            if values:
                self._connection.execute(insert(table).on_conflict_do_nothing(), values)
            written.tables[name].extend(values)
            self.loaded[name] += len(values)
        return written

    def _newest(
        self,
        name: str,
        by_group: Mapping[tuple[object, ...], tuple[str, Sequence[dict[str, object]]]],
    ) -> dict[tuple[object, ...], Sequence[dict[str, object]]]:
        """
        Pick the groups of one table that their answers may replace.

        :param name: The table.
        :param by_group: Its groups, by key, with when their answer was fetched and their rows.
        :return: The rows of the groups to replace, by key: those whose answer is at least as new
            as their guard's, and, for a guard any answer naming the offer writes, those nothing
            stored.
        """
        table = _TABLES[name]
        columns, guard = _GROUPED[name]
        width = len(_TABLES[guard].primary_key.columns)
        stored = self._times(_TABLES[guard], {key[:width] for key in by_group})
        newest = {
            key: group
            for key, (fetched_at, group) in by_group.items()
            if (known := stored.get(key[:width])) is None or fetched_at >= known
        }
        if guard == "offer":
            older = [key for key in by_group if key not in newest]
            present = self._present(table, columns, older)
            newest.update((key, by_group[key][1]) for key in older if key not in present)
        return newest

    def _present(
        self, table: Table, columns: Sequence[str], keys: Collection[tuple[object, ...]]
    ) -> set[tuple[object, ...]]:
        """
        Tell which groups of a table hold a row.

        :param table: The table.
        :param columns: The columns that key its groups.
        :param keys: The groups' keys.
        :return: The keys of the groups holding at least one row.
        """
        keyed = [table.c[column] for column in columns]
        present: set[tuple[object, ...]] = set()
        for chunk in itertools.batched(keys, CHUNK, strict=False):
            query = select(*keyed).distinct().where(tuple_(*keyed).in_(chunk))
            present.update(tuple(row) for row in self._connection.execute(query))
        return present

    def _times(
        self, table: Table, keys: Collection[tuple[object, ...]]
    ) -> dict[tuple[object, ...], str | None]:
        """
        Read when the answers that last wrote some shared rows were fetched.

        :param table: A shared table.
        :param keys: The rows' primary keys.
        :return: Each stored row's time, by its key; ``None`` for a blank row.
        """
        columns = list(table.primary_key.columns)
        times: dict[tuple[object, ...], str | None] = {}
        for chunk in itertools.batched(keys, CHUNK, strict=False):
            query = select(*columns, table.c.fetched_at).where(tuple_(*columns).in_(chunk))
            times.update({tuple(row[:-1]): row[-1] for row in self._connection.execute(query)})
        return times

    def write(self, rows: Rows, *, home: bool, parents: bool = True) -> None:
        """
        Write rows by their tables' rules; rows of an app's own tables must be cleared first.

        :param rows: The rows.
        :param home: Whether they came from the home country, whose word on an offer stands.
        :param parents: Whether to give references to missing rows blank ones.
        """
        for name, table_rows in rows.tables.items():
            table = _TABLES[name]
            values = _complete(table, table_rows)
            if name in _SHARED:
                self._shared(table, values, home=home if name == "offer" else None)
            elif name in _REPLACED:
                self._connection.execute(insert(table).prefix_with("OR REPLACE"), values)
            elif name in _KNOWN:
                self._lookups(table, values)
            else:  # an app's own rows, cleared first; an offer's groups are replaced by apps()
                self._connection.execute(insert(table).on_conflict_do_nothing(), values)
            self.loaded[name] += len(values)
        if parents:
            self._blank_parents(rows)

    def _shared(
        self, table: Table, values: Sequence[Mapping[str, object]], *, home: bool | None
    ) -> None:
        """
        Merge rows apps share, so that each keeps the newest answer's values.

        :func:`_merged` says how.

        :param table: The shared table.
        :param values: Its rows.
        :param home: For an offer, whether they came from the home country; ``None`` otherwise.
        """
        statement = insert(table)
        keys = [column.name for column in table.primary_key.columns]
        merged = _merged(table, statement.excluded, home=home)
        upsert = statement.on_conflict_do_update(index_elements=keys, set_=merged)
        self._connection.execute(upsert, list(values))

    def _lookups(self, table: Table, values: Sequence[Mapping[str, object]]) -> None:
        """
        Merge lookup values, reporting one that differs from the value already known.

        :param table: The lookup table.
        :param values: Its rows.
        """
        keys = [column.name for column in table.primary_key.columns]
        known = self._known[table.name]
        for row in values:
            stored = known.setdefault(tuple(row[key] for key in keys), {})
            for column, value in row.items():
                if column in keys or value is None:
                    continue
                if stored.get(column) not in (None, value):
                    self.findings.mismatches[f"{table.name}.{column}"] += 1
                stored[column] = value
        statement = insert(table)
        merged = {
            column.name: coalesce(statement.excluded[column.name], table.c[column.name])
            for column in table.columns
            if not column.primary_key
        }
        self._connection.execute(
            statement.on_conflict_do_update(index_elements=keys, set_=merged), list(values)
        )

    def _credit_id(self, ref: CreditRef) -> int:
        """
        Give a credit its id, numbering it the first time it appears.

        :param ref: The credit, as a store item names it.
        :return: Its id.
        """
        key = (ref.name, ref.creator_id)
        if key not in self._credits:
            self._connection.execute(
                insert(Credit).on_conflict_do_nothing(),
                [{"name": ref.name, "creator_id": ref.creator_id}],
            )
            found = select(Credit.credit_id).where(Credit.name == ref.name)
            found = found.where(
                Credit.creator_id.is_(None)
                if ref.creator_id is None
                else Credit.creator_id == ref.creator_id
            )
            self._credits[key] = self._connection.execute(found).scalar_one()
            credit = Rows()
            credit.add(
                Credit, credit_id=self._credits[key], name=ref.name, creator_id=ref.creator_id
            )
            self._blank_parents(credit)
        return self._credits[key]

    def _blank_parents(self, rows: Rows) -> None:
        """
        Give every reference in *rows* to a missing row of a filled table a blank row.

        The keys come from the rows themselves, through the tables' foreign keys, so nothing
        scans a table.

        :param rows: Rows just written.
        """
        for name, table_rows in rows.tables.items():
            for constraint in _TABLES[name].foreign_key_constraints:
                parent = constraint.referred_table
                if parent.name not in FILLED_PARENTS:
                    continue
                columns = [column.name for column in constraint.columns]
                targets = [element.column.name for element in constraint.elements]
                keys = {tuple(row.get(column) for column in columns) for row in table_rows}
                missing = [dict(zip(targets, key, strict=True)) for key in keys if None not in key]
                if not missing:
                    continue
                before = self._changes()
                self._connection.execute(insert(parent).prefix_with("OR IGNORE"), missing)
                self.blank_parents[parent.name] += self._changes() - before

    def _changes(self) -> int:
        """
        Tell how many rows this connection has changed so far.

        :return: SQLite's ``total_changes()``.
        """
        return int(self._connection.exec_driver_sql("SELECT total_changes()").scalar_one())
