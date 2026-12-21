"""Local OIDC authorization code flow with one-time state and server-side sessions."""

import os
import secrets
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
import requests

env = os.environ
sessions = {}
pending = {}
origin = "https://auth.k8s.localhost"
headers = {"Host": "auth.k8s.localhost", "X-Forwarded-Proto": "https"}


def cookie(req):
    jar = SimpleCookie(req.headers.get("Cookie", ""))
    return jar["__Host-orders"].value if "__Host-orders" in jar else ""


def redirect(req, url, value, age=900):
    req.send_response(302)
    req.send_header("Location", url)
    req.send_header("Cache-Control", "no-store")
    req.send_header(
        "Set-Cookie", f"__Host-orders={value}; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age={age}"
    )
    req.end_headers()


def user(req):
    expires, claims = sessions.get(cookie(req), (0, None))
    return claims if expires > time.time() else None


def handle(req):
    url = urlsplit(req.path)
    if url.path == "/login":
        state = secrets.token_urlsafe()
        nonce = secrets.token_urlsafe()
        now = time.time()
        for cache in (pending, sessions):
            for key, (expiry, _) in list(cache.items()):
                if expiry <= now:
                    cache.pop(key, None)
        pending[state] = (now + 300, nonce)
        params = urlencode(
            {
                "client_id": env["OIDC_CLIENT_ID"],
                "redirect_uri": env["OIDC_REDIRECT_URI"],
                "scope": "openid profile email",
                "state": state,
                "response_type": "code",
                "nonce": nonce,
            }
        )
        redirect(req, origin + "/application/o/authorize/?" + params, state, 300)
    elif url.path == "/callback":
        args = parse_qs(url.query)
        state = args.get("state", [""])[0]
        if not state or state != cookie(req) or "code" not in args:
            return req.reply(403, {"error": "Invalid sign-in"})
        expires, nonce = pending.pop(state, (0, None))
        if expires <= time.time():
            return req.reply(403, {"error": "Expired sign-in"})
        try:
            response = requests.post(
                env["OIDC_INTERNAL_URL"] + "/application/o/token/",
                headers=headers,
                data={
                    "grant_type": "authorization_code",
                    "code": args["code"][0],
                    "redirect_uri": env["OIDC_REDIRECT_URI"],
                    "client_id": env["OIDC_CLIENT_ID"],
                    "client_secret": env["OIDC_CLIENT_SECRET"],
                },
                timeout=10,
            )
            response.raise_for_status()
            token = response.json()["id_token"]
            jwks = requests.get(
                env["OIDC_INTERNAL_URL"] + urlsplit(env["OIDC_ISSUER"]).path + "jwks/",
                headers=headers,
                timeout=10,
            )
            key = jwt.PyJWKSet.from_dict(jwks.json())[jwt.get_unverified_header(token)["kid"]]
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=env["OIDC_ISSUER"],
                audience=env["OIDC_CLIENT_ID"],
                options={"require": ["exp", "sub", "nonce"]},
            )
            if claims["nonce"] != nonce:
                return req.reply(403, {"error": "Invalid nonce"})
        except (jwt.PyJWTError, requests.RequestException, KeyError, ValueError):
            return req.reply(403, {"error": "Invalid identity"})
        session = secrets.token_urlsafe()
        sessions[session] = (min(time.time() + 900, claims["exp"]), claims)
        redirect(req, "/me", session)
    elif url.path == "/me":
        claims = user(req)
        if not claims:
            return req.reply(401, {"login": "/login"})
        req.reply(200, {"user": claims.get("preferred_username"), "groups": claims.get("groups", [])})
    elif url.path == "/logout":
        sessions.pop(cookie(req), None)
        redirect(req, origin + "/application/o/" + env["OIDC_CLIENT_ID"] + "/end-session/", "", 0)
    else:
        return req.reply(404, {})
