class LicenseError(Exception):
    """Safe licensing error suitable for API clients."""


class LicenseConfigurationError(LicenseError):
    pass


class LicenseVerificationError(LicenseError):
    pass


class LicenseTokenError(LicenseError):
    pass


class LicenseEntitlementError(LicenseError):
    pass
