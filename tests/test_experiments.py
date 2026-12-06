from datetime import date

from fpl_nexus.evaluate import experiments

DOC = """# Evaluation

## Experiment record

| Date | Experiment | Tuned on | Result | Decision |
| --- | --- | --- | --- | --- |
| 5 Dec | Match model | 2022-25 | Beats the league average | Kept (shadow) |
| 6 Dec | Phase 5 backtest: nexus, blend | – | Top five 4.33 | No switch |

## Experiment tracking

| Not | a | row | of | this |
"""


def test_doc_rows_read_only_the_record_table():
    rows = experiments.doc_rows(DOC)
    assert [r["name"] for r in rows] == ["Match model", "Phase 5 backtest: nexus, blend"]
    assert rows[0]["run_on"] == date(2026, 12, 5) and rows[0]["tuned_on"] == "2022-25"
    assert rows[1]["tuned_on"] is None and rows[1]["decision"] == "No switch"


class _Log:
    """A stand-in connection holding the log in memory; it only answers the two queries `record` makes."""

    def __init__(self):
        self.rows = []
        self._result = None

    def execute(self, sql, params):
        if sql.lstrip().startswith("select"):
            self._result = next((1 for r in self.rows if (r[0], r[1], r[3]) == params), None)
        else:
            self.rows.append(params)
        return self

    def fetchone(self):
        return None if self._result is None else (self._result,)


def test_record_appends_once_and_backfill_is_idempotent():
    log = _Log()
    assert experiments.backfill(log, DOC) == 2
    assert experiments.backfill(log, DOC) == 0
    assert experiments.record(log, "Match model", "Beats the league average", "Rejected", run_on=date(2026, 12, 5)) is False
    assert experiments.record(log, "Match model", "A new result", "Rejected", run_on=date(2026, 12, 7)) is True
    assert len(log.rows) == 3 and log.rows[-1][4] == "Rejected"
