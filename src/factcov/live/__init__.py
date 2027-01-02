"""FactCov Live: facts about incidents arrive over time, and every open report is checked again.

web.py     takes facts and edits, and tells every open page what changed
worker.py  checks reports; any number of them can run
store.py   the PostgreSQL tables both use (schema.sql)
"""
