import base64
import hashlib
import hmac
import http.client
import json
import math
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from threading import Lock


_JWKS_TTL = 300
_JWKS_REFRESH_COOLDOWN = 30
_JWKS_RETRY_DELAY = 5
_JWKS_STALE_GRACE = 30
_BASE64URL = re.compile(r'[A-Za-z0-9_-]+')
_SHA256_DIGEST_INFO_PREFIX = bytes.fromhex('3031300d060960864801650304020105000420')


class _JWKSCacheEntry:
    def __init__(self):
        self.snapshot = (float('-inf'), {})
        self.refresh_after = float('-inf')
        self.retry_after = float('-inf')
        self.allow_stale = False
        self.lock = Lock()


_jwks_cache = {}
_jwks_cache_lock = Lock()


def _b64url_decode(data):
    if not isinstance(data, str) or len(data) % 4 == 1 or _BASE64URL.fullmatch(data) is None:
        return None

    return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))


def _load_json_object(data):
    if data is None:
        return None

    invalid_constant = False

    def mark_invalid_constant(_):
        nonlocal invalid_constant
        invalid_constant = True

    try:
        value = json.loads(data.decode('utf-8'), parse_constant=mark_invalid_constant)
    except (ValueError, RecursionError):
        return None

    return value if not invalid_constant and isinstance(value, dict) else None


def _rsa_signing_key(jwk):
    if jwk.get('kty') != 'RSA' or jwk.get('use', 'sig') != 'sig' or jwk.get('alg', 'RS256') != 'RS256':
        return None

    if 'key_ops' in jwk and (not isinstance(jwk['key_ops'], list) or 'verify' not in jwk['key_ops']):
        return None

    modulus = _b64url_decode(jwk.get('n'))
    exponent = _b64url_decode(jwk.get('e'))

    if modulus is None or exponent is None:
        return None

    n = int.from_bytes(modulus, 'big')
    e = int.from_bytes(exponent, 'big')

    if n.bit_length() < 2048 or n % 2 == 0 or not 3 <= e < n or e % 2 == 0:
        return None

    return n, e


def _https_origin(url):
    parts = urllib.parse.urlsplit(url)

    if parts.scheme != 'https' or not parts.hostname or parts.username is not None:
        return None

    return parts.hostname, 443 if parts.port is None else parts.port


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _https_origin(req.full_url) != _https_origin(newurl):
            return None

        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_https(request):
    # Other Functions in this worker can change urllib's default HTTPS context.
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _SameOriginRedirectHandler(),
    )
    return opener.open(request, timeout=5)


def _fetch_jwks(jwks_url):
    if _https_origin(jwks_url) is None:
        return None

    with _open_https(jwks_url) as response:
        jwks = _load_json_object(response.read())

    if jwks is None or not isinstance(jwks.get('keys'), list):
        return None

    keys = {}

    for jwk in jwks['keys']:
        if not isinstance(jwk, dict) or not isinstance(jwk.get('kid'), str) or not jwk['kid']:
            continue

        key = _rsa_signing_key(jwk)

        if key is not None:
            keys[jwk['kid']] = key

    return keys


def _cached_key(entry, kid, now):
    expires_at, keys = entry.snapshot
    return keys.get(kid) if now < expires_at else None


def _stale_key(entry, kid, now):
    expires_at, keys = entry.snapshot
    return keys.get(kid) if entry.allow_stale and now < expires_at + _JWKS_STALE_GRACE else None


