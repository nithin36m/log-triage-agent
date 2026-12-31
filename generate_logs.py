"""Generate data/logs.csv: 100 synthetic security log lines with ground-truth severity.

Labels come from the template that produced each line, so true_severity is exact:
  low    - normal logins, page views
  medium - repeated failed logins, logins at unusual hours
  high   - port scans, privilege escalation attempts, malware signatures

Event types are deliberately coarse (auth / web / network / endpoint) and wording
overlaps across severities so no single keyword gives the label away.
"""

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

SEED = 42
COUNTS = {"low": 60, "medium": 25, "high": 15}
OUT = Path(__file__).parent / "data" / "logs.csv"

USERS = ["alice", "bob", "carol", "dave", "erin", "frank", "grace", "heidi",
         "ivan", "judy", "mallory.k", "oscar", "peggy", "trent", "victor", "walter"]
HOSTS = ["web-01", "web-02", "db-01", "vpn-gw", "mail-01", "hr-app", "build-03", "jump-01"]
PAGES = ["/", "/dashboard", "/reports/q3", "/profile", "/settings", "/admin/users",
         "/api/v1/orders", "/help/faq", "/billing/invoices", "/search?q=vpn+setup"]
BROWSERS = ["Chrome/131.0", "Firefox/133.0", "Safari/18.1", "Edge/131.0"]
LOCATIONS = ["Toronto, CA", "Austin, US", "Berlin, DE", "Lagos, NG", "Sao Paulo, BR",
             "Hanoi, VN", "Bucharest, RO", "Pune, IN"]
MALWARE = ["Trojan.GenericKD.4721", "Emotet.B", "Win32/Qakbot.AZ", "Cobalt Strike beacon",
           "Mimikatz credential dumper", "Linux.Mirai.X", "Ransom:Win32/LockBit"]
FILES = ["invoice_8812.pdf.exe", "update_patch.ps1", "Q4_bonus.xlsm", "svchost32.exe",
         "/tmp/.x/kworkerd", "setup_helper.dll", "readme.hta"]
PORT_SETS = ["22,23,80,443,3389", "1-1024", "21,22,25,110,143,445", "3306,5432,6379,27017",
             "135,139,445,5985", "8000-8100"]


def internal_ip(r):
    return f"10.{r.randint(0, 3)}.{r.randint(0, 254)}.{r.randint(2, 254)}"


def external_ip(r):
    return f"{r.choice([45, 77, 91, 103, 185, 196, 203])}.{r.randint(0, 255)}." \
           f"{r.randint(0, 255)}.{r.randint(1, 254)}"


def any_ip(r):
    return internal_ip(r) if r.random() < 0.6 else external_ip(r)


def business_time(r, day):
    return day.replace(hour=r.randint(8, 18), minute=r.randint(0, 59), second=r.randint(0, 59))


def odd_time(r, day):
    return day.replace(hour=r.choice([0, 1, 2, 3, 4]), minute=r.randint(0, 59),
                       second=r.randint(0, 59))


def any_time(r, day):
    return day.replace(hour=r.randint(0, 23), minute=r.randint(0, 59), second=r.randint(0, 59))


# Each template: (event_type, time_fn, ip_fn, message_fn)
LOW = [
    ("auth", business_time, internal_ip, lambda r: (
        f"User {r.choice(USERS)} logged in successfully to {r.choice(HOSTS)} via SSO "
        f"(MFA ok, {r.choice(BROWSERS)})")),
    ("auth", business_time, any_ip, lambda r: (
        f"Accepted publickey for {r.choice(USERS)} on {r.choice(HOSTS)} port 22 ssh2")),
    ("auth", business_time, internal_ip, lambda r: (
        f"Login for {r.choice(USERS)} failed once (mistyped password), succeeded on retry "
        f"{r.randint(5, 40)}s later")),
    ("auth", business_time, internal_ip, lambda r: (
        f"User {r.choice(USERS)} logged out of {r.choice(HOSTS)} after "
        f"{r.randint(10, 480)} min session")),
    ("web", business_time, any_ip, lambda r: (
        f"GET {r.choice(PAGES)} 200 {r.randint(800, 90000)}B user={r.choice(USERS)} "
        f"ua={r.choice(BROWSERS)} rt={r.randint(12, 400)}ms")),
    ("web", business_time, any_ip, lambda r: (
        f"GET {r.choice(PAGES)} 304 user={r.choice(USERS)} cached asset revalidated")),
    ("web", business_time, internal_ip, lambda r: (
        f"POST /api/v1/orders 201 user={r.choice(USERS)} order_id={r.randint(10000, 99999)}")),
    ("network", business_time, internal_ip, lambda r: (
        f"VPN session established for {r.choice(USERS)} from {r.choice(LOCATIONS[:3])} "
        f"(usual location), assigned 172.16.{r.randint(0, 9)}.{r.randint(2, 250)}")),
]

