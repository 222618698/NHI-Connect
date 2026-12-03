"""
NHI-Connect API integration tests (test level: Integration).

Runs against a live backend seeded with the demo dataset (Flyway V1-V6 + demo accounts) and checks every
public endpoint, role rule and audit side effect. Each test case is traced to a requirement ID from the
Design Phase traceability matrix.

Usage:  python tests/api_integration_test.py [base_url] [results.json]
        (default base_url http://localhost:8080). Use a fresh/test database: the tests create data.
        The demo-account passwords are read from the same environment variables the backend uses to create them:
        NHI_DEMO_ADMIN_PASSWORD, NHI_DEMO_CLINIC_PASSWORD, NHI_DEMO_CLINICIAN_PASSWORD.
Only the Python standard library is used.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080"
OUT = sys.argv[2] if len(sys.argv) > 2 else "api-test-results.json"


def env_password(name):
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"Set the environment variable {name} to the demo password the backend was started with.")
    return value


ADMIN_PW = env_password("NHI_DEMO_ADMIN_PASSWORD")
CLINIC_PW = env_password("NHI_DEMO_CLINIC_PASSWORD")
CLINICIAN_PW = env_password("NHI_DEMO_CLINICIAN_PASSWORD")

DEMO = {  # name, ID number, expected timeline entries (from the Demo Patient Dataset)
    "Bongani Mahlangu": ("8801015800083", 9),
    "Naledi Mokoena": ("9509185412089", 1),
    "Thandeka Zulu": ("7203150460080", 7),
    "Pieter van der Berg": ("5811305129087", 6),
    "Lerato Molefe": ("0106220785088", 6),
    "Sipho Ndlovu": ("1509055401086", 5),
}

results = []


def call(method, path, token=None, body=None, raw=None, content_type=None):
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if raw is not None:
        data, headers["Content-Type"] = raw, content_type
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            payload = r.read()
            return r.status, payload, dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def js(payload):
    try:
        return json.loads(payload) if payload else None
    except ValueError:
        return None


def multipart(field_file, filename, content, ctype, description=None):
    boundary = "----nhi" + uuid.uuid4().hex
    parts = []
    if description is not None:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="description"\r\n\r\n{description}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field_file}"; filename="{filename}"\r\n'
                 f'Content-Type: {ctype}\r\n\r\n'.encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def login(username, password, role):
    status, payload, _ = call("POST", "/security/api/v1/auth/login", body={"username": username, "password": password, "role": role})
    return status, js(payload)


def tc(tc_id, req, description, expected):
    """Decorator: runs the test immediately and records the outcome."""
    def wrap(fn):
        started = time.perf_counter()
        try:
            actual = fn()
            passed, note = True, actual
        except AssertionError as e:
            passed, note = False, f"ASSERTION FAILED: {e}"
        except Exception as e:  # noqa: BLE001 - record unexpected errors as failures
            passed, note = False, f"ERROR: {type(e).__name__}: {e}"
        results.append({"id": tc_id, "req": req, "description": description, "expected": expected,
                        "actual": note, "result": "Pass" if passed else "Fail",
                        "ms": round((time.perf_counter() - started) * 1000)})
        print(f"[{'PASS' if passed else 'FAIL'}] {tc_id} ({req}) {description} -> {note}")
        return fn
    return wrap


S = {}  # shared state between test cases

# ---------------------------------------------------------------- Security layer: authentication


@tc("IT-01", "REQ-012 / Security", "Request without a token is rejected", "401 Unauthorized")
def _():
    s, _, _ = call("GET", "/engine/api/v1/patients/search?idNumber=8801015800083")
    assert s == 401, s
    return f"HTTP {s}"


@tc("IT-02", "REQ-012 / Security", "Sign-in with a wrong password is rejected", "401, generic error message")
def _():
    s, body = login("admin", "wrong-password", "ADMIN")
    assert s == 401, s
    assert "Incorrect username or password" in body["message"], body
    return f"HTTP {s}: {body['message']}"


@tc("IT-03", "REQ-012 / Security", "Each demo account signs in and receives its role", "200 + token; roles ADMIN, CLINIC, CLINICIAN")
def _():
    out = []
    for key, (u, p, choice, role) in {"admin": ("admin", ADMIN_PW, "ADMIN", "ADMIN"),
                                       "clinic": ("braamfontein.clinic", CLINIC_PW, "CLINICIAN", "CLINIC"),
                                       "clin": ("t.moloi", CLINICIAN_PW, "CLINICIAN", "CLINICIAN"),
                                       "clin2": ("a.khumalo", CLINICIAN_PW, "CLINICIAN", "CLINICIAN")}.items():
        s, body = login(u, p, choice)
        assert s == 200 and body["user"]["role"] == role, (u, s, body)
        S[key] = body["token"]
        S[key + "_user"] = body["user"]
        out.append(f"{u}={role}")
    assert len(S["admin"]) == 64, "token should be 256-bit hex"
    return "; ".join(out)


@tc("IT-04", "REQ-012 / Security", "Correct password but wrong 'Sign in as' option is refused", "401 with guidance; no session")
def _():
    s, body = login("t.moloi", CLINICIAN_PW, "ADMIN")
    assert s == 401 and "can't sign in as Administrator" in body["message"], (s, body)
    s2, _ = login("admin", ADMIN_PW, "CLINICIAN")
    assert s2 == 401, s2
    return f"HTTP {s} / {s2}: {body['message']}"


@tc("IT-05", "Security", "A forged token is rejected", "401")
def _():
    s, _, _ = call("GET", "/security/api/v1/auth/me", token="0" * 64)
    assert s == 401, s
    return f"HTTP {s}"

# ---------------------------------------------------------------- REQ-003 / REQ-007: unified record


@tc("IT-06", "REQ-003", "Search by ID resolves all six demo patients", "200 with the correct name for each ID")
def _():
    S["pid"] = {}
    for name, (idn, _) in DEMO.items():
        s, p, _ = call("GET", f"/engine/api/v1/patients/search?idNumber={idn}", S["clin"])
        body = js(p)
        assert s == 200 and body["fullName"] == name, (idn, s, body)
        S["pid"][name] = body["patientId"]
    return "6/6 resolved"


@tc("IT-07", "REQ-003", "Unified record returns every entry in the dataset", "Entry counts 9/1/7/6/6/5 (34 total)")
def _():
    counts = {}
    for name, (_, expected) in DEMO.items():
        s, p, _ = call("GET", f"/engine/api/v1/patients/{S['pid'][name]}/record", S["clin"])
        rec = js(p)
        assert s == 200, s
        counts[name] = len(rec["timeline"])
        assert counts[name] == expected, (name, counts[name], expected)
    return f"{sum(counts.values())}/34 entries: " + ", ".join(f"{k.split()[0]} {v}" for k, v in counts.items())


@tc("IT-08", "REQ-003", "Cross-facility record spans hospitals and provinces", "Bongani: 3 facilities, 3 provinces")
def _():
    s, p, _ = call("GET", f"/engine/api/v1/patients/{S['pid']['Bongani Mahlangu']}/record", S["clin"])
    rec = js(p)
    assert rec["facilityCount"] == 3 and sorted(rec["provinces"]) == ["Gauteng", "KwaZulu-Natal", "Western Cape"], rec
    return f"{rec['facilityCount']} facilities; {', '.join(rec['provinces'])}"


@tc("IT-09", "REQ-003", "Timeline is in chronological order", "Each entry date >= previous")
def _():
    checked = 0
    for name in DEMO:
        rec = js(call("GET", f"/engine/api/v1/patients/{S['pid'][name]}/record", S["clin"])[1])
        dates = [t["date"] for t in rec["timeline"]]
        from datetime import datetime
        parsed = [datetime.fromisoformat(d.replace("Z", "+00:00")) for d in dates]
        assert parsed == sorted(parsed), (name, dates)
        checked += len(parsed)
    return f"{checked} entries in order"


@tc("IT-10", "REQ-007", "Completeness notice and per-facility sync time are returned", "Notice present; lastSyncedAt on every entry")
def _():
    rec = js(call("GET", f"/engine/api/v1/patients/{S['pid']['Bongani Mahlangu']}/record", S["clin"])[1])
    assert "Not all facilities" in rec["completenessNotice"]
    assert all(t["facilityLastSyncedAt"] for t in rec["timeline"])
    return "notice present; 9/9 entries carry facilityLastSyncedAt"


@tc("IT-11", "REQ-003", "Unknown ID number returns not-found", "404 + audit event FLAGGED")
def _():
    s, p, _ = call("GET", "/engine/api/v1/patients/search?idNumber=0000000000000", S["clin"])
    assert s == 404, s
    return f"HTTP {s}: {js(p)['message']}"


@tc("IT-12", "REQ-003 / Security", "Malformed and injection-style ID numbers are rejected", "400, never 500")
def _():
    out = []
    for bad in ["12345", "88010158000A3", "%27%20OR%201%3D1--"]:
        s, _, _ = call("GET", f"/engine/api/v1/patients/search?idNumber={bad}", S["clin"])
        assert s == 400, (bad, s)
        out.append(str(s))
    s, body = login("admin' OR '1'='1", "x' OR '1'='1", "ADMIN")
    assert s == 401, s
    return f"search: {'/'.join(out)}; SQL-injection login: HTTP {s}"

# ---------------------------------------------------------------- RBAC


@tc("IT-13", "REQ-012 / Security", "Role-based access control on every portal API", "403 for every cross-role call")
def _():
    pid = S["pid"]["Naledi Mokoena"]
    checks = [("CLINICIAN->admin", "GET", "/engine/api/v1/admin/overview", S["clin"]),
              ("CLINICIAN->clinic", "GET", "/engine/api/v1/clinic/overview", S["clin"]),
              ("CLINIC->admin", "GET", "/engine/api/v1/admin/users", S["clinic"]),
              ("ADMIN->record", "GET", f"/engine/api/v1/patients/{pid}/record", S["admin"]),
              ("ADMIN->search", "GET", "/engine/api/v1/patients/search?idNumber=8801015800083", S["admin"]),
              ("ADMIN->add entry", "POST", f"/engine/api/v1/patients/{pid}/entries", S["admin"])]
    for label, m, path, tok in checks:
        s, _, _ = call(m, path, tok, body={"type": "LAB", "date": "2026-01-01", "title": "x"} if m == "POST" else None)
        assert s == 403, (label, s)
    return f"{len(checks)}/{len(checks)} cross-role calls returned 403"

# ---------------------------------------------------------------- REQ-002: manual intake (clinic portal)


@tc("IT-14", "REQ-002", "Clinic adds a patient who is not on the national record", "Created and linked to the clinic")
def _():
    s, p, _ = call("POST", "/engine/api/v1/clinic/patients", S["clinic"], body={
        "nationalId": "9001015009087", "firstName": "Thabo", "surname": "Test-Nkosi",
        "dateOfBirth": "1990-01-01", "sex": "Male", "localPatientId": "BGH-TEST-001"})
    body = js(p)
    assert s == 200 and body["alreadyOnNationalRecord"] is False, (s, body)
    S["new_pid"] = body["patient"]["patientId"]
    listed = js(call("GET", "/engine/api/v1/clinic/patients", S["clinic"])[1])
    assert any(x["patientId"] == S["new_pid"] for x in listed)
    return f"created {body['patient']['fullName']}, file no. {body['patient']['localPatientId']}"


@tc("IT-15", "REQ-002", "Date of birth that contradicts the ID number is rejected", "400 with explanation")
def _():
    s, p, _ = call("POST", "/engine/api/v1/clinic/patients", S["clinic"], body={
        "nationalId": "9202025009081", "firstName": "A", "surname": "B", "dateOfBirth": "1993-02-02", "sex": "Male"})
    assert s == 400 and "doesn't match the ID number" in js(p)["message"], (s, p)
    return f"HTTP {s}"


@tc("IT-16", "REQ-002 / REQ-003", "Adding an existing ID number links instead of duplicating", "alreadyOnNationalRecord = true; no new patient")
def _():
    before = js(call("GET", "/engine/api/v1/admin/overview", S["admin"])[1])["stats"]["patients"]
    s, p, _ = call("POST", "/engine/api/v1/clinic/patients", S["clinic"], body={
        "nationalId": "7203150460080", "firstName": "Thandeka", "surname": "Zulu", "dateOfBirth": "1972-03-15", "sex": "Female"})
    after = js(call("GET", "/engine/api/v1/admin/overview", S["admin"])[1])["stats"]["patients"]
    assert s == 200 and js(p)["alreadyOnNationalRecord"] is True and before == after, (s, before, after)
    return f"linked; patient count unchanged ({before})"


@tc("IT-17", "REQ-002 / REQ-003", "Clinic-entered visit, lab and medication appear to a clinician at another hospital", "3 new entries visible to Umhlanga clinician")
def _():
    for e in [{"type": "ENCOUNTER", "date": "2026-11-02", "encounterType": "OUTPATIENT", "title": "Manual intake visit", "detail": "Paper record captured"},
              {"type": "LAB", "date": "2026-11-02", "title": "Random glucose", "detail": "5.4 mmol/L"},
              {"type": "MEDICATION", "date": "2026-11-02", "title": "Metformin 500mg", "detail": "Twice daily"}]:
        s, p, _ = call("POST", f"/engine/api/v1/patients/{S['new_pid']}/entries", S["clinic"], body=e)
        assert s == 200 and js(p)["sentForReview"] is False, (s, p)
    rec = js(call("GET", f"/engine/api/v1/patients/{S['new_pid']}/record", S["clin2"])[1])
    titles = [t["title"] for t in rec["timeline"]]
    assert titles == ["Manual intake visit", "Random glucose", "Metformin 500mg"], titles
    return f"Umhlanga clinician sees {len(titles)} entries in order: {titles}"


@tc("IT-30", "REQ-007", "A manual entry refreshes its facility's last-synced time", "lastSyncedAt on the new entries is within the last 5 minutes")
def _():
    from datetime import datetime, timezone
    rec = js(call("GET", f"/engine/api/v1/patients/{S['new_pid']}/record", S["clin"])[1])
    synced = datetime.fromisoformat(rec["timeline"][-1]["facilityLastSyncedAt"].replace("Z", "+00:00"))
    age = (datetime.now(timezone.utc) - synced).total_seconds()
    assert age < 300, f"last synced {synced.isoformat()} ({age:.0f}s ago)"
    return f"facility last synced {age:.0f}s before the check"


@tc("IT-18", "REQ-002", "Future-dated and untitled entries are rejected", "400")
def _():
    s1, _, _ = call("POST", f"/engine/api/v1/patients/{S['new_pid']}/entries", S["clinic"], body={"type": "LAB", "date": "2099-01-01", "title": "x"})
    s2, _, _ = call("POST", f"/engine/api/v1/patients/{S['new_pid']}/entries", S["clinic"], body={"type": "LAB", "date": "2026-01-01", "title": ""})
    s3, _, _ = call("POST", f"/engine/api/v1/patients/{S['new_pid']}/entries", S["clinic"], body={"type": "XRAY", "date": "2026-01-01", "title": "x"})
    assert (s1, s2, s3) == (400, 400, 400), (s1, s2, s3)
    return "future date 400; blank title 400; unknown type 400"


@tc("IT-19", "REQ-002", "PDF upload is stored and returned byte-for-byte", "201; download identical; DOCUMENT_VIEW audited")
def _():
    pdf = b"%PDF-1.4\n% NHI-Connect test lab report\n" + bytes(range(256)) * 40 + b"\n%%EOF\n"
    body, ct = multipart("file", "NHLS report.pdf", pdf, "application/pdf", "Lab report")
    s, p, _ = call("POST", f"/engine/api/v1/patients/{S['new_pid']}/documents", S["clinic"], raw=body, content_type=ct)
    assert s == 201, (s, p)
    doc = js(p)
    s2, data, headers = call("GET", f"/engine/api/v1/documents/{doc['id']}", S["clin2"])
    assert s2 == 200 and data == pdf, (s2, len(data), len(pdf))
    assert headers.get("X-Content-Type-Options") == "nosniff"
    return f"{len(pdf)} bytes stored and downloaded identically; nosniff header set"


@tc("IT-20", "REQ-002 / Security", "Disallowed and oversized uploads are rejected", "400 for .exe; 413 for >10 MB")
def _():
    body, ct = multipart("file", "virus.exe", b"MZ\x90\x00", "application/x-msdownload")
    s1, _, _ = call("POST", f"/engine/api/v1/patients/{S['new_pid']}/documents", S["clinic"], raw=body, content_type=ct)
    body, ct = multipart("file", "big.pdf", b"0" * (11 * 1024 * 1024), "application/pdf")
    s2, _, _ = call("POST", f"/engine/api/v1/patients/{S['new_pid']}/documents", S["clinic"], raw=body, content_type=ct)
    assert s1 == 400 and s2 == 413, (s1, s2)
    return f".exe HTTP {s1}; 11 MB HTTP {s2}"

# ---------------------------------------------------------------- clinician updates sent for review


@tc("IT-21", "REQ-002 (scope extension)", "Clinician's blood result is saved and sent to their clinic and the admin", "sentForReview; clinic inbox pending; admin sees it")
def _():
    pid = S["pid"]["Naledi Mokoena"]
    s, p, _ = call("POST", f"/engine/api/v1/patients/{pid}/entries", S["clin"], body={
        "type": "LAB", "date": "2026-11-05", "title": "Full Blood Count", "detail": "Hb 13.2 g/dL - normal"})
    assert s == 200 and js(p)["sentForReview"] is True, (s, p)
    inbox = js(call("GET", "/engine/api/v1/clinic/updates", S["clinic"])[1])
    mine = [u for u in inbox if u["summary"].endswith("Full Blood Count") and u["reviewedAt"] is None]
    assert mine, inbox
    S["update_id"] = mine[0]["id"]
    admin = js(call("GET", "/engine/api/v1/admin/updates", S["admin"])[1])
    assert any(u["id"] == S["update_id"] for u in admin)
    return f"pending in Braamfontein inbox (sent by {mine[0]['submittedBy']}); visible to admin"


@tc("IT-22", "Security", "A clinic cannot review another clinic's update", "404 for foreign update; own update 204")
def _():
    pid = S["pid"]["Thandeka Zulu"]
    call("POST", f"/engine/api/v1/patients/{pid}/entries", S["clin2"], body={"type": "LAB", "date": "2026-11-05", "title": "Viral load", "detail": "<50 copies/mL"})
    foreign = [u for u in js(call("GET", "/engine/api/v1/admin/updates", S["admin"])[1]) if u["facilityName"].startswith("Umhlanga")][0]
    s1, _, _ = call("POST", f"/engine/api/v1/clinic/updates/{foreign['id']}/review", S["clinic"])
    s2, _, _ = call("POST", f"/engine/api/v1/clinic/updates/{S['update_id']}/review", S["clinic"])
    reviewed = [u for u in js(call("GET", "/engine/api/v1/clinic/updates", S["clinic"])[1]) if u["id"] == S["update_id"]][0]
    assert (s1, s2) == (404, 204) and reviewed["reviewedBy"], (s1, s2, reviewed)
    return f"foreign HTTP {s1}; own HTTP {s2}; reviewed by {reviewed['reviewedBy']}"

# ---------------------------------------------------------------- REQ-012: account management


@tc("IT-23", "REQ-012", "Admin onboards a clinic and creates its staff sign-in", "Clinic + account created; new user signs in to an empty clinic")
def _():
    s, p, _ = call("POST", "/engine/api/v1/admin/facilities", S["admin"], body={"name": "Khayelitsha Test Clinic", "province": "Western Cape"})
    assert s == 201, (s, p)
    S["fac"] = js(p)["id"]
    s, p, _ = call("POST", "/engine/api/v1/admin/users", S["admin"], body={
        "username": "kh.clinic", "fullName": "Khayelitsha Records", "password": "StartPass2026", "role": "CLINIC", "facilityId": S["fac"]})
    assert s == 201, (s, p)
    S["new_user"] = js(p)["id"]
    s, body = login("kh.clinic", "StartPass2026", "CLINICIAN")
    assert s == 200 and body["user"]["facilityName"] == "Khayelitsha Test Clinic", (s, body)
    S["kh"] = body["token"]
    pts = js(call("GET", "/engine/api/v1/clinic/patients", S["kh"])[1])
    assert pts == [], pts
    return "clinic created; kh.clinic signs in; sees 0 patients (no other clinic's data)"


@tc("IT-24", "REQ-012", "Account-creation input validation", "409 duplicate username/clinic; 400 short password; 400 missing clinic")
def _():
    s1, _, _ = call("POST", "/engine/api/v1/admin/users", S["admin"], body={"username": "KH.Clinic", "fullName": "Dup", "password": "LongEnough1", "role": "CLINIC", "facilityId": S["fac"]})
    s2, _, _ = call("POST", "/engine/api/v1/admin/users", S["admin"], body={"username": "short.pw", "fullName": "X", "password": "abc", "role": "CLINICIAN", "facilityId": S["fac"]})
    s3, _, _ = call("POST", "/engine/api/v1/admin/users", S["admin"], body={"username": "no.fac", "fullName": "X", "password": "LongEnough1", "role": "CLINICIAN"})
    s4, _, _ = call("POST", "/engine/api/v1/admin/facilities", S["admin"], body={"name": "khayelitsha test clinic", "province": "Western Cape"})
    assert (s1, s2, s3, s4) == (409, 400, 400, 409), (s1, s2, s3, s4)
    return f"{s1}/{s2}/{s3}/{s4}"


@tc("IT-25", "REQ-012 / Security", "Disabling an account ends its sessions immediately", "Live token 401; sign-in refused")
def _():
    s, _, _ = call("PATCH", f"/engine/api/v1/admin/users/{S['new_user']}", S["admin"], body={"active": False})
    s2, _, _ = call("GET", "/engine/api/v1/clinic/overview", S["kh"])
    s3, _ = login("kh.clinic", "StartPass2026", "CLINICIAN")
    s4, _, _ = call("PATCH", f"/engine/api/v1/admin/users/{S['admin_user']['id']}", S["admin"], body={"active": False})
    assert (s, s2, s3, s4) == (200, 401, 401, 400), (s, s2, s3, s4)
    return f"disable {s}; old token {s2}; re-login {s3}; admin self-disable blocked {s4}"


@tc("IT-26", "REQ-012", "Password reset replaces the password and signs the user out", "Old password 401, new password 200")
def _():
    call("PATCH", f"/engine/api/v1/admin/users/{S['new_user']}", S["admin"], body={"active": True})
    s, _, _ = call("POST", f"/engine/api/v1/admin/users/{S['new_user']}/password", S["admin"], body={"password": "NewPass2026!"})
    s1, _ = login("kh.clinic", "StartPass2026", "CLINICIAN")
    s2, _ = login("kh.clinic", "NewPass2026!", "CLINICIAN")
    assert (s, s1, s2) == (204, 401, 200), (s, s1, s2)
    return f"reset {s}; old {s1}; new {s2}"


# ---------------------------------------------------------------- REQ-004: duplicate-test check (Clinical Decision Support)


def dup(token, pid, test, date="2026-11-07"):
    s, p, _ = call("POST", "/engine/api/v1/decision-support/check-duplicate", token, body={"patientId": pid, "testName": test, "orderDate": date})
    return s, js(p)


@tc("IT-31", "REQ-004", "Duplicate-test warning for an equivalent recent result, across naming and facilities", "warning naming prior test, date and facility")
def _():
    s, d = dup(S["clin"], S["pid"]["Naledi Mokoena"], "FBC")
    assert s == 200 and d["warning"] and d["priorResult"]["facilityName"] == "Braamfontein General Hospital" and d["priorResult"]["daysAgo"] == 2, (s, d)
    s2, d2 = dup(S["clin2"], S["pid"]["Pieter van der Berg"], "Lipid Panel")
    assert d2["warning"] and d2["windowDays"] == 180 and d2["priorResult"]["facilityName"] == "Table Bay Provincial Hospital", d2
    return (f"FBC: '{d['priorResult']['testName']}' {d['priorResult']['daysAgo']} days ago at {d['priorResult']['facilityName']}; "
            f"Lipid Panel (Umhlanga clinician): {d2['priorResult']['daysAgo']} days ago at {d2['priorResult']['facilityName']} (window {d2['windowDays']} d)")


@tc("IT-32", "REQ-004", "No warning when the test was never done or is outside its window", "warning = false")
def _():
    _, a = dup(S["clin"], S["pid"]["Naledi Mokoena"], "Lipid Panel")
    _, b = dup(S["clin"], S["pid"]["Pieter van der Berg"], "Troponin T")
    _, c = dup(S["clin"], S["pid"]["Bongani Mahlangu"], "Full Blood Count")
    assert not a["warning"] and not b["warning"] and not c["warning"], (a, b, c)
    return "never done: no warning; Troponin from 2023 (1-day window): no warning; FBC from Apr 2026 (30-day window): no warning"

# ---------------------------------------------------------------- REQ-009: referral summary


@tc("IT-33", "REQ-009", "One-click referral summary is a valid PDF", "200, application/pdf, %PDF signature")
def _():
    s, data, h = call("GET", f"/engine/api/v1/patients/{S['pid']['Bongani Mahlangu']}/referral-summary", S["clin"])
    assert s == 200 and h.get("Content-Type", "").startswith("application/pdf") and data[:5] == b"%PDF-" and len(data) > 1500, (s, h, data[:20])
    assert b"%%EOF" in data[-1024:]
    return f"{len(data)} byte PDF; Content-Disposition: {h.get('Content-Disposition')}"

# ---------------------------------------------------------------- REQ-005 / REQ-008: FHIR R4 export


def bundle(pid, profile):
    s, data, h = call("GET", f"/engine/api/v1/fhir/Patient/{pid}/$everything?profile={profile}", S["clin"])
    assert s == 200 and h.get("Content-Type", "").startswith("application/fhir+json"), (s, h)
    return data, json.loads(data)


def kinds(b):
    from collections import Counter
    return Counter(e["resource"]["resourceType"] for e in b["entry"])


@tc("IT-34", "REQ-005", "Full FHIR R4 Bundle: correct resources, SA ID identifier, every reference resolves", "Patient 1, Encounter 4, Observation 3, MedicationStatement 2, Organization 3; 0 dangling references")
def _():
    raw, b = bundle(S["pid"]["Bongani Mahlangu"], "full")
    assert b["resourceType"] == "Bundle" and b["type"] == "collection", b.get("type")
    k = kinds(b)
    assert (k["Patient"], k["Encounter"], k["Observation"], k["MedicationStatement"], k["Organization"]) == (1, 4, 3, 2, 3), k
    pat = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "Patient")
    assert pat["identifier"][0]["value"] == "8801015800083" and pat["gender"] == "male" and pat["birthDate"] == "1988-01-01", pat
    full_urls = {e["fullUrl"] for e in b["entry"]}
    refs = []

    def walk(x):
        if isinstance(x, dict):
            if "reference" in x:
                refs.append(x["reference"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(b["entry"])
    dangling = [r for r in refs if "https://nhi-connect.local/fhir/" + r not in full_urls]
    assert not dangling, dangling
    S["fhir_full"] = raw
    return f"{len(b['entry'])} entries {dict(k)}; {len(refs)} references, 0 dangling; identifier 8801015800083"


@tc("IT-35", "REQ-005, REQ-008", "Lite FHIR profile keeps clinical data but drops narrative and organisations", "Same clinical resources; no text/Organization/DocumentReference; smaller payload")
def _():
    import gzip
    raw, b = bundle(S["pid"]["Bongani Mahlangu"], "lite")
    k = kinds(b)
    assert (k["Patient"], k["Encounter"], k["Observation"], k["MedicationStatement"]) == (1, 4, 3, 2) and not k["Organization"] and not k["DocumentReference"], k
    # Narrative = a resource-level "text" element (with an XHTML "div"); CodeableConcept.text is allowed.
    narratives = [e["resource"]["resourceType"] for e in b["entry"] if "text" in e["resource"]]
    assert not narratives and '"div"' not in raw.decode(), narratives
    full = S["fhir_full"]
    gf, gl = len(gzip.compress(full)), len(gzip.compress(raw))
    assert len(raw) < len(full)
    S["fhir_sizes"] = (len(full), len(raw), gf, gl)
    return f"full {len(full)} B ({gf} B gzipped) vs lite {len(raw)} B ({gl} B gzipped): {100 - round(100 * len(raw) / len(full))}% smaller ({100 - round(100 * gl / gf)}% gzipped)"

# ---------------------------------------------------------------- REQ-006: consent and break-glass


@tc("IT-36", "REQ-006", "Consent restriction blocks other facilities on every read path, not the recording clinic", "403 CONSENT_RESTRICTED (break-glass offered) at Umhlanga; 200 at Braamfontein")
def _():
    pid = S["pid"]["Sipho Ndlovu"]
    s0, _, _ = call("POST", f"/engine/api/v1/clinic/patients/{pid}/consent", S["clinic"], body={"excludedFacilityId": S["clinic_user"]["facilityId"], "reason": "x"})
    assert s0 == 400, f"excluding own clinic should be refused, got {s0}"
    s, p, _ = call("POST", f"/engine/api/v1/clinic/patients/{pid}/consent", S["clinic"], body={"excludedFacilityId": None, "reason": "Patient's guardian asked that the record stay at Braamfontein"})
    assert s == 201, (s, p)
    S["restriction"] = js(p)["id"]
    s1, p1, _ = call("GET", f"/engine/api/v1/patients/{pid}/record", S["clin2"])
    body = js(p1)
    assert s1 == 403 and body["code"] == "CONSENT_RESTRICTED" and body["breakGlassAvailable"] is True, (s1, body)
    others = [call("GET", f"/engine/api/v1/patients/{pid}/documents", S["clin2"])[0],
              call("GET", f"/engine/api/v1/patients/{pid}/referral-summary", S["clin2"])[0],
              call("GET", f"/engine/api/v1/fhir/Patient/{pid}/$everything", S["clin2"])[0],
              dup(S["clin2"], pid, "Peak Expiratory Flow")[0]]
    assert others == [403, 403, 403, 403], others
    s2, _, _ = call("GET", f"/engine/api/v1/patients/{pid}/record", S["clin"])
    assert s2 == 200, s2
    return f"own-clinic exclusion 400; Umhlanga record 403 + documents/referral/FHIR/duplicate-check {others}; Braamfontein clinician {s2}"


@tc("IT-37", "REQ-006", "Break-glass: validated, grants one request only, flagged in the audit log", "400 invalid; 200 once; next request 403 again")
def _():
    pid = S["pid"]["Sipho Ndlovu"]
    path = f"/engine/api/v1/patients/{pid}/break-glass"
    s1, _, _ = call("POST", path, S["clin2"], body={"reasonCode": "LIFE_THREATENING", "freeText": "short"})
    s2, _, _ = call("POST", path, S["clin2"], body={"reasonCode": "BORED", "freeText": "No real reason given here"})
    s3, p3, _ = call("POST", path, S["clin2"], body={"reasonCode": "LIFE_THREATENING", "freeText": "Severe asthma attack, child cannot speak; need preventer and steroid history"})
    s4, _, _ = call("GET", f"/engine/api/v1/patients/{pid}/record", S["clin2"])
    s5, _, _ = call("POST", path, S["clin"], body={"reasonCode": "OTHER", "freeText": "No restriction applies to me here"})
    s6, _, _ = call("POST", path, S["clinic"], body={"reasonCode": "OTHER", "freeText": "Clinic staff are not clinicians"})
    rec = js(p3)
    assert (s1, s2, s3, s4, s5, s6) == (400, 400, 200, 403, 400, 403) and len(rec["timeline"]) == 5, (s1, s2, s3, s4, s5, s6)
    return f"short text {s1}; bad code {s2}; valid {s3} ({len(rec['timeline'])} entries); next normal request {s4}; unrestricted user {s5}; clinic staff {s6}"


@tc("IT-38", "REQ-006", "Administrator reviews the break-glass event", "Pending event listed; review 204; second review 404; non-admin 403")
def _():
    events = js(call("GET", "/engine/api/v1/admin/break-glass", S["admin"])[1])
    ev = next(e for e in events if e["patientName"] == "Sipho Ndlovu" and e["reviewStatus"] == "PENDING_REVIEW")
    s1, _, _ = call("POST", f"/engine/api/v1/admin/break-glass/{ev['id']}/review", S["admin"], body={"decision": "JUSTIFIED", "note": "Genuine emergency"})
    s2, _, _ = call("POST", f"/engine/api/v1/admin/break-glass/{ev['id']}/review", S["admin"], body={"decision": "NOT_JUSTIFIED"})
    s3, _, _ = call("GET", "/engine/api/v1/admin/break-glass", S["clinic"])
    after = next(e for e in js(call("GET", "/engine/api/v1/admin/break-glass", S["admin"])[1]) if e["id"] == ev["id"])
    assert (s1, s2, s3) == (204, 404, 403) and after["reviewStatus"] == "JUSTIFIED" and after["reviewedBy"] == "System Administrator", (s1, s2, s3, after)
    return f"event by {ev['userName']} ({ev['facilityName']}) reviewed JUSTIFIED {s1}; re-review {s2}; clinic access {s3}"


@tc("IT-39", "REQ-006", "Lifting the restriction restores normal access", "Umhlanga clinician 200 after lift")
def _():
    pid = S["pid"]["Sipho Ndlovu"]
    s1, _, _ = call("DELETE", f"/engine/api/v1/clinic/patients/{pid}/consent/{S['restriction']}", S["clinic"])
    s2, _, _ = call("GET", f"/engine/api/v1/patients/{pid}/record", S["clin2"])
    remaining = js(call("GET", f"/engine/api/v1/clinic/patients/{pid}/consent", S["clinic"])[1])
    assert (s1, s2) == (204, 200) and remaining == [], (s1, s2, remaining)
    return f"lift {s1}; Umhlanga record {s2}; active restrictions 0"


# ---------------------------------------------------------------- DEF-013: sign-in lock-out


@tc("IT-40", "REQ-012 / Security", "Five failed sign-ins lock the account temporarily; an admin password reset unlocks it", "Attempts 1-5 HTTP 401; 6th (even with the right password) 429; after reset 200")
def _():
    s, p, _ = call("POST", "/engine/api/v1/admin/users", S["admin"], body={
        "username": "lock.test", "fullName": "Lock-out Test Nurse", "password": "RightPass2026", "role": "CLINICIAN", "facilityId": S["fac"]})
    assert s == 201, (s, p)
    uid = js(p)["id"]
    wrong = [login("lock.test", f"guess-{i}", "CLINICIAN")[0] for i in range(5)]
    s6, body6 = login("lock.test", "RightPass2026", "CLINICIAN")
    assert wrong == [401] * 5 and s6 == 429 and "Too many failed sign-in attempts" in body6["message"], (wrong, s6, body6)
    other, _ = login("t.moloi", CLINICIAN_PW, "CLINICIAN")
    r, _, _ = call("POST", f"/engine/api/v1/admin/users/{uid}/password", S["admin"], body={"password": "AfterReset2026"})
    s7, _ = login("lock.test", "AfterReset2026", "CLINICIAN")
    assert (other, r, s7) == (200, 204, 200), (other, r, s7)
    return f"attempts 1-5: {wrong}; 6th with correct password: HTTP {s6} ({body6['message']}); other user unaffected {other}; after admin reset {s7}"

# ---------------------------------------------------------------- REQ-001 / REQ-010


@tc("IT-41", "REQ-001", "Facility registry records how each facility connects (adapter type)", "Seeded hospitals keep their adapter type; a newly onboarded clinic is MANUAL_ENTRY")
def _():
    facs = js(call("GET", "/engine/api/v1/admin/facilities", S["admin"])[1])
    types = {f["name"]: f["connectionType"] for f in facs}
    assert all(types.values()), types
    assert types["Khayelitsha Test Clinic"] == "MANUAL_ENTRY", types
    kinds = sorted(set(types.values()))
    assert len(kinds) >= 2, kinds
    s, _, _ = call("GET", "/engine/api/v1/admin/facilities", S["clin"])
    assert s == 403, s
    return f"{len(facs)} facilities, connection types {kinds}; clinician access {s}"


@tc("IT-42", "REQ-010", "Administrator overview is aggregate only: no patient names or ID numbers", "Counts present; none of the 6 demo patients' names or ID numbers in the response")
def _():
    s, p, _ = call("GET", "/engine/api/v1/admin/overview", S["admin"])
    text = p.decode("utf-8")
    o = js(p)
    leaked = [n for n, (idn, _) in DEMO.items() if n in text or idn in text]
    assert s == 200 and o["stats"]["patients"] >= 6 and not leaked, (s, o["stats"], leaked)
    return f"patients {o['stats']['patients']}, facilities {o['stats']['facilities']}, record views today {o['stats']['recordViewsToday']}; identifiers found: none"


# ---------------------------------------------------------------- REQ-012: clinic manages its own staff


@tc("IT-43", "REQ-012", "Clinic adds a nurse at its own hospital, resets her password and disables the account", "201 at own facility; nurse signs in; reset 204 (old 401, new 200); disable ends access")
def _():
    s, p, _ = call("POST", "/engine/api/v1/clinic/staff", S["clinic"], body={
        "username": "n.sithole", "fullName": "Sr N. Sithole", "password": "FirstPass2026", "role": "CLINICIAN"})
    assert s == 201, (s, p)
    nurse = js(p)
    s1, b1 = login("n.sithole", "FirstPass2026", "CLINICIAN")
    assert s1 == 200 and b1["user"]["facilityName"] == "Braamfontein General Hospital", (s1, b1)
    listed = [x["username"] for x in js(call("GET", "/engine/api/v1/clinic/staff", S["clinic"])[1])]
    r, _, _ = call("POST", f"/engine/api/v1/clinic/staff/{nurse['id']}/password", S["clinic"], body={"password": "SecondPass2026"})
    old, _ = login("n.sithole", "FirstPass2026", "CLINICIAN")
    new, b2 = login("n.sithole", "SecondPass2026", "CLINICIAN")
    d, _, _ = call("PATCH", f"/engine/api/v1/clinic/staff/{nurse['id']}", S["clinic"], body={"active": False})
    after, _, _ = call("GET", "/security/api/v1/auth/me", b2["token"])
    assert "n.sithole" in listed and (r, old, new, d, after) == (204, 401, 200, 200, 401), (listed, r, old, new, d, after)
    return f"created at {b1['user']['facilityName']}; signs in 200; reset {r} (old {old}, new {new}); disabled {d}, her token now {after}"


@tc("IT-44", "REQ-012 / Security", "Clinic cannot manage administrators or another hospital's staff; clinicians cannot manage staff", "ADMIN role 400; other facility 404; admin account 404; clinician 403")
def _():
    s1, _, _ = call("POST", "/engine/api/v1/clinic/staff", S["clinic"], body={
        "username": "sneaky.admin", "fullName": "X", "password": "LongEnough1", "role": "ADMIN"})
    s2, _, _ = call("POST", f"/engine/api/v1/clinic/staff/{S['clin2_user']['id']}/password", S["clinic"], body={"password": "Hijack2026!"})
    s3, _, _ = call("PATCH", f"/engine/api/v1/clinic/staff/{S['admin_user']['id']}", S["clinic"], body={"active": False})
    s4, _, _ = call("GET", "/engine/api/v1/clinic/staff", S["clin"])
    still, sb = login("a.khumalo", CLINICIAN_PW, "CLINICIAN")
    call("POST", "/security/api/v1/auth/logout", sb["token"])  # keep a.khumalo signed out for IT-29
    assert (s1, s2, s3, s4, still) == (400, 404, 404, 403, 200), (s1, s2, s3, s4, still)
    return f"create ADMIN {s1}; reset Umhlanga clinician {s2}; disable admin {s3}; clinician listing staff {s4}; a.khumalo unaffected {still}"


@tc("IT-27", "Security", "Sign-out revokes the token", "Token valid before, 401 after")
def _():
    s0, _, _ = call("GET", "/security/api/v1/auth/me", S["clin2"])
    s1, _, _ = call("POST", "/security/api/v1/auth/logout", S["clin2"])
    s2, _, _ = call("GET", "/security/api/v1/auth/me", S["clin2"])
    assert (s0, s1, s2) == (200, 204, 401), (s0, s1, s2)
    return f"before {s0}; logout {s1}; after {s2}"

# ---------------------------------------------------------------- audit trail (Security layer / Objective 5)


@tc("IT-28", "Security (Objective 5)", "Every access and change is in the audit log with user, clinic and patient", "Expected event types present with correct attribution")
def _():
    log = js(call("GET", "/engine/api/v1/admin/audit?limit=1000", S["admin"])[1])
    kinds = {(e["eventType"], e["outcome"]) for e in log}
    needed = {("LOGIN", "SUCCESS"), ("LOGIN", "FAILED"), ("PATIENT_SEARCH", "SUCCESS"), ("PATIENT_SEARCH", "FLAGGED"),
              ("RECORD_VIEW", "SUCCESS"), ("PATIENT_CREATED", "SUCCESS"), ("PATIENT_LINKED", "SUCCESS"),
              ("ENTRY_ADDED", "SUCCESS"), ("DOCUMENT_UPLOADED", "SUCCESS"), ("DOCUMENT_VIEW", "SUCCESS"),
              ("UPDATE_REVIEWED", "SUCCESS"), ("CLINIC_CREATED", "SUCCESS"), ("USER_CREATED", "SUCCESS"),
              ("USER_DISABLED", "SUCCESS"), ("PASSWORD_RESET", "SUCCESS"), ("LOGOUT", "SUCCESS"),
              ("DUPLICATE_TEST_WARNING", "SUCCESS"), ("REFERRAL_SUMMARY", "SUCCESS"), ("FHIR_EXPORT", "SUCCESS"),
              ("CONSENT_ADDED", "SUCCESS"), ("CONSENT_BLOCKED", "FLAGGED"), ("BREAK_GLASS", "FLAGGED"),
              ("BREAK_GLASS_REVIEWED", "SUCCESS"), ("CONSENT_LIFTED", "SUCCESS"), ("LOGIN_LOCKED", "FLAGGED")}
    missing = needed - kinds
    assert not missing, missing
    view = next(e for e in log if e["eventType"] == "RECORD_VIEW" and e["username"] == "t.moloi")
    assert view["facilityName"] == "Braamfontein General Hospital" and view["patientName"], view
    S["audit_events"] = len(log)
    return f"{len(needed)}/{len(needed)} event types logged ({len(log)} events); e.g. {view['fullName']} @ {view['facilityName']} viewed {view['patientName']}"


@tc("IT-29", "Security", "Admin overview reports live sessions and failed sign-ins", "Signed-in users listed; failed sign-ins counted")
def _():
    o = js(call("GET", "/engine/api/v1/admin/overview", S["admin"])[1])
    users = {a["username"] for a in o["activeSessions"]}
    names = [a["username"] for a in o["activeSessions"]]
    assert {"admin", "t.moloi", "braamfontein.clinic"} <= users and o["stats"]["failedSignInsToday"] >= 3, o
    assert len(names) == len(set(names)), f"a person is listed more than once: {names}"
    assert "a.khumalo" not in users, "signed-out user still listed"
    return f"signed in (one row per person): {sorted(users)}; signed-out a.khumalo absent; failed sign-ins today: {o['stats']['failedSignInsToday']}"


passed = sum(r["result"] == "Pass" for r in results)
print(f"\n{passed}/{len(results)} passed")
with open(OUT, "w", encoding="utf-8") as f:
    json.dump({"base": BASE, "ranAt": time.strftime("%Y-%m-%d %H:%M:%S"), "passed": passed, "total": len(results), "cases": results}, f, indent=2)
sys.exit(0 if passed == len(results) else 1)
