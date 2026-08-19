from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.utils import timezone

from accounts.models import OperatorProfile

User = get_user_model()


class Command(BaseCommand):
    help = "创建或提升超级管理员（审批通过、可登录）"

    def add_arguments(self, parser):
        parser.add_argument("--username", default="admin")
        parser.add_argument("--password", default="admin123456")
        parser.add_argument("--email", default="admin@alfonso.local")

    def handle(self, *args, **options):
        username = options["username"]
        password = options["password"]
        email = options["email"]
        now = timezone.now()

        # 本库 auth_user.last_login 可能是 NOT NULL（非 Django 默认），创建时必须给值
        user = User.objects.filter(username=username).first()
        created = False
        if user is None:
            user = User(
                username=username,
                email=email,
                is_active=True,
                is_staff=True,
                is_superuser=True,
                last_login=now,
                date_joined=now,
            )
            user.set_password(password)
            user.save()
            created = True
        else:
            user.email = email
            user.is_active = True
            user.is_staff = True
            user.is_superuser = True
            if getattr(user, "last_login", None) is None:
                user.last_login = now
            user.set_password(password)
            user.save()

        profile, _ = OperatorProfile.objects.get_or_create(
            user=user,
            defaults={
                "role": OperatorProfile.ROLE_SUPER,
                "operator_type": OperatorProfile.TYPE_GENERAL,
                "status": OperatorProfile.ST_APPROVED,
                "display_name": "超级管理员",
            },
        )
        profile.role = OperatorProfile.ROLE_SUPER
        profile.status = OperatorProfile.ST_APPROVED
        profile.display_name = profile.display_name or "超级管理员"
        profile.updated_at = now
        profile.save()
        self.stdout.write(
            self.style.SUCCESS(
                f"super_admin ready ({'created' if created else 'updated'}): "
                f"username={username} password={password}"
            )
        )
