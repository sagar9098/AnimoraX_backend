from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.accounts.otp.models import OTPRequest


class Command(BaseCommand):
    help = "Expire overdue OTP requests and erase any remaining OTP hashes."

    def handle(self, *args, **options):
        expired_count = OTPRequest.objects.filter(
            Q(status=OTPRequest.Status.PENDING) | Q(status=OTPRequest.Status.SENT),
            expires_at__lte=timezone.now(),
        ).update(
            status=OTPRequest.Status.EXPIRED,
            code_hash="",
            updated_at=timezone.now(),
        )
        self.stdout.write(
            self.style.SUCCESS(f"Expired {expired_count} OTP request(s).")
        )
