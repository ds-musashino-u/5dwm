import base64
import hashlib
import hmac
import json
import time
import urllib.request

_jwks_cache = {}
_SHA256_DIGEST_INFO_PREFIX = bytes.fromhex('3031300d060960864801650304020105000420')


def _b64url_decode(data):
    return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))


def _get_jwks(jwks_url):

    if jwks_url not in _jwks_cache:
        with urllib.request.urlopen(jwks_url, timeout=5) as response:
            _jwks_cache[jwks_url] = json.loads(response.read())

    return _jwks_cache[jwks_url]


def _find_jwk(jwks_url, kid):
    jwks = _get_jwks(jwks_url)
    jwk = next((key for key in jwks.get('keys', []) if key.get('kid') == kid), None)

    if jwk is None:
        _jwks_cache.pop(jwks_url, None)
        jwks = _get_jwks(jwks_url)
        jwk = next((key for key in jwks.get('keys', []) if key.get('kid') == kid), None)

    return jwk


def _verify_rs256(signing_input, signature, jwk):

    n = int.from_bytes(_b64url_decode(jwk['n']), 'big')
    e = int.from_bytes(_b64url_decode(jwk['e']), 'big')
    key_size = (n.bit_length() + 7) // 8

    if len(signature) != key_size:
        return False

    signature_int = int.from_bytes(signature, 'big')

    if signature_int >= n:
        return False

    encoded_message = pow(signature_int, e, n).to_bytes(key_size, 'big')
    digest_info = _SHA256_DIGEST_INFO_PREFIX + hashlib.sha256(signing_input).digest()
    padding_length = key_size - len(digest_info) - 3

    if padding_length < 8:
        return False

    expected = b'\x00\x01' + b'\xff' * padding_length + b'\x00' + digest_info

    return hmac.compare_digest(encoded_message, expected)


def verify_token(token, jwks_url, audience, issuer, algorithms=['RS256']):
    try:
        if algorithms != ['RS256']:
            return None

        header_b64, payload_b64, signature_b64 = token.split('.')
        header = json.loads(_b64url_decode(header_b64))

        if header.get('alg') != 'RS256':
            return None

        jwk = _find_jwk(jwks_url, header.get('kid'))

        if jwk is None or jwk.get('kty') != 'RSA':
            return None

        if not _verify_rs256(f'{header_b64}.{payload_b64}'.encode('ascii'), _b64url_decode(signature_b64), jwk):
            return None

        claims = json.loads(_b64url_decode(payload_b64))
        now = int(time.time())

        if claims.get('exp', 0) <= now:
            return None

        if claims.get('nbf', 0) > now:
            return None

        if claims.get('iss') != issuer:
            return None

        aud = claims.get('aud')

        if audience not in (aud if isinstance(aud, list) else [aud]):
            return None

        return claims

    except Exception:
        return None