MEDIUM = [
    ("auth", any_time, any_ip, lambda r: (
        f"{r.randint(6, 25)} failed password attempts for {r.choice(USERS)} on "
        f"{r.choice(HOSTS)} within {r.randint(2, 9)} min; account not locked")),
    ("auth", any_time, external_ip, lambda r: (
        f"Failed password for invalid user {r.choice(['admin', 'test', 'oracle', 'support'])} "
        f"on {r.choice(HOSTS)} port 22 ssh2 (attempt {r.randint(5, 30)} from this source)")),
    ("auth", any_time, any_ip, lambda r: (
        f"Account {r.choice(USERS)} locked after {r.randint(5, 10)} consecutive bad passwords")),
    ("auth", odd_time, external_ip, lambda r: (
        f"User {r.choice(USERS)} logged in successfully to {r.choice(HOSTS)} at an unusual "
        f"hour from {r.choice(LOCATIONS[3:])} (first login from this country)")),
    ("auth", odd_time, internal_ip, lambda r: (
        f"Accepted password for {r.choice(USERS)} on {r.choice(HOSTS)}; user normally "
        f"active 09:00-17:00")),
    ("web", odd_time, any_ip, lambda r: (
        f"GET /admin/users 200 user={r.choice(USERS)} outside normal working hours, "
        f"{r.randint(40, 300)} records viewed")),
]

HIGH = [
    ("network", any_time, any_ip, lambda r: (
        f"IDS: TCP SYN scan detected, ports {r.choice(PORT_SETS)} probed on "
        f"{r.randint(3, 60)} hosts in {r.randint(5, 90)}s")),
    ("network", any_time, external_ip, lambda r: (
        f"Firewall: {r.randint(200, 5000)} connection attempts to sequential ports on "
        f"{r.choice(HOSTS)} from single source, most rejected")),
    ("endpoint", any_time, internal_ip, lambda r: (
        f"sudo: {r.choice(USERS)} : user NOT in sudoers ; COMMAND=/bin/bash ; "
        f"host={r.choice(HOSTS)} (attempt {r.randint(2, 8)})")),
    ("endpoint", any_time, internal_ip, lambda r: (
        f"Process {r.choice(['rundll32.exe', 'powershell.exe', 'python3'])} spawned by "
        f"{r.choice(USERS)} attempted token impersonation to obtain SYSTEM on {r.choice(HOSTS)}")),
    ("auth", any_time, internal_ip, lambda r: (
        f"User {r.choice(USERS)} added self to group Domain Admins without change ticket")),
    ("endpoint", any_time, internal_ip, lambda r: (
        f"AV: {r.choice(MALWARE)} signature matched in {r.choice(FILES)} on "
        f"{r.choice(HOSTS)}; quarantine {r.choice(['succeeded', 'FAILED'])}")),
    ("endpoint", any_time, internal_ip, lambda r: (
        f"EDR: hash of {r.choice(FILES)} matches known {r.choice(MALWARE)} sample; "
        f"outbound connection to {external_ip(r)}:{r.choice([443, 8443, 4444])} observed")),
]


def build_rows(rng):
    start = datetime(2026, 12, 1)
    rows = []
    for severity, templates in (("low", LOW), ("medium", MEDIUM), ("high", HIGH)):
        for i in range(COUNTS[severity]):
            event_type, time_fn, ip_fn, msg_fn = templates[i % len(templates)]
            day = start + timedelta(days=rng.randint(0, 29))
            rows.append({
                "timestamp": time_fn(rng, day).isoformat(),
                "source_ip": ip_fn(rng),
                "event_type": event_type,
                "message": msg_fn(rng),
                "true_severity": severity,
            })
    rng.shuffle(rows)
    return rows


def main():
    rows = build_rows(random.Random(SEED))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {OUT}")


if __name__ == "__main__":
    main()
