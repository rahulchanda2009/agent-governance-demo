"""
ServiceNow Table API client (developer instance).
Tickets are created in the incident table, which the itil role can write to.
"""
import httpx

from app.config import settings

STATE_LABELS = {"1": "New", "2": "In Progress", "3": "On Hold",
                "6": "Resolved", "7": "Closed", "8": "Canceled"}
FIELDS = "number,sys_id,state,short_description,urgency,correlation_id,sys_created_by,sys_created_on"

_OUTAGE = {"down": False}


class ServiceNowError(Exception):
    def __init__(self, message: str, status_code: int = 500):
        self.status_code = status_code
        super().__init__(message)


def set_outage(down: bool) -> None:
    _OUTAGE["down"] = down


def outage_state() -> bool:
    return _OUTAGE["down"]


class ServiceNowClient:
    def __init__(self) -> None:
        self.base = settings.servicenow_instance
        self.auth = (settings.servicenow_user, settings.servicenow_password)

    def _request(self, method: str, path: str, **kwargs) -> dict | list:
        if _OUTAGE["down"]:
            raise ServiceNowError("ServiceNow unavailable (simulated outage)", 503)
        if not settings.servicenow_configured:
            raise ServiceNowError("ServiceNow is not configured in .env", 500)
        try:
            with httpx.Client(timeout=20, auth=self.auth,
                              headers={"Accept": "application/json",
                                       "Content-Type": "application/json"}) as client:
                response = client.request(method, f"{self.base}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise ServiceNowError(f"ServiceNow unreachable: {type(exc).__name__}: {exc}", 503)

        if response.status_code >= 400:
            raise ServiceNowError(
                f"ServiceNow returned {response.status_code}: {response.text[:200]}",
                response.status_code)
        if "json" not in response.headers.get("content-type", ""):
            raise ServiceNowError(
                "ServiceNow returned a non-JSON page. The instance may be hibernating: "
                "open it in a browser to wake it.", 503)
        return response.json().get("result", {})

    def ticket_url(self, sys_id: str) -> str:
        return f"{self.base}/nav_to.do?uri=incident.do?sys_id={sys_id}"

    def _summary(self, record: dict) -> dict:
        state = str(record.get("state", ""))
        return {
            "number": record.get("number"),
            "sys_id": record.get("sys_id"),
            "state": state,
            "state_label": STATE_LABELS.get(state, state),
            "short_description": record.get("short_description"),
            "correlation_id": record.get("correlation_id"),
            "created_by": record.get("sys_created_by"),
            "created_on": record.get("sys_created_on"),
            "url": self.ticket_url(record.get("sys_id", "")),
        }

    def ping(self) -> dict:
        result = self._request("GET", "/api/now/table/incident",
                               params={"sysparm_limit": 1, "sysparm_fields": "number"})
        return {"ok": True, "sample": result[0]["number"] if result else None}

    def create_ticket(self, short_description: str, description: str,
                      urgency: str = "3", category: str = "inquiry",
                      correlation_id: str | None = None) -> dict:
        payload = {
            "short_description": short_description,
            "description": description,
            "urgency": urgency,
            "impact": "3",
            "category": category,
        }
        if correlation_id:
            payload["correlation_id"] = correlation_id
        record = self._request("POST", "/api/now/table/incident",
                               params={"sysparm_fields": FIELDS}, json=payload)
        return self._summary(record)

    def get_ticket(self, sys_id: str) -> dict:
        record = self._request("GET", f"/api/now/table/incident/{sys_id}",
                               params={"sysparm_fields": FIELDS})
        return self._summary(record)

    def update_ticket(self, sys_id: str, work_notes: str | None = None, **fields) -> dict:
        payload = dict(fields)
        if work_notes:
            payload["work_notes"] = work_notes
        record = self._request("PATCH", f"/api/now/table/incident/{sys_id}",
                               params={"sysparm_fields": FIELDS}, json=payload)
        return self._summary(record)


servicenow = ServiceNowClient()