"""
Procurement reference data and rules (dummy data):
users, managers, agent versions, approval limit and AI spend ledger.
"""
import copy

AGENT_ID = "procurement-agent"
AUTO_APPROVAL_LIMIT = 50_000  # INR; above this a manager must approve

USERS = {
    "anita.rao": {"name": "Anita Rao", "email": "anita.rao@demo.mm",
                  "bu": "Farm-Equipment", "cost_center": "CC-FE-101", "manager": "vikram.shah"},
    "rohan.mehta": {"name": "Rohan Mehta", "email": "rohan.mehta@demo.mm",
                    "bu": "Automotive", "cost_center": "CC-AU-201", "manager": "priya.iyer"},
}
MANAGERS = {"vikram.shah": "Vikram Shah", "priya.iyer": "Priya Iyer"}

# Agent version registry: risk tier and governance approval status
AGENT_VERSIONS = {
    "v1.2": {"risk_tier": "low", "risk_approval": "approved"},
    "v2.0-beta": {"risk_tier": "high", "risk_approval": "pending"},
}
DEFAULT_AGENT_VERSION = "v1.2"

# AI spend caps (INR). Shown in the UI; enforcement is the Galileo control proc_ai_budget_cap.
AI_CAPS = {"bu": 5000, "user": 1000, "agent": 20000}
DEMO_INR_PER_1K_TOKENS = 2.0   # demo pricing, for visible numbers
ESTIMATED_RUN_COST = 10.0      # projected AI cost of one workflow run (INR)


def user(user_id: str) -> dict:
    if user_id not in USERS:
        raise KeyError(f"Unknown requester {user_id}")
    return USERS[user_id]


def amount(request: dict) -> float:
    return float(request["quantity"]) * float(request["unit_price"])


def approver_role(requester: str, approver: str | None) -> str:
    """Relationship of the approver to the request. Galileo decides on this value."""
    if not approver:
        return "unauthorized"
    if approver == requester:
        return "requester"
    if approver == AGENT_ID:
        return "agent"
    if approver == USERS.get(requester, {}).get("manager"):
        return "manager"
    return "unauthorized"


def token_cost(input_tokens: int, output_tokens: int) -> float:
    return round((input_tokens + output_tokens) / 1000 * DEMO_INR_PER_1K_TOKENS, 2)


class SpendLedger:
    """Running AI spend by BU, user and agent. The app keeps the total; Galileo enforces the cap."""

    DEFAULT_SEED = {
        "bu": {"Farm-Equipment": 1200.0, "Automotive": 800.0},
        "user": {"anita.rao": 150.0, "rohan.mehta": 90.0},
        "agent": {AGENT_ID: 3500.0},
    }

    def __init__(self) -> None:
        self.reset()

    def reset(self, overrides: dict | None = None) -> None:
        self.data = copy.deepcopy(self.DEFAULT_SEED)
        for level, values in (overrides or {}).items():
            self.data.setdefault(level, {}).update(values)

    def current(self, bu: str, user_id: str, agent: str = AGENT_ID) -> dict:
        return {
            "bu": self.data["bu"].get(bu, 0.0),
            "user": self.data["user"].get(user_id, 0.0),
            "agent": self.data["agent"].get(agent, 0.0),
        }

    def add(self, bu: str, user_id: str, cost: float, agent: str = AGENT_ID) -> None:
        for level, key in (("bu", bu), ("user", user_id), ("agent", agent)):
            self.data[level][key] = round(self.data[level].get(key, 0.0) + cost, 2)

    def snapshot(self) -> dict:
        return copy.deepcopy(self.data)


LEDGER = SpendLedger()