# SOC Runbooks

Short triage runbooks, one per event type produced by `generate_logs.py`.
Each entry is a single retrievable chunk: `## RB-NNN <title>` followed by
**What it means**, **Severity guidance**, and **Recommended response**.

## RB-001 Failed logins
**What it means:** One or more authentication attempts rejected for a user or for an
invalid/nonexistent account. A single failure is almost always a mistyped password.
Bursts of 5+ failures in minutes, failures against generic names (admin, test, oracle,
support), or failures from one external source across many accounts indicate password
guessing, credential stuffing, or spraying.
**Severity guidance:** low for one or two failures followed by a success from the user's
normal host. medium for repeated failures (roughly 5-25), an account lockout, or
sustained attempts against invalid users from one source. high only if failures are
followed by a success from the same unusual source, which suggests the guessing worked.
**Recommended response:** Count attempts, sources, and targeted accounts over the last
hour. For medium, confirm with the user that the attempts were theirs, block or rate-limit
the source IP at the perimeter if external, and check whether any attempt succeeded. For a
lockout, verify identity out of band before unlocking. Escalate to incident response if a
success follows the burst.

## RB-002 Port scan
**What it means:** A single source probing many ports or many hosts in a short window:
TCP SYN scans, sequential port sweeps, or hundreds-to-thousands of mostly-rejected
connection attempts. This is reconnaissance, the stage before exploitation. Scans of
service ports (22, 3389, 445, 3306, 5432, 6379, 27017) signal interest in remote access
or databases.
**Severity guidance:** high when the source is external or when the scan crosses many
internal hosts, because reconnaissance usually precedes an intrusion attempt. medium if
the source is a known internal vulnerability scanner or asset-inventory host on its
scheduled window. low only after confirming it is authorized scanning.
**Recommended response:** Check the source IP against the authorized-scanner allowlist
first. If unauthorized and external, block it at the firewall and review whether any
probed port accepted a connection. If internal, isolate the scanning host and treat it as
possibly compromised, since internal scanning often means an attacker is moving laterally.
Preserve firewall and IDS logs, then hunt for follow-on exploitation against the ports
that answered.

## RB-003 Privilege escalation
**What it means:** An attempt to gain rights beyond what the account holds: `sudo` by a
user not in sudoers, token impersonation to obtain SYSTEM, or a user adding themselves to
a privileged group such as Domain Admins without a change ticket. Repeated attempts, or
escalation paired with an unusual process (rundll32.exe, powershell.exe) spawned by an
ordinary user, point at a real intrusion rather than a mistake.
**Severity guidance:** high in almost every case. Successful escalation (group added,
SYSTEM obtained) is high and an incident regardless of intent, because it breaks the
authorization model and may already be an attacker. A single failed `sudo` by an engineer
on their own workstation can be medium after the user confirms it.
**Recommended response:** Determine whether the escalation succeeded. If it did, revoke
the added rights, reset the account's credentials and sessions, and open an incident.
Capture the full process tree and command line, check for persistence created while
elevated, and review what the elevated account touched. Confirm with the user and their
manager whether the action was sanctioned; do not accept the actor's own word alone for a
Domain Admins change.

## RB-004 Malware signature
**What it means:** AV or EDR matched a known-bad signature or file hash: a trojan,
credential dumper such as Mimikatz, a C2 beacon such as Cobalt Strike, botnet code, or
ransomware. The file name often shows the delivery trick (invoice.pdf.exe, a macro-enabled
workbook, a script in /tmp). Quarantine status matters more than the detection itself.
**Severity guidance:** high. A failed quarantine, or a detection paired with an outbound
connection to an external IP on 443/8443/4444, is high and an active-compromise incident:
the code likely ran and is communicating. A successful quarantine of a file that never
executed is still high for triage but is usually closed as contained.
**Recommended response:** Confirm quarantine succeeded. If it failed or C2 traffic was
seen, isolate the host from the network immediately, preserve memory and disk, and open an
incident. Block the C2 destination, then search the fleet for the same hash or signature to
find other infected hosts. Identify the delivery path (email, download, USB, build
pipeline) and reset credentials used on the host, treating them as exposed.

