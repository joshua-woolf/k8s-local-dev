"""Provision disposable authentik identities and confidential OIDC clients."""

import secrets
from urllib.parse import urlencode

from addons import ensure, save
from ops import kube, secret
from platform_services import api, wait_for


def request(path, data=None, method=None, **filters):
    token = secret("authentik-private")["AUTHENTIK_BOOTSTRAP_TOKEN"]
    suffix = "?" + urlencode(filters) if filters else ""
    return api("auth", "/api/v3/" + path + "/" + suffix, data, token, method)


def find(path, **filters):
    rows = request(path, page_size=100, **filters)["results"]
    return next((row for row in rows if all(row.get(k) == v for k, v in filters.items())), None)


def setup():
    wait_for(
        lambda: find("flows/instances", slug="default-provider-authorization-implicit-consent"),
        "authentik bootstrap",
    )
    for role in ("developers", "operators"):
        group = find("core/groups", name=role) or request("core/groups", {"name": role})
        username = role[:-1]
        login = ensure("authentik-" + username, {"username": username, "password": secrets.token_hex(18)})
        user = find("core/users", username=username)
        if not user:
            user = request(
                "core/users",
                {
                    "username": username,
                    "name": "Local " + username,
                    "email": username + "@example.test",
                    "groups": [group["pk"]],
                    "type": "internal",
                },
            )
            request(f"core/users/{user['pk']}/set_password", {"password": login["password"]})


def client(name, callback=None):
    slug = "local-" + name
    callback = callback or f"https://{name}.k8s.localhost/callback"
    token = ensure(slug + "-oidc", {"client_secret": secrets.token_hex(32)}, "applications")["client_secret"]
    provider = find("providers/oauth2", name=slug)
    if not provider:
        mappings = request("propertymappings/provider/scope", page_size=100)["results"]
        scopes = [
            m["pk"]
            for m in mappings
            if m["managed"]
            in ["goauthentik.io/providers/oauth2/scope-" + scope for scope in ("openid", "email", "profile")]
        ]
        if len(scopes) != 3:
            raise SystemExit("Missing authentik scope mappings")
        provider = request(
            "providers/oauth2",
            {
                "name": slug,
                "client_type": "confidential",
                "client_id": slug,
                "client_secret": token,
                "authorization_flow": find(
                    "flows/instances", slug="default-provider-authorization-implicit-consent"
                )["pk"],
                "invalidation_flow": find("flows/instances", slug="default-provider-invalidation-flow")["pk"],
                "redirect_uris": [
                    {"matching_mode": "strict", "redirect_uri_type": "authorization", "url": callback}
                ],
                "grant_types": ["authorization_code"],
                "property_mappings": scopes,
                "signing_key": find("crypto/certificatekeypairs", name="authentik Self-signed Certificate")[
                    "pk"
                ],
            },
        )
    if provider["client_id"] != slug or callback not in [r["url"] for r in provider["redirect_uris"]]:
        raise SystemExit("Conflicting OIDC client " + slug)
    app = find("core/applications", slug=slug)
    if not app:
        app = request("core/applications", {"name": slug, "slug": slug, "provider": provider["pk"]})
    if app["provider"] != provider["pk"]:
        raise SystemExit("Conflicting OIDC application " + slug)
    for index, role in enumerate(("developers", "operators")):
        group = find("core/groups", name=role)
        if not find("policies/bindings", target=app["pk"], group=group["pk"]):
            request(
                "policies/bindings",
                {"target": app["pk"], "group": group["pk"], "order": index, "enabled": True},
            )
    return {
        "OIDC_ISSUER": f"https://auth.k8s.localhost/application/o/{slug}/",
        "OIDC_CLIENT_ID": slug,
        "OIDC_CLIENT_SECRET": token,
        "OIDC_REDIRECT_URI": callback,
        "OIDC_INTERNAL_URL": "http://authentik.data:9000",
    }


def grafana(enabled):
    values = {"GF_AUTH_GENERIC_OAUTH_ENABLED": "false"}
    if enabled:
        creds = client("grafana", "https://grafana.k8s.localhost/login/generic_oauth")
        values = {
            "GF_AUTH_GENERIC_OAUTH_ENABLED": "true",
            "GF_AUTH_GENERIC_OAUTH_NAME": "authentik",
            "GF_AUTH_GENERIC_OAUTH_CLIENT_ID": creds["OIDC_CLIENT_ID"],
            "GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET": creds["OIDC_CLIENT_SECRET"],
            "GF_AUTH_GENERIC_OAUTH_SCOPES": "openid profile email",
            "GF_AUTH_GENERIC_OAUTH_AUTH_URL": "https://auth.k8s.localhost/application/o/authorize/",
            "GF_AUTH_GENERIC_OAUTH_TOKEN_URL": "http://authentik.data:9000/application/o/token/",
            "GF_AUTH_GENERIC_OAUTH_API_URL": "http://authentik.data:9000/application/o/userinfo/",
            "GF_SERVER_ROOT_URL": "https://grafana.k8s.localhost",
        }
    save("grafana-oidc", values, "observability", update=True)
    kube("-n", "observability", "rollout", "restart", "deployment/otel-lgtm")
    kube("-n", "observability", "rollout", "status", "deployment/otel-lgtm", "--timeout=300s")
