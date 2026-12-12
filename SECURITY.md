# Security policy

This project controls physical hardware over Bluetooth. Please report vulnerabilities
privately via a GitHub security advisory rather than a public issue.

## Secrets

- **Never commit a device login key, PSK, MAC or IP address.** The integration stores the login
  key in the Home Assistant config entry (`.storage/`), not in this repository.
- If you accidentally commit a secret, rotate the device binding (re-pair) and consider the key
  compromised.
