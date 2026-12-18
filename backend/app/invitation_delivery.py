import logging

import httpx


logger = logging.getLogger(__name__)


class InvitationDelivery:
    def __init__(self, sender, key, *, transport=None):
        self.sender = sender
        self.client = httpx.Client(
            base_url="https://api.resend.com", headers={"Authorization": f"Bearer {key.get_secret_value()}"},
            timeout=httpx.Timeout(8, connect=3, pool=3), trust_env=False, follow_redirects=False, transport=transport,
        )

    def send(self, invitation_id, email, link):
        try:
            response = self.client.post("/emails", headers={"Idempotency-Key": f"memora-invite-{invitation_id}"}, json={
                "from": self.sender, "to": [email], "subject": "MEMORA workspace invitation",
                "text": f"You have been invited to join a MEMORA workspace. Sign in with this email address to respond.\n\n{link}\n\nThis invitation expires after seven days.",
            })
            if response.is_success:
                result = response.json()
                if isinstance(result, dict) and isinstance(result.get("id"), str) and result["id"]:
                    return "submitted"
            logger.warning("Invitation delivery could not be confirmed (HTTP %s).", response.status_code)
        except (httpx.RequestError, ValueError):
            logger.warning("Invitation delivery could not be confirmed.")
        return "unconfirmed"

    def close(self):
        self.client.close()
