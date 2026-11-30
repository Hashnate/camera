# WorkSight Activity Agent

Reports **input presence** (active vs idle) for one office PC, so managers can tell whether someone seen at their
desk on camera is actually working. It is a companion to the camera desk-presence feature, not a replacement.

> **This is disclosed monitoring on company-owned PCs — not covert spyware.** Install it openly, as a named
> service, and tell staff it is running. Deploying it secretly, or on anyone's personal device, is out of scope
> and in most places unlawful. See **Lawful use** below.

## What it collects — and what it refuses to collect

| Collected | Never collected |
|---|---|
| Seconds of each minute with *any* keyboard/mouse input (from the OS idle timer) | Keystrokes, typed text, key codes |
| Foreground **application name** (`chrome`, `excel`) | Window **titles**, URLs, document names |
| Whether the screen was locked | Mouse coordinates, clicks, scroll |
| Hostname, OS, agent version | Screenshots, clipboard, camera, microphone, files |

The agent reads the operating system's **idle timer** (`GetLastInputInfo` on Windows). It installs **no keyboard
or mouse hook**, so it *cannot* observe what is typed, even in principle. That is the core design choice — keep it.

## How it fits the backend

```
PC ──HTTPS, X-Device-Key──► POST /api/agent/activity   (device-token lane, app/routers/agent.py)
                            GET  /api/agent/config
Managers ──signed in──────► GET  /api/activity/employees/{code}/summary   (reports.view)
                            POST /api/activity/devices                    (setup.manage)
```

Each PC authenticates with its own `ws_agent_…` token (hashed in the DB, revocable per PC — see
`backend/app/activity_tokens.py`). A token can only post its own windows and read its config; it can read no data.

## Deploy

1. **Register the PC** (prints the token once):
   ```bash
   docker compose exec backend python -m app.activity_tokens create "Reception PC" --employee EMP-010
   ```
2. **Configure**: copy `worksight-agent.example.ini` to `worksight-agent.ini`, set `server_url` and the token.
3. **Test it talks to the server**:
   ```bash
   python worksight_agent.py --config worksight-agent.ini --once
   ```
4. **Install as a *visible* service** so it is listed in Services / Task Manager (do not hide it). With NSSM:
   ```bat
   nssm install "WorkSight Activity Agent" "C:\Python311\python.exe" ^
     "C:\Program Files\WorkSight\worksight_agent.py" --config "C:\ProgramData\WorkSight\worksight-agent.ini"
   nssm set "WorkSight Activity Agent" Description "Records active/idle time for workforce reporting. No keystrokes."
   nssm start "WorkSight Activity Agent"
   ```
   (Freezing with PyInstaller works too — the agent has **no third-party dependencies**, only the Python stdlib.)

No local Python? Stick with the Docker-based workflow the rest of this project uses.

## Lawful use (read before deploying)

The office is in Sri Lanka (Asia/Colombo); the Personal Data Protection Act No. 9 of 2022 applies.

- **Disclose it.** Name activity monitoring in the employment terms and have each employee acknowledge it. Record
  the acknowledgement with `--notice-ack` / the dashboard so there is an audit trail (`ActivityDevice.noticeAckAt`).
- **Be specific.** Tell staff it records active/idle time and app names, **not** message content.
- **Company devices only.** Never install on a personal device.
- **Proportionate + retained briefly.** Keep only what the reporting needs; set a retention window and delete
  older `ActivityWindow` rows.
- **Managers only.** Reports are gated behind `reports.view`; employees cannot see each other's activity.

Have the final policy wording reviewed by someone qualified in local labour/data-protection law. This README is
engineering guidance, not legal advice.

## Single .exe — easiest, no Python on the employee PC

The agent can be shipped as one self-contained `worksight-agent.exe` that bundles Python, so employee PCs need **nothing** installed. The exe is also **self-installing**: double-click it, paste the token once, and it copies itself into place, starts, and runs at every logon.

### Get the exe (built on Windows — can't be built on the Linux server)
- **CI (recommended):** GitHub → Actions → **Build Windows agent** → *Run workflow*. Download `worksight-agent.exe` from the run's Artifacts. (Or push a tag `agent-v0.1.0` to get a Release with the exe attached.) See [.github/workflows/agent-windows.yml](../.github/workflows/agent-windows.yml).
- **Or locally on any Windows PC** with Python:
  ```
  pip install pyinstaller
  pyinstaller --onefile --console --name worksight-agent worksight_agent.py
  ```
  The exe lands in `dist\worksight-agent.exe`.

### Use it on each PC
1. Dashboard → **Activity → Register PC** → copy the token.
2. Put `worksight-agent.exe` on the PC and **double-click it**. Paste the token when asked. Done.

**Fully hands-off option:** drop a text file named `token.txt` (containing just the token) next to the exe before running it — it reads the token from there and asks nothing. You can pre-stage `worksight-agent.exe` + `token.txt` per PC and just run the exe.

Advanced (scripted) equivalents:
```
worksight-agent.exe --install --token ws_agent_xxxxx     install silently with a given token
worksight-agent.exe --install                            install, prompting for the token
```
To remove it: delete `%LOCALAPPDATA%\WorkSight` and the `WorkSight Activity Agent.vbs` shortcut in the Startup folder (or run `uninstall-windows.bat`).
