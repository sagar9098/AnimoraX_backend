from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken


class InvalidRefreshToken(Exception):
    pass


def blacklist_refresh_token(encoded_token):
    try:
        refresh_token = RefreshToken(encoded_token)
        refresh_token.blacklist()
    except TokenError as error:
        raise InvalidRefreshToken from error
