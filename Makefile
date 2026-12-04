.PHONY: install test
install:
	install -d -m 0755 /usr/local/share/cockpit/iptables /usr/local/libexec/cockpit-iptables
	install -d -m 0700 /etc/cockpit-iptables /var/lib/cockpit-iptables
	install -m 0644 ui/manifest.json ui/index.html ui/style.css ui/app.js /usr/local/share/cockpit/iptables/
	install -m 0755 firewallctl.py /usr/local/libexec/cockpit-iptables/firewallctl
	install -m 0644 systemd/cockpit-iptables-transaction.service /etc/systemd/system/
	systemctl daemon-reload

test:
	python3 -m unittest discover -s tests -v
	node --check ui/app.js
