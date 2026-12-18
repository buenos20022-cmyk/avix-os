import base64, importlib.util as u
s = u.spec_from_file_location("k", __import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), "avix-key.py")); k = u.module_from_spec(s); s.loader.exec_module(k)
b = base64.b32encode(b"12345678901234567890").decode()
got = [k.totp(b, t // 30) for t in (59, 1111111109, 1234567890, 2000000000)]
want = ["287082", "081804", "005924", "279037"]   # RFC 6238, SHA1, последние 6 цифр
print(got, "OK" if got == want else "НЕ СОВПАДАЕТ")
