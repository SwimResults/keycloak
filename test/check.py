#!/usr/bin/env python3
"""Checks that an update of Keycloak keeps logins, tokens, groups and the login page.

  check.py prepare <url>   on the old version: creates the test realm, logs everybody in, writes state.json
  check.py verify  <url>   on the new version, same database: everything has to work as before

Standard library only. All accounts are made up (realm.json).
"""
import base64, hashlib, html, http.cookiejar, json, os, re, secrets, sys, time
import urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get("STATE", os.path.join(HERE, "state.json"))
BASE = sys.argv[2].rstrip("/")
OIDC = f"{BASE}/realms/swimresults/protocol/openid-connect"
ADMIN = f"{BASE}/admin/realms"
PASSWORD = "test-Password1"
USERS = ["manager", "administrator", "noname", "nomail", "ab"]
CLIENTS = {"swimresults-pkce-client": "http://localhost:4200/auth",
           "ios-pkce-client": "swimresults://oauth2redirect/keycloak-provider"}
# claims the services and apps read
CLAIMS = ["iss", "sub", "azp", "events", "realm_access", "name", "given_name", "family_name", "preferred_username", "email", "scope"]
problems = []
passed = 0


def check(ok, text):
    global passed
    if ok:
        passed += 1
    else:
        print("PROBLEM " + text)
        problems.append(text)


class KeepRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def browser():
    policy = http.cookiejar.DefaultCookiePolicy(secure_protocols=("http", "https", "ws", "wss"))
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar(policy)), KeepRedirect)


def call(method, url, data=None, token=None, opener=None, form=False):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        data = (urllib.parse.urlencode(data) if form else json.dumps(data)).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        answer = (opener or browser()).open(request, timeout=60)
    except urllib.error.HTTPError as error:
        answer = error
    return answer.status, answer.headers, answer.read().decode("utf-8", "replace")


def token(**fields):
    status, _, body = call("POST", OIDC + "/token", fields, form=True)
    return status, json.loads(body)


def claims(jwt):
    part = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def login_page(opener, client, verifier, scope="openid profile offline_access"):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urllib.parse.urlencode({
        "client_id": client, "redirect_uri": CLIENTS[client], "response_type": "code", "scope": scope, "state": "s",
        "nonce": "n", "code_challenge": challenge, "code_challenge_method": "S256"})
    return call("GET", f"{OIDC}/auth?{query}", opener=opener)


def login(user, client):
    """The way of the apps: login page, password, code, token. Returns the tokens or a text what went wrong."""
    opener, verifier = browser(), secrets.token_urlsafe(48)
    status, _, page = login_page(opener, client, verifier)
    action = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page)
    if status != 200 or not action:
        return f"no login page ({status})"
    status, headers, page = call("POST", html.unescape(action[1]), {"username": user, "password": PASSWORD}, opener=opener, form=True)
    target = headers.get("Location") or ""
    if not target.startswith(CLIENTS[client]):
        return f"stopped after the password: {status} {target[:120]}"
    code = urllib.parse.parse_qs(urllib.parse.urlparse(target).query)["code"][0]
    status, answer = token(grant_type="authorization_code", client_id=client, code=code,
                           redirect_uri=CLIENTS[client], code_verifier=verifier)
    return answer if status == 200 else f"no token: {answer}"


def seen(jwt):
    result = {k: v for k, v in claims(jwt).items() if k in CLAIMS}
    if "scope" in result:
        result["scope"] = sorted(result["scope"].split())
    if "realm_access" in result:
        result["realm_access"] = sorted(result["realm_access"]["roles"])
    if "events" in result:
        result["events"] = sorted(result["events"])
    return result


def admin_token():
    status, _, body = call("POST", f"{BASE}/realms/master/protocol/openid-connect/token",
                           {"grant_type": "password", "client_id": "admin-cli", "username": "admin", "password": "admin"}, form=True)
    assert status == 200, body
    return json.loads(body)["access_token"]


def service_token():
    status, answer = token(grant_type="client_credentials", client_id="meeting-service", client_secret="test-secret")
    assert status == 200, answer
    return answer["access_token"]


