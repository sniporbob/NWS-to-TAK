# Automatic startup with systemd

This guide targets Linux hosts running systemd, including Ubuntu 22.04/24.04.
Complete the README's manual setup and confirm the feed works first. The
installer creates the unit file, validates the selected Python/configuration as
the service user, prepares writable storage directories, reloads systemd, enables
boot startup, and starts/restarts the service.

## Install

From the checkout, with your edited `config.toml` and installed `.venv/`:

```bash
sudo .venv/bin/python tools/install_systemd.py --config config.toml
```

Stop a foreground copy before installation; both would otherwise contend for the
same state-file lock. The default service name is `nws-to-tak.service`. The user
is taken from `SUDO_USER`, so the service runs as the original non-root user. If
running from a root shell, name an existing account explicitly:

```bash
sudo .venv/bin/python tools/install_systemd.py --config config.toml --user weatherfeed
```

The account must be able to traverse/read the checkout, use the virtual
environment, read its config and any TLS key/certificate files, and write the
configured state/cache directories. The installer creates missing storage
directories with that account's ownership and checks write access. It does not
change ownership recursively on existing directories. It does not create user
accounts, move the checkout, install Python dependencies, or configure TAK Server.

Preview the exact unit and planned actions without writes, network traffic, or
systemctl calls:

```bash
.venv/bin/python tools/install_systemd.py --config config.toml --dry-run
```

Use the venv interpreter when invoking the helper. The generated `ExecStart`
retains its `.venv/bin/python` path instead of resolving that symlink to a global
Python without the installed dependencies. Absolute paths are embedded in the
unit, including the config path. Keep those files at the installed locations.

## Inspect, restart, and stop

```bash
systemctl status nws-to-tak.service
journalctl -u nws-to-tak.service -f
sudo systemctl restart nws-to-tak.service
sudo systemctl stop nws-to-tak.service
sudo systemctl disable --now nws-to-tak.service
```

After editing ordinary filter/style/network settings, restart the service. Rerun
the installer if the checkout, Python, config file location, or storage paths
change: those paths also affect the generated service access settings. Re-running
installation updates a unit created by this helper, enables it, and restarts it
unless `--no-start` is set. It refuses to overwrite an unrelated unit or a unit
symlink; use another name instead.

The unit waits for `network-online.target`, restarts after unexpected failure with
a 10-second delay, and stops retrying startup/configuration exit code 2 until an
administrator fixes/restarts it. Recoverable poll/delivery errors are handled in
the bridge's own loop. Network-online ordering does not guarantee that NWS or
TAK is reachable. A deliberate `systemctl stop` does not trigger automatic restart.

The service runs with a private temporary directory, no privilege escalation,
owner-only permissions for newly created runtime files, and `ProtectSystem=full`.
Configured state/cache paths are explicitly writable. The generated template is
in [`packaging/systemd/`](../packaging/systemd/nws-to-tak.service.in).

## TLS password environment file

If your private key is encrypted, configure the **name** of its password variable:

```toml
[tls]
key_password_env = "TAK_KEY_PASSWORD"
```

Place the value in a private environment file outside the checkout, using
systemd's environment-file syntax, e.g. `/etc/nws-to-tak.env`:

```ini
TAK_KEY_PASSWORD=replace-with-your-key-password
```

Restrict that file to root (`sudo chmod 600 /etc/nws-to-tak.env`), then include its
path when installing:

```bash
sudo .venv/bin/python tools/install_systemd.py --config config.toml --environment-file /etc/nws-to-tak.env
```

systemd reads that file before dropping privileges. The helper does not copy or
print its contents. Keep it out of Git. This is an environment file, not a shell
script; shell commands/expansion do not run there. The unit does not inherit a
password merely because it was exported in an interactive terminal.

## Installer options

General form: `python tools/install_systemd.py [OPTIONS]`.

| Option | Default | Purpose / example |
| --- | --- | --- |
| `-h`, `--help` | — | Print installer usage. |
| `--config PATH` | `config.toml` in current directory | Existing local config: `--config /opt/nws-to-tak/config.toml`. |
| `--python PATH` | Interpreter running the helper | Service interpreter: `--python /opt/nws-to-tak/.venv/bin/python`. |
| `--user NAME` | Original sudo/current user | Existing non-root account: `--user weatherfeed`. |
| `--name NAME` | `nws-to-tak` | Distinct service instance: `--name nws-tennessee`; `.service` suffix is optional. |
| `--unit-dir PATH` | `/etc/systemd/system` | Where to write the unit; an external path is linked by `systemctl enable`. |
| `--environment-file PATH` | None | Existing systemd environment file, e.g. for the TLS key password. |
| `--no-start` | Off | Install/update and enable at boot, without starting/restarting now. An already running process keeps running. |
| `--uninstall` | Off | Stop/disable and remove only this managed unit; no config/Python dependencies are required. |
| `--dry-run` | Off | Show the unit/planned actions without modifying files or running systemctl. |

Independent instances need distinct configs, `tak.namespace`, state files, and
service names. The helper does not overwrite an unrelated service with a matching
name. An install failure is reported with a nonzero exit code; inspect the printed
error and `systemctl status` before retrying.

## Remove the service

```bash
sudo .venv/bin/python tools/install_systemd.py --uninstall
```

Use the same `--name` and `--unit-dir` if you chose custom values. Removal stops
and disables the unit, deletes its generated file, and reloads systemd. It retains
the checkout, virtual environment, local config, certificates, and runtime data.

References: [systemd.service](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html),
[systemd.exec](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html),
[systemctl](https://www.freedesktop.org/software/systemd/man/latest/systemctl.html).
