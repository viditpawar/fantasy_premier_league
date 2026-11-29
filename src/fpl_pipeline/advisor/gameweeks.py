"""When a gameweek's results are complete enough to learn from.

FPL marks a gameweek ``finished`` only after its final data check, often a
day after the last match. Every fixture is ``finished_provisional`` as soon as
its match ends, so a gameweek whose fixtures all carry that flag has known
results (bonus may still be confirmed). The advisor treats such a gameweek
as completed; the next ingest after FPL's check replaces provisional values.
"""

# SQL predicate over a ``gameweeks`` row aliased ``g``.
COMPLETED = """(
    g.finished
    or (
        exists (select 1 from fixtures f where f.season = g.season and f.gameweek = g.id)
        and not exists (
            select 1 from fixtures f
            where f.season = g.season and f.gameweek = g.id
                and not (f.finished or f.finished_provisional)
        )
    )
)"""

LATEST_COMPLETED = f"select max(g.id) from gameweeks g where g.season = %s and {COMPLETED}"
