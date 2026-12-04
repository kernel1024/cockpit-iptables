.PHONY: install uninstall test
install:
	install -d -m 0755 /usr/local/share/cockpit/iptables /usr/local/libexec/cockpit-iptables
	install -d -m 0700 /etc/cockpit-iptables /var/lib/cockpit-iptables
	install -m 0644 ui/manifest.json ui/index.html ui/style.css ui/app.js ui/highlight.js /usr/local/share/cockpit/iptables/
	install -m 0755 firewallctl.py /usr/local/libexec/cockpit-iptables/firewallctl
	install -m 0644 systemd/cockpit-iptables-transaction.service /etc/systemd/system/
	systemctl daemon-reload

# Preserve firewall.sh and recovery data across uninstall/reinstall.
uninstall:
	@set -eu; \
	if [ "$$(id -u)" -ne 0 ]; then echo "Run uninstall as root." >&2; exit 1; fi; \
	if [ -d /var/lib/cockpit-iptables ]; then \
		exec 9>>/var/lib/cockpit-iptables/lock; flock -x 9; \
	fi; \
	if [ -f /etc/systemd/system/cockpit-iptables-transaction.service ] || [ -x /usr/local/libexec/cockpit-iptables/firewallctl ]; then \
		state=$$(systemctl show -p ActiveState --value cockpit-iptables-transaction.service); \
		case "$$state" in inactive|failed) ;; *) echo "Transaction service is active; wait until it finishes." >&2; exit 1;; esac; \
	fi; \
	python3 -c 'import json, sys; from pathlib import Path; p = Path("/var/lib/cockpit-iptables/state.json"); phase = json.loads(p.read_text())["phase"] if p.exists() else "idle"; sys.exit("Transaction pending or requires recovery; uninstall refused." if phase in {"queued", "applying", "awaiting", "rolling_back", "rollback_failed"} else 0)'; \
	rm -f /usr/local/share/cockpit/iptables/manifest.json /usr/local/share/cockpit/iptables/index.html /usr/local/share/cockpit/iptables/style.css /usr/local/share/cockpit/iptables/app.js /usr/local/share/cockpit/iptables/highlight.js; \
	rm -f /usr/local/libexec/cockpit-iptables/firewallctl /etc/systemd/system/cockpit-iptables-transaction.service; \
	for dir in /usr/local/share/cockpit/iptables /usr/local/libexec/cockpit-iptables; do \
		if [ -d "$$dir" ]; then rmdir --ignore-fail-on-non-empty "$$dir"; fi; \
	done; \
	systemctl daemon-reload

test:
	python3 -m unittest discover -s tests -v
	node --check ui/app.js
	node --check ui/highlight.js
	node tests/test_highlight.js
