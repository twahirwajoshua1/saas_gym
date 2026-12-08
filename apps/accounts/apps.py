from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Login accounts: who can sign in, and how."""

    name = "apps.accounts"
    verbose_name = "Accounts"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_logged_out

        from apps.accounts import signins
        from apps.accounts.models import SignInEvent

        def signed_in(sender, request, user, **kwargs):
            signins.record(SignInEvent.Kind.SIGNED_IN, user=user, request=request)

        def signed_out(sender, request, user, **kwargs):
            if user is not None:
                signins.record(SignInEvent.Kind.SIGNED_OUT, user=user, request=request)

        user_logged_in.connect(signed_in, dispatch_uid="signin-log-in")
        user_logged_out.connect(signed_out, dispatch_uid="signin-log-out")
