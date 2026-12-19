"""Mock notification channel (email / Teams). Messages are kept in memory for the UI."""
import time
import uuid

OUTBOX: list[dict] = []


def send(to: str, subject: str, body: str, channel: str = "email") -> dict:
    record = {
        "id": f"MSG-{uuid.uuid4().hex[:6].upper()}",
        "channel": channel,
        "to": to,
        "subject": subject,
        "body": body,
        "sent_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    OUTBOX.append(record)
    return record


def reset() -> None:
    OUTBOX.clear()