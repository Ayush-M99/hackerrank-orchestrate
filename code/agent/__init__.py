"""LLM agent layer: an investigator that drives the audit engine through read-only tools.

The engine stays the source of truth for steps; the agent contributes facts (intent labels,
account choice among workflow candidates, review notes) that the engine and validator gate.
"""
