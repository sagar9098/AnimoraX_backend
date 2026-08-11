import secrets


def generate_numeric_otp(length):
    upper_bound = 10**length
    return f"{secrets.randbelow(upper_bound):0{length}d}"