def create_group(name, user_id):
    """What meeting-service does for a new meeting."""
    service = service_token()
    status, _, body = call("GET", f"{ADMIN}/swimresults/group-by-path/manager/events", token=service)
    assert status == 200, (status, body)
    status, headers, body = call("POST", f"{ADMIN}/swimresults/groups/{json.loads(body)['id']}/children",
                                 {"name": name, "attributes": {"meeting": [name]}}, service)
    assert status == 201, (status, body)
    group = (json.loads(body)["id"] if body.strip() else headers["Location"].rsplit("/", 1)[1])
    status, _, body = call("PUT", f"{ADMIN}/swimresults/users/{user_id}/groups/{group}", token=service)
    assert status == 204, (status, body)
    status, _, body = call("GET", f"{ADMIN}/swimresults/group-by-path/manager/events/{name}", token=service)
    assert status == 200 and json.loads(body)["attributes"]["meeting"] == [name], (status, body)
    return group, service


def allow_admin_api():
    """Since 26.8.2 the admin API only takes tokens with the scope kc-admin-api. The update doesn't give it to our client."""
    admin = admin_token()
    scopes = {s["name"]: s["id"] for s in json.loads(call("GET", f"{ADMIN}/swimresults/client-scopes", token=admin)[2])}
    if "kc-admin-api" in scopes:
        client = json.loads(call("GET", f"{ADMIN}/swimresults/clients?clientId=meeting-service", token=admin)[2])[0]["id"]
        status = call("PUT", f"{ADMIN}/swimresults/clients/{client}/default-client-scopes/{scopes['kc-admin-api']}", token=admin)[0]
        check(status == 204, "scope kc-admin-api for meeting-service")


def links(page):
    return sorted(set(re.findall(r"/broker/(\w+)/login", page)))


def prepare():
    realm = json.load(open(os.path.join(HERE, "realm.json")))
    own_scopes = realm.pop("clientScopes")  # in the same request they would replace the built-in ones
    status, _, body = call("POST", ADMIN, realm, admin_token())
    assert status == 201, (status, body)
    admin = admin_token()
    for scope in own_scopes:
        status, _, body = call("POST", f"{ADMIN}/swimresults/client-scopes", scope, admin)
        assert status == 201, (status, body)
    for client in CLIENTS:  # default scopes of the realm stay, "events" is added
        client_id = json.loads(call("GET", f"{ADMIN}/swimresults/clients?clientId={client}", token=admin)[2])[0]["id"]
        for scope in json.loads(call("GET", f"{ADMIN}/swimresults/client-scopes", token=admin)[2]):
            if scope["name"] in ("events", "root"):
                call("PUT", f"{ADMIN}/swimresults/clients/{client_id}/default-client-scopes/{scope['id']}", token=admin)
    state = {"logins": {}}
    for user in USERS:
        for client in CLIENTS:
            tokens = login(user, client)
            assert isinstance(tokens, dict), (user, client, tokens)
            state["logins"][f"{user} {client}"] = {
                "refresh": tokens["refresh_token"], "access": seen(tokens["access_token"]), "id": seen(tokens["id_token"])}
    user_id = state["logins"]["manager ios-pkce-client"]["access"]["sub"]
    create_group("OLD27", user_id)
    page = login_page(browser(), "ios-pkce-client", "x" * 50)[2]
    state["providers"] = links(page)
    state["keys"] = json.loads(call("GET", f"{BASE}/realms/swimresults/protocol/openid-connect/certs")[2])["keys"]
    json.dump(state, open(STATE, "w"), indent=1)
    print("prepared:", len(state["logins"]), "logins, providers", state["providers"])