## RB-005 Unusual hours
**What it means:** A successful authentication or sensitive access well outside the
account's normal pattern: a login between roughly 00:00 and 05:00 for a user who is
normally active 09:00-17:00, a first-ever login from a new country, or bulk record access
from an admin page at night. Credentials are valid, so the question is whether the
legitimate owner is using them.
**Severity guidance:** medium by default: unusual timing alone is weak evidence, since
on-call work, travel, and shift changes all look like this. Raise to high if the login
also comes from an unfamiliar external IP or country and is followed by privileged access
or bulk data reads, which together suggest account takeover. Drop to low once the user
confirms the activity or an on-call rotation explains it.
**Recommended response:** Compare against the user's 30-day baseline for hours, geography,
and device, and check for impossible travel against their previous login. Contact the user
through a known channel, never by replying to the session in question. If unconfirmed,
revoke active sessions, force a password reset and MFA re-enrollment, and review everything
the session accessed. Check whether MFA was satisfied or bypassed.

## RB-006 Normal login
**What it means:** A successful, expected authentication: SSO with MFA satisfied, an
accepted public key over SSH, a VPN session from the user's usual location, a clean logout,
or one mistyped password followed by success seconds later from the same internal host.
This is the baseline that makes the other entries legible.
**Severity guidance:** low. Close as routine. A single failure immediately followed by
success from the same host stays low: that is a typo, not an attack. Only reconsider if the
same account shows other anomalies in the same window, such as a new country, an unusual
hour, or a privilege change right after login.
**Recommended response:** No action. Do not alert or page on these; keep them for baseline
and correlation. Verify that MFA and key-based authentication are genuinely being enforced
rather than merely logged, and sample these events periodically to confirm the logging
pipeline is still healthy. Retain per policy so the user's normal hours, locations, and
devices stay available for comparison.

## RB-007 Page view
**What it means:** Ordinary web application traffic: a GET returning 200 or 304, a cached
asset revalidated, a POST creating a record, with a normal browser user-agent and typical
response time. These dominate log volume and are context, not findings, unless the path or
volume is itself sensitive.
**Severity guidance:** low. Close as routine. Two exceptions: access to an administrative
path such as /admin/users deserves a second look at who the user is and whether they hold
that role; and a high record count or request rate from one session is a possible
scraping or data-staging signal and should be read against RB-008 rather than dismissed.
**Recommended response:** No action for ordinary paths. For admin paths, confirm the
account holds the role and that the access fits their job. For unusually large or rapid
reads, pull the session's full request sequence and record counts before deciding. Use
these events to build per-user and per-endpoint baselines, and make sure 4xx and 5xx
spikes are alerted on separately, since a flood of errors can indicate enumeration.

## RB-008 Data exfiltration attempt
**What it means:** Signs that data is being staged or moved out: large or unusual outbound
transfers, bulk reads or exports of records from an admin or reporting path, uploads to
unsanctioned external hosts or cloud storage, archives written to temporary directories, or
sustained outbound sessions to an external IP from a server that should not initiate them.
Volume and destination matter more than any single request.
**Severity guidance:** high when data leaves to an unsanctioned external destination, when
the volume is far above the account's baseline, or when it follows a malware detection or
privilege escalation on the same host, which together indicate the exfiltration stage of an
intrusion. medium for bulk internal reads with no outbound movement yet, or an off-hours
export by a user who legitimately holds export rights.
**Recommended response:** Quantify what left: byte counts, record counts, destination, and
time window. Block the destination and, if the volume is significant or the host is already
suspect, isolate the host and revoke the account's sessions and tokens. Open an incident
and preserve proxy, DNS, firewall, and application logs. Identify the exact data set so
legal and privacy can assess breach-notification duties, and check whether the same account
or destination appears elsewhere in the fleet.
