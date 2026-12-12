"""The core: task state, snapshots, approvals, locks and the usage ledger.

Everything here is enforced by code. Agents can ask the core to move a task forward,
but the core decides whether the move is allowed.
"""
