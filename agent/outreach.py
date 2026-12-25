"""Draft messages for listing agents (review before sending; do not send duplicates)."""
from __future__ import annotations


def agent_email(row, sender: str = "Sourav Manna", firm: str = "Summit Dev Holdings") -> tuple[str, str]:
    first = (str(row.get("agent_name") or "").split() or ["there"])[0]
    addr = f"{row['address']}, {row['city']}, {row['state']} {row['zip']}".strip(" ,")
    subject = f"Interested buyer: {row['address']}, {row['city']}"
    body = (
        f"Hi {first},\n\n"
        f"I'm {sender} with {firm}, a real estate investment and development firm. Your listing at {addr} "
        f"(listed at ${row['price']:,.0f}) fits our criteria.\n\n"
        f"Could we schedule a showing or open-house walkthrough this week? [Add proof of funds / closing timeline only if confirmed.]\n\n"
        f"If you have any off-market or upcoming listings in {row['city']} that need work, I'd appreciate being added to your list.\n\n"
        f"Thank you,\n{sender}\n{firm}")
    return subject, body
