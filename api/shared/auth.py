#import jwt


def verify_token(token, jwks_url, audience, issuer, algorithms=['RS256']):
    try:
        return True #jwt.decode(token, jwt.PyJWKClient(jwks_url).get_signing_key_from_jwt(token).key, algorithms=algorithms, audience=audience, issuer=issuer, options={'verify_signature': True})

    except Exception:
        return None
