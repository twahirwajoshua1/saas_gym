import base64

from cryptography.hazmat.primitives import serialization
from django.core.management.base import BaseCommand
from py_vapid import Vapid01


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Command(BaseCommand):
    help = (
        "Make a new key pair for notifications on phones. Put the three lines into the "
        "server's .env yourself. Never put them in the repository or send them in a chat."
    )

    def handle(self, *args, **options):
        vapid = Vapid01()
        vapid.generate_keys()
        private = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
        public = vapid.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.stdout.write("Add these three lines to the server's .env file:\n")
        self.stdout.write(f"VAPID_PUBLIC_KEY={_b64(public)}")
        self.stdout.write(f"VAPID_PRIVATE_KEY={_b64(private)}")
        self.stdout.write("VAPID_SUBJECT=mailto:you@example.com   (a real address of yours)\n")
        self.stdout.write("Then restart the service. Keep the private key secret.")
