class MediaOperationError(Exception):
    def __init__(self, safe_code, message, *, unavailable=False):
        self.safe_code = safe_code
        self.message = message
        self.unavailable = unavailable
        super().__init__(message)
