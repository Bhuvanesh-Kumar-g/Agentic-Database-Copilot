import re
from dataclasses import dataclass

_ALLOWED = {
    "read_only":   {"SELECT"},
    "read_modify": {"SELECT","INSERT","UPDATE","DELETE"},
    "admin":       {"SELECT","INSERT","UPDATE","DELETE","ALTER","DROP","TRUNCATE","CREATE"},
}
_CONFIRM = {"DELETE","UPDATE","DROP","TRUNCATE"}
_CONFIRM_MSG = {
    "DELETE":   "This will permanently delete rows. Continue?",
    "UPDATE":   "This will modify existing rows. Continue?",
    "DROP":     "⚠ This will DROP a table and all its data. Type CONFIRM to proceed.",
    "TRUNCATE": "⚠ This will remove ALL rows. Type CONFIRM to proceed.",
}

@dataclass
class SafetyResult:
    allowed: bool
    requires_confirmation: bool = False
    confirmation_message: str = ""
    blocked_reason: str = ""

def check_safety(sql: str, permission: str, confirmed: bool = False) -> SafetyResult:
    m = re.match(r"^\s*(\w+)", sql, re.IGNORECASE)
    stmt = m.group(1).upper() if m else "UNKNOWN"
    allowed = _ALLOWED.get(permission, _ALLOWED["read_only"])
    if stmt not in allowed:
        return SafetyResult(allowed=False,
            blocked_reason=f"'{stmt}' not allowed in '{permission}' mode. Allowed: {', '.join(sorted(allowed))}.")
    if stmt in _CONFIRM and not confirmed:
        return SafetyResult(allowed=True, requires_confirmation=True,
            confirmation_message=_CONFIRM_MSG.get(stmt,"Destructive operation — continue?"))
    return SafetyResult(allowed=True)
