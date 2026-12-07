from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.utils.crypto import constant_time_compare
from django.utils.http import base36_to_int

DUREE_VALIDITE_SECONDES = 7 * 24 * 3600


class GenerateurJetonSignalements(PasswordResetTokenGenerator):
    """Jeton « définir mon mot de passe » du module, valable 7 jours.

    Même mécanisme que le jeton Django standard (invalidé dès que le mot de passe
    change ou à la connexion suivante), avec un sel et une durée propres au module,
    sans toucher à PASSWORD_RESET_TIMEOUT dans settings.py."""
    key_salt = "signalements.jetons.GenerateurJetonSignalements"

    def check_token(self, user, token):
        if not (user and token):
            return False
        try:
            ts_b36, _ = token.split("-")
            ts = base36_to_int(ts_b36)
        except ValueError:
            return False
        for secret in [self.secret, *self.secret_fallbacks]:
            if constant_time_compare(self._make_token_with_timestamp(user, ts, secret), token):
                break
        else:
            return False
        return (self._num_seconds(self._now()) - ts) <= DUREE_VALIDITE_SECONDES


generateur_jeton = GenerateurJetonSignalements()
