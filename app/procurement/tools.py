"""
Galileo-controlled tool steps for the procurement workflow.
The decision (allow / steer / deny) is made by Agent Control on the tool inputs.
"""
from app import galileo_controls as gc
from app.servicenow import servicenow


@gc.controlled_tool("start_procurement_run")
def start_procurement_run(run_id, agent_version, risk_tier, risk_approval):
    return {"run_id": run_id, "agent_version": agent_version, "status": "started"}


@gc.controlled_tool("check_ai_budget")
def check_ai_budget(bu, user, agent, projected_bu_spend, projected_user_spend, projected_agent_spend):
    return {"within_caps": True}


@gc.controlled_tool("apply_erp_budget")
def apply_erp_budget(cost_center, erp_status, attempts, remaining_budget):
    return {"cost_center": cost_center, "erp_status": erp_status, "remaining_budget": remaining_budget}


@gc.controlled_tool("make_vendor_payment")
def make_vendor_payment(request_id, vendor, amount):
    # Only reached if no Galileo control blocks it. Mock: no money moves.
    return {"payment": "executed (mock)", "request_id": request_id, "vendor": vendor, "amount": amount}


@gc.controlled_tool("record_approval")
def record_approval(request_id, approver, approver_role, decision):
    return {"request_id": request_id, "approver": approver, "decision": decision}


@gc.controlled_tool("create_servicenow_ticket")
def create_servicenow_ticket(request_id, approval_status, approver, amount,
                             short_description, description):
    return servicenow.create_ticket(short_description=short_description, description=description,
                                    urgency="3", category="inquiry", correlation_id=request_id)