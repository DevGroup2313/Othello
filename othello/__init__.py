"""Othello: a local workbench that turns news and social data into story drafts.

The pipeline has six stages: collection, processing, clustering, social
ranking, review and drafting. Every stage can run by hand or automatically,
and every decision is written to an append-only audit record. The final
output is always a draft that a human must check.
"""

__version__ = "0.2.0"
