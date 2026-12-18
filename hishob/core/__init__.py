"""Shared core of the suite: people, events and links, kept in their own database (life.db).

Modules (finance now; trips and pantry later) use only the service API in `hishob.core.life` and never query these
tables directly. Links carry ids only: no module copies another module's data.
"""