def verify():
    state = json.load(open(STATE))
    print("version", json.loads(call("GET", f"{BASE}/admin/serverinfo", token=admin_token())[2])["systemInfo"]["version"])
    keys = json.loads(call("GET", f"{BASE}/realms/swimresults/protocol/openid-connect/certs")[2])["keys"]
    check({k["kid"]: k["n"] for k in keys} == {k["kid"]: k["n"] for k in state["keys"]}, "same signing keys (SR_JWT_PUBLIC_KEY stays valid)")

    for name, old in state["logins"].items():
        user, client = name.split()
        want = dict(old["access"])
        if user == "manager":
            want["events"] = ["OLD27", "TEST25"]
        status, answer = token(grant_type="refresh_token", client_id=client, refresh_token=old["refresh"])
        check(status == 200, f"{name}: still logged in {'' if status == 200 else answer}")
        if status == 200:
            got = seen(answer["access_token"])
            check(got == want, f"{name}: same token {'' if got == want else {k: (want.get(k), got.get(k)) for k in CLAIMS if want.get(k) != got.get(k)}}")
        tokens = login(user, client)
        check(isinstance(tokens, dict), f"{name}: new login {'' if isinstance(tokens, dict) else tokens}")
        if isinstance(tokens, dict):
            got = seen(tokens["access_token"])
            check(got == want, f"{name}: same token after new login {'' if got == want else {k: (want.get(k), got.get(k)) for k in CLAIMS if want.get(k) != got.get(k)}}")
            check(seen(tokens["id_token"]).get("name") == old["id"].get("name"), f"{name}: same name in the ID token")
            status, _, body = call("POST", OIDC + "/logout", {"client_id": client, "refresh_token": tokens["refresh_token"]}, form=True)
            check(status == 204, f"{name}: logout")

    user_id = state["logins"]["manager ios-pkce-client"]["access"]["sub"]
    allow_admin_api()
    group, service = create_group("NEW27", user_id)
    tokens = login("manager", "ios-pkce-client")
    check(isinstance(tokens, dict) and "NEW27" in claims(tokens["access_token"])["events"], "new meeting: group created, manager gets it")
    check(call("DELETE", f"{ADMIN}/swimresults/users/{user_id}/groups/{group}", token=service)[0] == 204, "manager removed from group")
    check(call("DELETE", f"{ADMIN}/swimresults/groups/{group}", token=service)[0] == 204, "group deleted")

    opener = browser()
    page = login_page(opener, "ios-pkce-client", "x" * 50)[2]
    check(links(page) == state["providers"], f"login page offers {links(page)}")
    check("/login/swimresults" in page, "login page uses our theme")
    files = sorted(set(re.findall(r'(?:href|src)="(/resources/[^"]+)"', page)) | set(re.findall(r'"(/resources/[^"]+\.js)"', page)))
    for file in files:
        check(call("GET", BASE + file)[0] == 200, "file of the login page " + re.sub(r"/resources/\w+/", "", file))
    for alias, host in (("google", "accounts.google.com"), ("github", "github.com"), ("apple", "appleid.apple.com")):
        opener = browser()
        page = login_page(opener, "ios-pkce-client", "x" * 50)[2]
        link = re.search(rf'href="([^"]*/broker/{alias}/login[^"]*)"', page)
        location = call("GET", urllib.parse.urljoin(BASE, html.unescape(link[1])), opener=opener)[1].get("Location", "") if link else ""
        check(urllib.parse.urlparse(location).hostname == host, f"{alias} leads to {host} {location[:60]}")
    register = re.search(r'href="([^"]*/login-actions/registration[^"]*)"', page)
    page = call("GET", urllib.parse.urljoin(BASE, html.unescape(register[1])), opener=opener)[2] if register else ""
    fields = re.findall(r'<input[^>]* name="([^"]+)"', page)
    check({"username", "password", "email"} <= set(fields), f"registration asks for {fields}")
    check(call("GET", f"{BASE}/realms/swimresults/account/")[0] in (200, 302), "account page")
    print("\n" + ("%d problems" % len(problems) if problems else f"everything as before ({passed} checks)"))
    sys.exit(1 if problems else 0)


for _ in range(90):
    try:
        if call("GET", f"{BASE}/realms/master")[0] == 200:
            break
    except OSError:
        pass
    time.sleep(2)
{"prepare": prepare, "verify": verify}[sys.argv[1]]()
