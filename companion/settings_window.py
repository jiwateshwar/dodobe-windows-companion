"""The settings window. It sets itself up: it looks for the Dodobe box as soon as it opens (this
network first, the tailnet only if the box isn't here: discover.py), and once the person has typed
their Dodobe name and password and pressed Connect, it finds the network folders that login may
open, puts each on a drive letter, finds the dumpsite, and connects. Everything it filled in can be
changed under Advanced; typing an address there stops it following the box by itself.

Slow work runs on a thread; its result comes back to the window through `after`.
"""

import queue
import threading
import tkinter as tk
from tkinter import ttk

import config
import discover
import keeper
import studio
import winnet
from config import Config, Drive

PAD = {"padx": 8, "pady": 4}
GRAY = {"foreground": "gray"}


class SettingsWindow:
    def __init__(self, root: tk.Tk, cfg: Config, on_saved, lock: threading.Lock, icon_path=None):
        self.cfg, self.on_saved, self.lock = cfg, on_saved, lock
        self.results: queue.Queue = queue.Queue()
        self.busy = False
        self.saving = False               # a save under way: the window stays until it's done
        self.rows: dict[str, dict] = {}   # share (lower case) -> {"name", "on", "letter"}
        self.found: list[discover.Found] = []
        self.chosen: discover.Found | None = None
        self.surveyed = ""                # the address whose folders the rows show
        self.network_login_checked = False  # Dodobe has checked the password and turned the network login on
        self.auto, self.box_name, self.via = cfg.auto, cfg.box_name, cfg.via

        self.win = w = tk.Toplevel(root)
        w.title("dodobe companion: settings")
        w.resizable(False, True)
        if icon_path and icon_path.exists():
            try:
                w.iconbitmap(str(icon_path))
            except tk.TclError:
                pass
        w.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(w, padding=12)
        frame.pack(fill="both", expand=True)

        # The box: found by itself
        box = ttk.LabelFrame(frame, text="Your Dodobe box", padding=8)
        box.pack(fill="x", pady=(0, 8))
        self.box_text = ttk.Label(box, text="", wraplength=380, justify="left")
        self.box_text.grid(row=0, column=0, sticky="w", **PAD)
        self.search_button = ttk.Button(box, text="Search again", command=self.search)
        self.search_button.grid(row=0, column=1, sticky="e", **PAD)
        self.pick = ttk.Combobox(box, state="readonly", width=48)
        self.pick.bind("<<ComboboxSelected>>", lambda _e: self.choose(self.found[self.pick.current()]))
        box.columnconfigure(0, weight=1)

        # The login: the only thing to type
        login = ttk.LabelFrame(frame, text="Your Dodobe name and password", padding=8)
        login.pack(fill="x", pady=(0, 8))
        self.user = tk.StringVar(value=cfg.username)
        self.password = tk.StringVar()
        ttk.Label(login, text="Dodobe name").grid(row=0, column=0, sticky="w", **PAD)
        name_entry = ttk.Entry(login, textvariable=self.user, width=34)
        name_entry.grid(row=0, column=1, sticky="we", **PAD)
        ttk.Label(login, text="Password").grid(row=1, column=0, sticky="w", **PAD)
        pw_entry = ttk.Entry(login, textvariable=self.password, show="•", width=34)
        pw_entry.grid(row=1, column=1, sticky="we", **PAD)
        pw_entry.bind("<Return>", lambda _e: self.save())
        saved = cfg.username and _saved_user(cfg.host) == cfg.username
        ttk.Label(login, text="Saved in Windows. Leave blank to keep it." if saved else
                  "Kept in Windows' Credential Manager, never in a file.", **GRAY).grid(
            row=2, column=1, sticky="w", padx=8)

        # The folders: filled in on Connect
        folders = ttk.LabelFrame(frame, text="Network folders as drives", padding=8)
        folders.pack(fill="both", expand=True, pady=(0, 8))
        self.list = ttk.Frame(folders)
        self.list.pack(fill="both", expand=True)

        # Advanced: what was filled in, to change by hand
        self.adv_open = tk.BooleanVar(value=False)
        self.adv_button = ttk.Checkbutton(frame, text="Advanced", variable=self.adv_open, command=self.toggle_advanced,
                                          style="Toolbutton")
        self.adv_button.pack(anchor="w")
        self.adv = ttk.Frame(frame, padding=(0, 4, 0, 8))
        self.host = tk.StringVar(value=cfg.host)
        self.home = tk.StringVar(value=cfg.home_url)
        self.dumpsite = tk.StringVar(value=cfg.dumpsite)
        self.mac = tk.StringVar(value=cfg.mac)
        learned = config.load_box().get("mac")
        rows = (("Address", self.host, "Found by itself. Typing one here stops it following the box."),
                ("Homepage", self.home, "Blank: http://<address>"),
                ("Dumpsite folder", self.dumpsite, "Uploads go to its Drop here folder (found on Connect)."),
                ("Network card", self.mac, f"Blank: the one seen while the box was on ({learned})." if learned
                 else "Blank: learned while the box is on."))
        for i, (label, var, hint) in enumerate(rows):
            ttk.Label(self.adv, text=label).grid(row=2 * i, column=0, sticky="w", **PAD)
            ttk.Entry(self.adv, textvariable=var, width=34).grid(row=2 * i, column=1, sticky="we", **PAD)
            ttk.Label(self.adv, text=hint, **GRAY).grid(row=2 * i + 1, column=1, sticky="w", padx=8)
        other = ttk.Frame(self.adv)
        other.grid(row=len(rows) * 2, column=0, columnspan=2, sticky="w", **PAD)
        self.other = tk.StringVar()
        ttk.Label(other, text="A hidden folder by name").pack(side="left")
        ttk.Entry(other, textvariable=self.other, width=18).pack(side="left", padx=6)
        ttk.Button(other, text="Add", command=self.add_other).pack(side="left")
        self.host.trace_add("write", lambda *_: self.typed_address())

        self.status = ttk.Label(frame, text="", wraplength=440, justify="left")
        self.status.pack(fill="x", pady=(0, 8))
        self.buttons = buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        self.save_button = ttk.Button(buttons, text="Connect", command=self.save, default="active")
        self.save_button.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.close).pack(side="right", padx=6)

        self.taken = _taken_letters(cfg)
        for d in cfg.drives:
            self.add_row(d.share, "", on=True, letter=d.letter)
        if cfg.drives:
            self.surveyed = cfg.host
        else:
            ttk.Label(self.list, text="Filled in when you connect: the folders your login can open.", **GRAY).pack(
                anchor="w")
        w.after(100, self.poll)
        if cfg.auto or not cfg.configured:
            self.search()
        else:
            self.box_text.configure(text=f"{cfg.host} (typed in under Advanced)")
        (pw_entry if cfg.username else name_entry).focus_set()
        w.lift()
        w.focus_force()

    # ---- the box -------------------------------------------------------------------------------

    def search(self) -> None:
        self.box_text.configure(text="Looking for Dodobe on this network…")
        learned = config.load_box()
        known_ip = learned.get("ip")

        def mac_of(ip):
            try:
                got = winnet.box_address(ip)
                return got[1] if got else None
            except Exception:
                return None
        self.run(None, "searched", lambda: discover.find(
            known_name=self.box_name or self.cfg.box_name, known_mac=learned.get("mac", ""), mac_of=mac_of,
            extra=[x for x in (known_ip, self.cfg.host) if x]))

    def show_found(self, found: list[discover.Found]) -> None:
        self.found = found
        self.pick.grid_forget()
        if not found:
            self.box_text.configure(text="Dodobe wasn't found on this network or your tailnet. Is it on, and is this PC "
                                         "on the same network? Or type its address under Advanced.")
            return
        if len(found) > 1:
            self.pick.configure(values=[_describe(f) for f in found])
            self.pick.current(0)
            self.pick.grid(row=1, column=0, columnspan=2, sticky="we", **PAD)
        mine = next((f for f in found if f.host.lower() == self.cfg.host.lower()), None)
        self.choose(mine if mine and not self.auto else found[0])

    def choose(self, f: discover.Found) -> None:
        self.chosen = f
        self._setting_host = True
        self.host.set(f.host)
        self._setting_host = False
        self.auto, self.box_name, self.via = True, f.name, f.kind
        if self.home.get().strip() == f"http://{self.cfg.host}":
            self.home.set("")
        if f.mac:
            config.save_box({"ip": f.ip, "mac": f.mac, "host": f.host})
        where = "on this network" if f.kind == "lan" else "on your tailnet (not found on this network)"
        text = f"Found {f.name or 'Dodobe'} {where}: {f.host}" + (f" ({f.ip})" if f.host != f.ip else "")
        if f.setup:
            text += "\nIt isn't set up yet: finish its first-time setup on its homepage, then connect."
        self.box_text.configure(text=text)

    def typed_address(self) -> None:
        if getattr(self, "_setting_host", False):
            return
        if not self.chosen or self.host.get().strip().lower() != self.chosen.host.lower():
            self.auto, self.via = False, ""  # typed in: the person chose it

    def toggle_advanced(self) -> None:
        if self.adv_open.get():
            self.adv.pack(fill="x", after=self.adv_button)
        else:
            self.adv.pack_forget()

    # ---- rows ----------------------------------------------------------------------------------

    def clear_rows(self) -> None:
        for child in self.list.winfo_children():
            child.destroy()
        self.rows.clear()

    def add_row(self, share: str, remark: str, on: bool, letter: str | None = None, note: str = "") -> None:
        key = share.lower()
        if key in self.rows:
            return
        if not self.rows:
            for child in self.list.winfo_children():
                child.destroy()
        chosen = {r["letter"].get() for r in self.rows.values() if r["on"].get()}
        letter = letter or config.suggest_letter(share, self.taken | chosen) or ""
        on_var, letter_var = tk.BooleanVar(value=on), tk.StringVar(value=letter)
        row = ttk.Frame(self.list)
        row.pack(fill="x")
        ttk.Checkbutton(row, variable=on_var, text=share).pack(side="left")
        if remark or note:
            ttk.Label(row, text=(note or remark)[:48], **GRAY).pack(side="left", padx=6)
        free = [x for x in config.LETTERS if x not in self.taken]
        ttk.Combobox(row, textvariable=letter_var, values=free, width=4, state="readonly").pack(side="right")
        ttk.Label(row, text="Drive").pack(side="right", padx=4)
        self.rows[key] = {"name": share, "on": on_var, "letter": letter_var}

    def add_other(self) -> None:
        name = self.other.get().strip()
        if not config.SHARE.match(name):
            self.say("That isn't a network folder name Dodobe uses.")
            return
        self.add_row(name, "", on=True)
        self.other.set("")

    def fill(self, folders: list[config.Folder], host: str) -> None:
        """The survey's result as rows: the folders this login may open, ticked, on their letters."""
        drives, dump = config.plan(folders, self.taken)
        letters = {d.share: d.letter for d in drives}
        self.clear_rows()
        for f in folders:
            self.add_row(f.name, f.remark, on=f.name in letters, letter=letters.get(f.name),
                         note="" if f.can_open else "your login can't open it")
        if dump:
            self.dumpsite.set(dump)
        self.surveyed = host

    # ---- actions -------------------------------------------------------------------------------

    def read(self) -> Config:
        drives = [Drive(r["name"], r["letter"].get()) for r in self.rows.values() if r["on"].get()]
        return Config(host=self.host.get().strip(), home_url=self.home.get().strip(),
                      username=self.user.get().strip().lower(), drives=drives,
                      dumpsite=self.dumpsite.get().strip() or config.DEFAULT_DUMPSITE,
                      mac=config.normal_mac(self.mac.get()) or self.mac.get().strip(),
                      auto=self.auto, box_name=self.box_name, via=self.via, auto_update=self.cfg.auto_update)

    def save(self) -> None:
        new = self.read()
        password = self.password.get() or None
        if password is None and (new.host.lower() != self.cfg.host.lower() or _saved_user(new.host) != new.username):
            password = _saved_password(self.cfg.host, new.username)  # moved: sign in there with the saved one
        problems = config.validate(new)
        if not new.username:
            problems.append("Enter your Dodobe name.")
        elif password is None and _saved_user(new.host) != new.username:
            problems.append("Enter your Dodobe password.")
        if problems:
            self.say("\n".join(problems))
            return
        if self.surveyed.lower() != new.host.lower() or not self.rows:
            # First the folders this login may open (and the dumpsite), then connect them.
            def survey():
                if password:
                    network_login_on(new, password)
                return new.host, keeper.survey(new.host, new.username, password)
            self.run("Signing in to Dodobe and finding your network folders…", "surveyed", survey)
            return
        old = self.cfg

        def work():
            if password and not self.network_login_checked:
                network_login_on(new, password)
            with self.lock:  # not while the tray app is checking the drives
                config.save(new)
                return new, keeper.apply(old, new, password)
        self.run("Connecting…", "saved", work)

    def run(self, message: str | None, kind: str, job) -> None:
        if self.busy:
            return
        self.busy, self.saving = True, kind == "saved"
        if message:
            self.say(message)
        for b in (self.search_button, self.save_button):
            b.state(["disabled"])

        def thread():
            try:
                self.results.put((kind, job()))
            except Exception as exc:  # NetError and anything unexpected: shown in the window
                self.results.put(("error", exc))
        threading.Thread(target=thread, daemon=True).start()

    def poll(self) -> None:
        try:
            kind, value = self.results.get_nowait()
        except queue.Empty:
            self.win.after(100, self.poll)
            return
        self.busy = self.saving = False
        for b in (self.search_button, self.save_button):
            b.state(["!disabled"])
        if kind == "searched":
            self.show_found(value)
        elif kind == "surveyed":
            self.network_login_checked = True
            host, folders = value
            self.fill(folders, host)
            if not any(f.can_open for f in folders):
                self.say("Your login can't open any of Dodobe's network folders. Check that your network login is on "
                         "(Dodobe: Settings > Network folders), then connect again.")
            else:
                self.win.after(10, self.save)  # straight on to connecting them
        elif kind == "saved":
            new, states = value
            self.cfg = new
            self.password.set("")
            self.on_saved(new, states)
            bad = [s for s in states if s.state != keeper.OK]
            if bad:
                self.say("Saved, but:\n" + "\n".join(f"{s.drive.local} {s.drive.share}: {s.message}" for s in bad))
            else:
                self.close()
                return
        else:
            self.say(str(value))
        self.win.after(100, self.poll)

    def say(self, text: str) -> None:
        self.status.configure(text=text)

    def close(self) -> None:
        if self.saving:  # a save half done must still reach the tray app
            self.say("Still connecting: one moment…")
            return
        self.win.destroy()

    def alive(self) -> bool:
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def lift(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()


def _describe(f: discover.Found) -> str:
    where = "this network" if f.kind == "lan" else "tailnet"
    return f"{f.name or 'Dodobe'} · {f.host} · {where}" + (" · not set up yet" if f.setup else "")


def network_login_on(cfg: Config, password: str) -> None:
    """Check the name and password with Dodobe itself and have it turn the network login on. Samba
    knows a person only once Dodobe has done that (signing in to the studio with the password does it
    too); before, the box treats the PC as a guest and Windows refuses (error 1272). If the studio
    can't be reached, the folders are tried anyway: the network login may well be on already."""
    try:
        studio.turn_on_network_login(cfg.studio, cfg.username, password)
    except studio.StudioError as exc:
        if exc.kind != "unreachable":
            raise
        import logging
        logging.getLogger("settings").warning("couldn't check the network login: %s", exc)


def _saved_password(host: str, username: str) -> str | None:
    """The password saved for restarting and shutting down, if it's this person's: it lets the
    window reconnect at a new address without asking again."""
    try:
        saved = winnet.studio_login(host)
    except Exception:
        return None
    return saved[1] if saved and saved[0] == username else None


def _saved_user(host: str) -> str | None:
    try:
        return winnet.credential_user(host)
    except Exception:
        return None


def _taken_letters(cfg: Config) -> set[str]:
    """Letters used by disks or other mappings; the companion's own stay choosable."""
    mine = {d.letter for d in cfg.drives}
    try:
        return winnet.used_letters() - mine
    except Exception:
        return set()
