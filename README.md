# dodobe companion (Windows)

A small tray app for the Windows PCs around a Dodobe box. It does these things:

1. **Stays in the notification area**: it starts at every sign-in, and one copy runs at a time.
2. **Opens Dodobe**: click the icon, or choose **Open Dodobe** (default `http://dodobe`, the same
   address the box's notifications link to).
3. **Keeps Dodobe's network folders on drive letters**, for example `L:` Library, `M:` Dumpsite,
   `S:` By species and `P:` Pool, across restarts.
4. **Uploads folders to the dumpsite**, with every file checked and the upload carried on after any
   drop (below).
5. **Restarts or shuts down the box** (Dodobe Admins only), and **wakes it up** with a wake-on-LAN
   packet.
6. **Updates itself** from this repository's releases (below).

## How the drives survive a restart

- The drives are mapped as Windows *remembered* (persistent) drives, the same as
  `net use L: \\dodobe\Library /persistent:yes`. Windows restores them at sign-in.
- The login is saved in **Credential Manager** under the box's name (`dodobe`), as `cmdkey` would.
  Windows uses it for that reconnect. It is never stored in a file.
- If the box wasn't reachable at sign-in (it was off, or the network came up late), Windows leaves the
  drive "unavailable". The companion checks every minute (every 20 s while something is wrong) and
  reconnects. It never takes over a letter used by a disk or by another network folder.
- If the box refuses the login (for example, the Dodobe password changed), it stops retrying. The dot
  turns red and a notification asks you to re-enter the password in Settings.

The login is the person's **Dodobe name and password**. On the box, Samba maps the name to its
`dbs-<name>` account (`agent/dodobe_agent.py`, `samba_apply`).

That account exists only once Dodobe has turned the person's **network login** on. Signing in to the
studio with the password does it, and so does *Settings > Network folders* (`/account/network`).
Someone an Admin just created, or who only ever signs in through Cloudflare Access or Google, has none
yet. The box then doesn't know the name, and Samba treats the PC as a guest, which Windows 11 refuses:
*"You can't access this shared folder because your organization's security policies block
unauthenticated guest access" (error 1272)*.

So **Connect** first signs in to Dodobe with the name and password, over the local network. That
checks them with Dodobe itself (a wrong one says so plainly) and has Dodobe turn the network login on,
before any folder is opened. Viewers and the break-glass account have no network login, and Dodobe
says so.

The companion never lets Windows sign in to the box as the PC's own account. With no Dodobe login
saved for the box's address, it asks for the password rather than trying.

## Uploading a folder

Choose **Upload a folder to Dodobe…** (or the button in **Uploads…**), pick a folder and confirm. It
goes to the dumpsite's **Drop here** folder (`\\dodobe\Dumpsite\Drop here`). Dodobe imports it from
there, as it does any drop.

- **Nothing half-copied reaches Drop here.** Dodobe imports whatever has sat still in Drop here for a
  few minutes, so the files go first to `Dumpsite\.companion-uploads\<PC>-<job>\`. When every file
  is there and checked, the whole folder moves into Drop here in one rename. If a folder of the same
  name is already waiting there, it becomes "<name> (2)".
- **Checksums.** Each file's SHA-256 is computed from this PC's copy and from the box's copy. The box's
  copy is read back unbuffered, so the check sees what's on the box's disk, not Windows' cache. A file
  that doesn't match is sent again, up to 3 times, before the upload stops with the reason.
- **Resume and retry.** If the connection drops, the upload waits (yellow "Waiting for Dodobe") and
  carries on from where the box's copy ends. The final checksum covers the bytes sent before the drop.
  Upload jobs are saved in `%LOCALAPPDATA%\dodobe-companion\uploads`, so they also carry on after the
  app or the PC restarts. A file changed on this PC mid-upload is sent again from the start. A file
  deleted from this PC is skipped and reported.
- **Uploads…** shows each upload's progress and speed, with **Pause**, **Resume** and **Cancel**. Cancel
  removes what was sent. A notification says when an upload finishes or stops.
- It skips the junk Dodobe would delete anyway (`Thumbs.db`, `desktop.ini`, `.DS_Store`, `._*`).
  Duplicates, photographers and file types are handled by Dodobe's import as usual.

## Restarting, shutting down and waking the box

From the **Dodobe box** menu:

- **Restart…** and **Shut down…** ask you to confirm, then sign in to the studio on the local network
  (`http://dodobe`). They send the same request as *Settings > System > Restart / Shut down*, and sign
  out. Only a **Dodobe Admin** can do this; the studio refuses anyone else. The password is the one
  saved in Settings, kept as a Windows credential (`dodobe-companion:studio:<box>`) because Windows
  never hands back the file-sharing one. The box stops Dodobe cleanly (the database closes first) and
  then powers off or reboots.
- **Wake it up** sends a wake-on-LAN magic packet to the box's network card. It goes to
  255.255.255.255 and to the box's network's broadcast address, on UDP ports 9 and 7, three times. It
  then watches for the box for 5 minutes and tells you when it's up. The companion learns the box's
  network card (MAC) address by itself whenever the box is on (saved in `box.json`), or you can type it
  in Settings.

For waking to work:

- **The box arms its network card.** The agent sets `802-3-ethernet.wake-on-lan magic` on the wired
  connection at every start (`wake_on_lan` in `agent/dodobe_agent.py`), and with `ethtool` too where
  it's installed.
- **The box's BIOS must allow it.** Look for "Wake on LAN", "Power on by PCI-E" or "Resume by LAN",
  and turn off "ErP"/"deep sleep" if there is such an option. A shut-down box then wakes like a
  sleeping one.
- **The box must be on a network cable, on the same network as the PC.** Wi-Fi can't be woken this way,
  and routers don't pass the broadcast between networks.

## Updating itself

The companion keeps itself up to date, with nothing to click:

- **When it looks:** two minutes after it starts, then every 6 hours, it asks GitHub for this
  repository's latest release. The repository is public, so no token is needed.
- **Download and checks:** if that release is newer than the running version, it downloads the
  installer to `%LOCALAPPDATA%\dodobe-companion\updates`. The file is kept only if its **SHA-256
  matches the digest GitHub records** for that release file, its size matches, and it's named like
  the companion's installer for that version. Drafts and prereleases are ignored. Only https is used.
- **When it installs:** only while nothing is going on, meaning no upload under way and no settings
  window open. Otherwise it tries again every 10 minutes.
- **How it installs:** it runs the installer silently. That's a per-user install, so there's no admin
  prompt. It quits itself, then `cmd.exe` starts it again once the installer has finished. If the
  install failed, the old version starts, since the installer leaves it in place. A notification
  says "The companion was updated to …".
- **No retry loop:** a version it tried but which didn't install isn't tried again for a day
  (`update.json`). `update-install.log` has the installer's own log.
- **Turning it off:** **Update automatically** in the tray menu. The menu also shows the running
  version.

Copies before v1.3.0 don't have this, so they need one manual install of v1.3.0 or later. A copy run
from the source (`version.py` says `0.0.0`) never updates itself; the build writes the real version
there.

One caveat: the installer isn't code-signed. The checksum proves the download is the file published
in the release, but anyone who can publish releases in this repository can push code to every PC
running the companion. Keep the repository's write access to people you trust; signing the installer
would close this gap.

## Using it: it sets itself up

On first run the Settings window opens and looks for the box at once. Type your **Dodobe name** and
**password** and press **Connect**. The companion fills in everything else:

- **The box**, local network first (below), shown as "Found dodobe on this network: dodobe.local
  (192.168.0.246)". If there are several, a list lets you pick.
- **Your drives:** it signs in, lists the box's network folders, and tries to open each one. Every
  folder your login may open is ticked, on its usual letter where that's free (L: Library, M: Dumpsite,
  S: By species, P: Pool; otherwise from Z down). Folders it can't open are listed but not ticked.
