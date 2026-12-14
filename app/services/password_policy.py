"""Validation for newly chosen passwords; existing login credentials are unchanged."""
import unicodedata


_COMMON_PASSWORDS = frozenset({
    "12345678", "123456789", "1234567890", "87654321", "abcdefgh",
    "qwertyuiop", "abc12345", "abc123456", "iloveyou", "changeme",
})
_COMMON_STEMS = ("password", "passw0rd", "p@ssw0rd", "admin", "administrator",
                 "welcome", "qwerty", "letmein")


def password_validation_error(password, username=""):
    """Return a useful validation message, or None; never transform the password."""
    if not isinstance(password, str) or len(password) < 8:
        return "密码至少 8 位"
    candidate = unicodedata.normalize("NFKC", password).casefold().strip()
    if len(set(candidate)) <= 1:
        return "密码不能只包含同一个重复字符"
    simplified = "".join(char for char in candidate if char.isalnum())
    if candidate in _COMMON_PASSWORDS or simplified in _COMMON_PASSWORDS:
        return "密码过于常见，请更换不易猜测的密码"
    for stem in _COMMON_STEMS:
        if candidate.startswith(stem) and all(not char.isalpha() for char in candidate[len(stem):]):
            return "密码过于常见，请更换不易猜测的密码"
    user = unicodedata.normalize("NFKC", username or "").casefold().strip()
    if user and candidate.startswith(user) and all(not char.isalpha() for char in candidate[len(user):]):
        return "密码不能与用户名相同或仅添加数字、符号后缀"
    return None
