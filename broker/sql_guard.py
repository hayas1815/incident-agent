"""Strict AST-based read-only SQL validator using sqlglot (fail closed)."""

from __future__ import annotations

from sqlglot import exp, parse

from broker.sources import BlockedOperation

_SET_OP_NODES = (exp.Union, exp.Intersect, exp.Except)

_FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Grant,
    exp.Revoke,
    exp.Copy,
    exp.Export,
    exp.Into,
    exp.Command,
    exp.Pragma,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Set,
    exp.Use,
    exp.LoadData,
    exp.Execute,
    exp.Lock,
    exp.Attach,
    exp.Detach,
    exp.Replace,
    exp.Cache,
    exp.Uncache,
)


def _validate_root_branch(node: exp.Expression | None) -> None:
    if isinstance(node, exp.Select):
        return
    if isinstance(node, _SET_OP_NODES):
        _validate_root_branch(node.this)
        _validate_root_branch(node.expression)
        return
    node_name = type(node).__name__ if node is not None else "None"
    raise BlockedOperation(
        f"Only SELECT (and UNION/INTERSECT/EXCEPT of SELECT) is allowed, got {node_name}"
    )


def validate_readonly_sql(sql: str, dialect: str | None = None) -> str:
    """Validate that ``sql`` is a single read-only query and return normalized SQL.

    Fails closed on parse errors, multiple statements, forbidden AST nodes
    (writes, DDL, DCL, commands, locks, ``SELECT ... INTO``, data-modifying
    CTEs), or any root/branch that is not a plain ``SELECT``.
    """
    if not isinstance(sql, str) or not sql.strip():
        raise BlockedOperation("SQL query must not be empty")

    try:
        parsed = parse(sql, read=dialect)
    except Exception as exc:
        raise BlockedOperation(f"SQL failed read-only parse: {type(exc).__name__}") from exc

    statements = [stmt for stmt in parsed if stmt is not None]
    if len(statements) != 1:
        raise BlockedOperation(
            f"Exactly one SQL statement is required, got {len(statements)}"
        )

    statement = statements[0]
    _validate_root_branch(statement)

    for node in statement.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise BlockedOperation(
                f"Disallowed SQL node detected: {type(node).__name__}"
            )
        if isinstance(node, exp.Select):
            if node.args.get("into") is not None:
                raise BlockedOperation("SELECT ... INTO is not allowed")
            if node.args.get("locks"):
                raise BlockedOperation("SELECT locking clauses (FOR UPDATE/SHARE) are not allowed")
        if isinstance(node, exp.CTE):
            _validate_root_branch(node.this)

    return statement.sql(dialect=dialect)
