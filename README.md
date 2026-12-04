# Cockpit IPtables

![Vibecoded](https://img.shields.io/badge/vibecoded-100%25-yellowgreen)

A small, build-free Cockpit extension: one Bash script, one syntax-highlighted textarea, Apply,
and a temporary Confirm button. No parsing or generation of firewall rules.

## Install

Requirements: Cockpit, systemd, Python 3, Bash, GNU make/install, flock (util-linux); iptables and
ip6tables (or whatever commands your own script uses). Debian/Arch-style
systems are intended. No npm, web server, React, database, or custom HTTP API.

From the extracted directory:

```sh
sudo make install
```

Do not overwrite an existing managed script when upgrading. Installation never
runs a firewall script or changes any firewall rules. Log out of Cockpit and
log back in, then choose **IPtables** under Tools and enable administrative access.

### First launch

If no managed script exists, the editor is enabled and its button reads
**Create script**. Paste your known-good, already tested script that recreates
the currently working firewall, and click Create script. This validates Bash
syntax and saves it without executing it or modifying live firewall rules.
The button then becomes **Apply**. Subsequent applications use the usual
30-second rollback transaction.

Creating a file does not establish that its contents are safe or reproduce the
live firewall. Do not use an untested candidate as the initial rollback baseline.
Alternatively, install an existing known-good script from the command line:

```sh
sudo install -m 0700 /path/to/your/firewall.sh /etc/cockpit-iptables/firewall.sh
```

On Debian, the script can continue to save rules itself with `iptables-save`
and `ip6tables-save` to `/etc/iptables/rules.v4` and `/etc/iptables/rules.v6`.
The module does not manage those files directly or install netfilter-persistent.
On Arch, use the paths and persistence mechanism already used by your machine.
The controller always runs the script with `/bin/bash`, as root, from its own
configuration directory. Use absolute paths for any other files it needs.

## Uninstall

```sh
sudo make uninstall
```

Removes the installed Cockpit UI files, helper, and systemd service, then
reloads systemd. The firewall script in `/etc/cockpit-iptables/` and recovery
data in `/var/lib/cockpit-iptables/` are preserved for reinstallation.
Live firewall rules and any persistent iptables rules are left untouched.
Uninstall refuses to run during an active transaction or pending recovery.
Close the Cockpit IPtables page before uninstalling. To reinstall, simply run
`sudo make install` again; uninstalling first is optional.

## Editor

The native textarea has a lightweight, local Bash highlighting layer for
comments, strings, variables, keywords, common firewall commands, options and
operators. Light/dark colors follow the browser color scheme; forced-colors
mode uses plain text. The highlighter is for display only, not a complete Bash
parser (nested expansions and here-documents are not fully highlighted).
The original text is still sent unchanged to the backend. No external
JavaScript dependencies, network requests or frontend build step are needed.

## Transaction behavior

1. Apply sends the edited source, an identifier, and its original SHA-256 revision
   to a root-only helper using `cockpit.spawn`. The helper checks Bash syntax,
   rejects stale revisions and concurrent transactions, and stores the old/new
   source in a private directory. It starts a system-level service.
2. The systemd service replaces the managed script atomically and executes it.
   The script has a 20-second execution limit. Any nonzero exit or timeout causes
   immediate rollback.
3. After successful execution, the service opens a 30-second confirmation window.
   Confirm must reach the server before its monotonic deadline. The UI polls the
   server once per second; its displayed countdown is informational.
4. Without confirmation, the service restores the previous script atomically and
   executes it. That also restores saved IPv4/IPv6 rules if the previous script
   writes them. No dependency on an open browser or Cockpit session.
5. The service has an ExecStopPost recovery hook for unexpected interruption.
   If the previous script itself fails, the UI reports rollback failure and
   blocks further Apply operations until recovery.

## Design constraints

- This is intentionally a **root shell editor**. It is not a restricted firewall
  rule editor. Only users with Cockpit administrative access may use it.
- Your previous script must faithfully recreate the previously working firewall
  (including both address families and persistent rule files). A snapshot of
  live kernel rules is not taken, by design. Out-of-band changes are not recovered.
- Use a synchronous, repeatable Bash script, preferably with `set -e` (or explicit
  error checks). Do not daemonize, start background work, or change systemd/Cockpit
  infrastructure from the script. `bash -n` detects syntax errors, not bad rules.
- Keep an independent console available for the first real test. A failed previous
  script, hard reboot/power loss, or unrelated network changes can still cause
  lockout. This version does not implement boot-time transaction recovery. The
  backups and state are retained on disk for manual recovery.
- A transaction makes the candidate canonical before execution, since scripts may
  refer to their own filename. Consequently the script's persistence writes also
  occur before confirmation. On normal rollback, the old script writes them back.
- Any authorized root admin can confirm the currently pending transaction; it is
  not tied to a single browser tab. Do not edit the file from outside the module
  while a transaction is running. Browser reload can discard an unsaved draft.

## Diagnostics and manual recovery

```sh
sudo journalctl -u cockpit-iptables-transaction.service -n 100 --no-pager
sudo /usr/local/libexec/cockpit-iptables/firewallctl status
# Retry a failed rollback, from a local console after correcting the cause:
sudo /usr/local/libexec/cockpit-iptables/firewallctl retry-rollback
```

For interrupted transactions after power loss, inspect
`/var/lib/cockpit-iptables/state.json` and `previous.sh` from a local console.
If the service is inactive and state is applying/awaiting/rolling_back, the root
helper's `recover` command restores and runs the previous script. Do not run
`recover` manually while the service is active.

## Tests

```sh
make test
```

Uses Python's standard unittest and Node.js for JavaScript syntax checking and highlighting tests.
Backend tests execute harmless scripts in temporary directories, mocking systemd
startup. No real firewall, Cockpit session or running systemd instance is needed.
Live Cockpit/systemd integration and real network lockout tests are still required.
