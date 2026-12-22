# Local service deployment

The optional units in `systemd/` run ARESWxBot as your Linux user. They expect this checkout at `~/bin/ARESWxBot`, the existing `.venv`, and a working live `config.local.yaml`. Adjust `WorkingDirectory` and `ExecStart` together if your checkout is elsewhere. The dashboard listens on loopback using the existing CLI default. [systemd service reference](https://www.freedesktop.org/software/systemd/man/256/systemd.service.html)

## Start and inspect the services

First verify your live profile with the README's `poll --once` command and stop any manually started poller and dashboard. Use the same database path for both services.

```bash
cd ~/bin/ARESWxBot
mkdir -p ~/.config/systemd/user
cp --update=none deploy/systemd/ares-wxbot-*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user start ares-wxbot-poll.service ares-wxbot-dashboard.service
systemctl --user status ares-wxbot-poll.service ares-wxbot-dashboard.service
journalctl --user -u ares-wxbot-poll.service -u ares-wxbot-dashboard.service -n 30
```

If user units already exist, compare and merge your local settings. Open [http://127.0.0.1:8101/](http://127.0.0.1:8101/) and check the age of the last successful poll. After validation, use `systemctl --user enable ares-wxbot-poll.service ares-wxbot-dashboard.service` to start them with your user service manager. The units leave the Phase 4 speech process under direct operator control.

## 24-hour field verification

Record the service start time, last successful provider poll, free disk space and event count. Check those same values at the end of a 24-hour run. Record any service restarts and unresolved history gaps.

```bash
systemctl --user show ares-wxbot-poll.service -p ActiveEnterTimestamp -p NRestarts -p ActiveState
journalctl --user -u ares-wxbot-poll.service --since "24 hours ago"
df -h data
```

Afterward, run the README restore drill into an unused destination. Compare its event count and cursor with the backup report and check that stale feed status is still visible offline. The automated suite also advances an exercise through a simulated overnight outage and duplicate replay.

## Stop and revert

```bash
systemctl --user disable --now ares-wxbot-dashboard.service ares-wxbot-poll.service
```

Use the foreground commands from the README when you want to run the services manually. For a code rollback, stop the units before switching versions. The Phase 4 collector and dashboard can open the existing database.