def _is_transient_fetch_error(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code == 429 or 500 <= error.code < 600

    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    return isinstance(reason, (OSError, http.client.HTTPException)) and not isinstance(reason, ssl.SSLError)


def _find_jwk(jwks_url, kid):
    with _jwks_cache_lock:
        entry = _jwks_cache.get(jwks_url)

        if entry is None:
            entry = _JWKSCacheEntry()
            _jwks_cache[jwks_url] = entry

    key = _cached_key(entry, kid, time.monotonic())

    if key is not None:
        return key

    with entry.lock:
        now = time.monotonic()
        key = _cached_key(entry, kid, now)

        if key is not None:
            return key

        if now < entry.retry_after:
            return _stale_key(entry, kid, now)

        had_fresh_keys = now < entry.snapshot[0]

        if had_fresh_keys and now < entry.refresh_after:
            return None

        transient_error = False
        try:
            keys = _fetch_jwks(jwks_url)
        except (OSError, http.client.HTTPException, ValueError) as error:
            keys = None
            transient_error = _is_transient_fetch_error(error)

        now = time.monotonic()
        if keys is None:
            if had_fresh_keys:
                entry.refresh_after = now + _JWKS_REFRESH_COOLDOWN

            entry.allow_stale = transient_error
            entry.retry_after = now + (_JWKS_RETRY_DELAY if transient_error else _JWKS_REFRESH_COOLDOWN)
            return _stale_key(entry, kid, now)

        entry.allow_stale = False
        entry.snapshot = now + _JWKS_TTL, keys

        if had_fresh_keys or kid not in keys:
            entry.refresh_after = now + _JWKS_REFRESH_COOLDOWN

        return keys.get(kid)


def _verify_rs256(signing_input, signature, key):
    n, e = key
    key_size = (n.bit_length() + 7) // 8

    if len(signature) != key_size:
        return False

    signature_int = int.from_bytes(signature, 'big')

    if signature_int >= n:
        return False

    encoded_message = pow(signature_int, e, n).to_bytes(key_size, 'big')
    digest_info = _SHA256_DIGEST_INFO_PREFIX + hashlib.sha256(signing_input).digest()
    padding_length = key_size - len(digest_info) - 3
    expected = b'\x00\x01' + b'\xff' * padding_length + b'\x00' + digest_info

    return hmac.compare_digest(encoded_message, expected)


def _is_numeric_date(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _validate_claims(claims, audience, issuer):
    now = time.time()
    expires_at = claims.get('exp')

    if not _is_numeric_date(expires_at) or now >= expires_at:
        return False

    for name in ('nbf', 'iat'):
        if name in claims and (not _is_numeric_date(claims[name]) or now < claims[name]):
            return False

    if claims.get('iss') != issuer:
        return False

    permissions = claims.get('permissions', [])

    if not isinstance(permissions, list) or not all(isinstance(permission, str) for permission in permissions):
        return False

    aud = claims.get('aud')

    if isinstance(aud, str):
        return aud == audience

    return (
        isinstance(aud, list)
        and all(isinstance(item, str) and item for item in aud)
        and audience in aud
    )


def verify_token(token, jwks_url, audience, issuer, algorithms=['RS256']):
    try:
        if algorithms != ['RS256']:
            return None

        if not all(isinstance(value, str) and value for value in (token, jwks_url, audience, issuer)):
            return None

        api_audience = os.environ.get('AUTH0_API_AUDIENCE')

        if api_audience is not None and audience != api_audience:
            return None

        segments = token.split('.', 3)

        if len(segments) != 3:
            return None

        header_b64, payload_b64, signature_b64 = segments
        header = _load_json_object(_b64url_decode(header_b64))

        if header is None or header.get('alg') != 'RS256' or 'crit' in header or 'b64' in header:
            return None

        kid = header.get('kid')

        if not isinstance(kid, str) or not kid:
            return None

        signature = _b64url_decode(signature_b64)
        payload = _b64url_decode(payload_b64)

        if signature is None or payload is None:
            return None

        key = _find_jwk(jwks_url, kid)
        signing_input = f'{header_b64}.{payload_b64}'.encode('ascii')

        if key is None or not _verify_rs256(signing_input, signature, key):
            return None

        claims = _load_json_object(payload)
        return claims if claims is not None and _validate_claims(claims, audience, issuer) else None
    except Exception:
        return None


def verify_api_request(authorization, required_permission=None):
    if not isinstance(authorization, str):
        return None

    parts = authorization.split()

    if len(parts) != 2 or parts[0].lower() != 'bearer':
        return None

    token = parts[1]
    claims = verify_token(
        token,
        os.environ.get('AUTH0_JWKS_URL'),
        os.environ.get('AUTH0_API_AUDIENCE'),
        os.environ.get('AUTH0_ISSUER'),
        [os.environ.get('AUTH0_ALGORITHM')],
    )

    if claims is None or (required_permission is not None and required_permission not in claims.get('permissions', [])):
        return None

    return token, claims


def matches_user_identifier(identifier, token, claims):
    subject = claims.get('sub')

    if not isinstance(identifier, str) or not identifier or not isinstance(subject, str) or not subject:
        return False

    if identifier == subject or (claims.get('email_verified') is True and claims.get('email') == identifier):
        return True

    issuer = os.environ.get('AUTH0_ISSUER')

    if not issuer or claims.get('iss') != issuer:
        return False

    try:
        if _https_origin(issuer) is None:
            return False

        userinfo_url = issuer.rstrip('/') + '/userinfo'
        if not isinstance(claims.get('aud'), list) or userinfo_url not in claims['aud']:
            return False

        request = urllib.request.Request(userinfo_url, headers={'Authorization': f'Bearer {token}'})
        
        with _open_https(request) as response:
            profile = _load_json_object(response.read())
            
    except (OSError, http.client.HTTPException, ValueError):
        return False

    return (
        profile is not None
        and profile.get('sub') == subject
        and profile.get('email_verified') is True
        and profile.get('email') == identifier
    )
