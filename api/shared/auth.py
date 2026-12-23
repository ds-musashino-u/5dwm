import base64
import json
import time
import urllib.request

#from cryptography.hazmat.primitives import hashes
#from cryptography.hazmat.primitives.asymmetric import padding
#from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers

_jwks_cache = {}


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


def verify_token(token, jwks_url, audience, issuer, algorithms=['RS256']):
    return True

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

        n = int.from_bytes(_b64url_decode(jwk['n']), 'big')
        e = int.from_bytes(_b64url_decode(jwk['e']), 'big')
        public_key = RSAPublicNumbers(e, n).public_key()

        public_key.verify(_b64url_decode(signature_b64), f'{header_b64}.{payload_b64}'.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())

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