- **The dumpsite** is the folder with a `Drop here` folder in it, whatever it's called.
- **The homepage** is the box's address. **The network card (MAC)** is learned while the box is on.

You can change any of it before or after: untick folders, pick other letters, or open **Advanced**
(address, homepage, dumpsite folder, network card, a hidden folder by name). Typing an address there
turns off following the box by itself.

### Finding the box: the local network first, the tailnet only if it isn't here

On this network the companion asks over mDNS for the hosts announcing Samba (the box's Avahi does)
and for `dodobe.local`. It also tries the PC's own resolver, and does a quick sweep of the PC's
networks (each a /24) for anything answering on port 80, for networks where multicast is blocked.

A candidate counts only if it answers like Dodobe's gateway: `/healthz` says `ok`, and the sign-in
page is titled "Sign in · dodobe", or a new box sends you to its first-time setup. A NAS, router or
TV doesn't pass.

Only if no box answers here does it look on the tailnet: the Tailscale app's online peers, and
MagicDNS. On a PC with Tailscale, plain `dodobe` often resolves to the box's 100.x tailnet address
even at home. That's why the companion never just uses that name, and why local addresses always win.

The address kept is the box's `.local` name when the PC resolves it to the box, so it keeps working
if the box's IP changes. Otherwise it's the IP. Over the tailnet it's the MagicDNS name, or the
Tailscale IP.

### Following the box

- **If the box stops answering** where it was for about a minute, the companion looks for it again.
  That happens when its address changed, or a laptop left home. It looks on this network first, then
  the tailnet.
- **While it reaches the box over the tailnet,** it looks every 10 minutes for the box on this network.
- **When it finds the same box elsewhere,** it moves everything there: drives on the same letters,
  saved logins (the old address's are removed), and unfinished uploads. A notification says so.
- **It never follows to a different box.** "The same box" means the same network card (MAC), or,
  where that isn't known (over the tailnet), the same name.
- **Moving needs the saved password** (the one kept for restart and shut-down). Without it, the
  notification asks you to open Settings and connect.

The tray menu has:

- **Open Dodobe**
- **Network drives**: each drive and its state. Click one to open it, or choose **Reconnect now**.
- **Upload a folder to Dodobe…** and **Uploads…**
- **Dodobe box**: **Wake it up**, **Restart…** and **Shut down…**
- **Settings…**, **Start with Windows**, **Open log** and **Quit**

Settings also has the **Dumpsite folder** (usually `Dumpsite`) and the box's **Network card**
(blank: the one learned).

| Dot | Means |
|---|---|
| green | every chosen drive is connected |
| yellow | some are connected; the tooltip says what's wrong with the rest |
| red | the box can't be reached, or it refused the login |
| grey | not set up yet |

## Files

- Program: `%LOCALAPPDATA%\Programs\dodobe companion` (a per-user install, so no admin prompt).
- Settings and log: `%LOCALAPPDATA%\dodobe-companion\config.json` and `companion.log`.
- Login: Credential Manager > Windows Credentials > `dodobe` (file sharing) and Generic Credentials >
  `dodobe-companion:studio:dodobe` (restart and shut down).
- Uploads: `%LOCALAPPDATA%\dodobe-companion\uploads\*.json` (one per upload; the last 20 finished
  ones are kept). The box's address and network card: `box.json`.

Uninstalling (*Settings > Apps*) stops the app, disconnects the drives it made, removes the saved
logins and the start-up entry, and asks whether to delete the settings and log.

## Code

```
companion/
  dodobe_companion.pyw   the tray app (pystray) and the watcher thread; Tk runs on the main thread
  keeper.py              ensure (reconnect what's missing), apply (a settings change), find_shares, forget
  winnet.py              ctypes: Credential Manager, WNetAddConnection2/Cancel/GetConnection, NetShareEnum
  settings_window.py     the tkinter settings window
  uploader.py            uploads: staging, checksums, waiting out drops, resuming, the move into Drop here
  uploads_window.py      the Uploads window
  studio.py              restart and shut down through the studio's own form (sign in, post, sign out)
  wol.py                 the wake-on-LAN magic packet
  discover.py            finding the box: mDNS, the PC's resolver, a /24 sweep, then Tailscale; the Dodobe check
  mdns.py                a small mDNS client (browse, resolve, reverse), plain sockets
  updater.py             updating itself: the latest release, its SHA-256 checked, the silent install
  version.py             the version (0.0.0 here; the build writes the release's)
  config.py              settings, validation, drive-letter suggestions (no Windows calls; tested anywhere)
  dodobe-companion.spec  PyInstaller          dodobe-companion.iss  Inno Setup
tests/test_config.py        python3 tests/test_config.py
tests/test_features.py      python3 tests/test_features.py (uploads with drops and damage, wake-up, a fake studio)
tests/test_discovery.py     python3 tests/test_discovery.py (mDNS packets, the Dodobe check, local before tailnet,
                            the folder plan)
tests/test_updates.py       python3 tests/test_updates.py (versions, checked downloads, releases it refuses)
tests/fake_release_server.py  CI: a stand-in for GitHub's latest release, for the update test
tests/windows_smb_test.py   Windows only (CI): maps a real SMB share, uploads to it with the share pulled
                            away mid-file, finds a stand-in box on the runner's network and sets itself
                            up from the login, then follows it to a new address
```

## Building

The installer is built and tested on Windows by GitHub Actions (`.github/workflows/companion-windows.yml`,
"Companion installer (Windows)") on every push. The run maps a real SMB share on the runner and
installs, starts, updates and uninstalls the app silently. **To release a version:** push a tag such
as `v1.0.1`. The run publishes `dodobe-companion-setup-<version>.exe` on the repo's Releases page, and
that file is the one to give people. On a Windows PC with Python 3.12+ and Inno Setup 6, you can also run
`companion\build.ps1`. To try it without building:
`py -3 -m pip install -r companion\requirements.txt` then `pyw -3 companion\dodobe_companion.pyw`.

It uses the same toolchain as the develop node's tray app (`Debian/dodobe_nas/deploy/develop/windows`)
and the same icon.
