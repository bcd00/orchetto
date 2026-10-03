"""Migration tooling for converting foreign pipeline formats to orchetto.

Currently supported sources:

* ``orchetto.migration.ploomber`` – Ploomber projects (``pipeline.yaml``
  DAGs).  Requires the optional ``migrate`` dependency group
  (``pip install "orchetto[migrate]"``) which provides PyYAML.
"""
